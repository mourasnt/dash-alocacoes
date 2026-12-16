"""Entrypoint do microservico: `python -m alocacao`."""
from __future__ import annotations

import asyncio
import logging
import signal
import sys

from .collector import Collector
from .config import ConfigError, load_settings
from .db import Repository
from .envios_api import EnviosClient
from .server import create_server

log = logging.getLogger("alocacao")


def _install_signal_handlers(loop: asyncio.AbstractEventLoop, stop_event: asyncio.Event) -> None:
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            try:
                signal.signal(
                    sig, lambda *_: loop.call_soon_threadsafe(stop_event.set)
                )
            except Exception:
                pass


async def run() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        log.error("configuracao invalida: %s", exc)
        return 2

    repo = Repository(settings.database_url)
    await repo.open()
    collector = Collector(
        repo,
        client_factory=lambda: EnviosClient(
            settings.enviyos_user,
            settings.enviyos_password,
            settings.enviyos_totp_secret,
        ),
        poll_interval_seconds=settings.poll_interval_seconds,
        retention_days=settings.retention_days,
    )
    server, _ = await create_server(repo, collector, settings.grpc_port, settings.grpc_api_key)
    await server.start()

    stop_event = asyncio.Event()
    collector.stop_event = stop_event
    _install_signal_handlers(asyncio.get_running_loop(), stop_event)
    scheduler_task = asyncio.create_task(collector.run_forever(), name="collector")
    log.info(
        "servico iniciado: coleta a cada %.0fs, porta gRPC %s",
        settings.poll_interval_seconds,
        settings.grpc_port,
    )
    try:
        await stop_event.wait()
    finally:
        log.info("encerrando...")
        scheduler_task.cancel()
        try:
            await scheduler_task
        except (asyncio.CancelledError, Exception):
            pass
        await server.stop(grace=5)
        await repo.close()
    return 0


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    try:
        return asyncio.run(run())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
