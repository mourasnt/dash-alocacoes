"""Envio periodico do farol de alocacoes via WhatsApp (Evolution API)."""
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .client import GrpcAlocacaoClient
from .evolution import EvolutionClient
from .farol import BRT, Farol, build_farol, caption, filename, parse_iso
from .mapper import status_to_dict
from .render import render_farol
from .service import build_dashboard

log = logging.getLogger("dashboard.notifier")

# Linhas em branco entre o texto do farol e a linha de mencoes no rodape.
MENTION_BLANK_LINES = 2


@dataclass
class Settings:
    enabled: bool = True
    grpc_target: str = "localhost:50051"
    grpc_api_key: str = ""
    grpc_timeout: float = 15.0
    number: str = ""
    instance: str = "farol"
    evolution_base_url: str = "http://localhost:8081"
    evolution_api_key: str = ""
    evolution_timeout: float = 30.0
    interval_seconds: int = 1800
    delay_seconds: int = 60
    check_seconds: int = 15
    retry_seconds: int = 300
    max_rows: int = 15
    window_past_hours: int = 4
    window_future_hours: int = 12
    mention_everyone: bool = True
    mentioned: tuple[str, ...] = ()
    state_path: Path = field(default_factory=lambda: Path("/data/farol-state.json"))

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        enabled = env.get("FAROL_ENABLED", "true").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
        return cls(
            enabled=enabled,
            grpc_target=env.get("GRPC_TARGET", "localhost:50051"),
            grpc_api_key=env.get("GRPC_API_KEY", ""),
            grpc_timeout=float(env.get("GRPC_TIMEOUT_SECONDS", "15")),
            number=env.get("WHATSAPP_NUMBER", "").strip(),
            instance=env.get("EVOLUTION_INSTANCE", "farol").strip(),
            evolution_base_url=env.get(
                "EVOLUTION_BASE_URL", "http://evolution-api:8080"
            ).strip(),
            evolution_api_key=env.get("EVOLUTION_API_KEY", "").strip(),
            evolution_timeout=float(env.get("EVOLUTION_TIMEOUT_SECONDS", "30")),
            interval_seconds=int(env.get("FAROL_INTERVAL_SECONDS", "1800")),
            delay_seconds=int(env.get("FAROL_SEND_DELAY_SECONDS", "60")),
            check_seconds=int(env.get("FAROL_CHECK_SECONDS", "15")),
            retry_seconds=int(env.get("FAROL_RETRY_SECONDS", "300")),
            max_rows=int(env.get("FAROL_MAX_ROWS", "15")),
            window_past_hours=int(env.get("FAROL_WINDOW_PAST_HOURS", "4")),
            window_future_hours=int(env.get("FAROL_WINDOW_FUTURE_HOURS", "12")),
            mention_everyone=env.get("FAROL_MENTION_EVERYONE", "true").strip().lower()
            not in ("0", "false", "no", "off"),
            mentioned=tuple(
                item.strip()
                for item in env.get("FAROL_MENTIONED", "").split(",")
                if item.strip()
            ),
            state_path=Path(
                env.get("FAROL_STATE_PATH", "/data/farol-state.json")
            ),
        )


def decide(
    state: dict[str, Any],
    status: dict[str, Any],
    now: datetime,
    interval_seconds: int = 1800,
    delay_seconds: int = 60,
    retry_seconds: int = 300,
) -> tuple[bool, str]:
    """Decide se o farol deve ser enviado agora.

    Envia uma vez por coleta bem-sucedida, pelo menos ``delay_seconds`` apos a
    coleta, respeitando o intervalo minimo entre envios e o backoff de falhas.
    """
    last_success = str(status.get("lastSuccessAt") or "")
    if not last_success:
        return False, "sem coleta bem-sucedida"
    success_dt = parse_iso(last_success)
    if success_dt is None:
        return False, "lastSuccessAt invalido"
    if state.get("lastSentSuccessAt") == last_success:
        return False, "coleta ja enviada"
    if now < success_dt + timedelta(seconds=delay_seconds):
        return False, "aguardando delay apos a coleta"
    last_sent = parse_iso(state.get("lastSentAt"))
    if last_sent and now < last_sent + timedelta(seconds=interval_seconds):
        return False, "intervalo minimo entre envios"
    last_attempt = parse_iso(state.get("lastAttemptAt"))
    if (
        state.get("lastError")
        and last_attempt
        and now < last_attempt + timedelta(seconds=retry_seconds)
    ):
        return False, "backoff apos falha de envio"
    return True, "ok"


def load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


class Notifier:
    def __init__(self, client: Any, sender: Any, settings: Settings) -> None:
        self.client = client
        self.sender = sender
        self.settings = settings
        self.state = load_state(settings.state_path)

    def _save(self) -> None:
        try:
            save_state(self.settings.state_path, self.state)
        except OSError as exc:
            log.warning("nao foi possivel salvar %s: %s", self.settings.state_path, exc)

    def tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        status = status_to_dict(self.client.get_status())
        send, reason = decide(
            self.state,
            status,
            now,
            interval_seconds=self.settings.interval_seconds,
            delay_seconds=self.settings.delay_seconds,
            retry_seconds=self.settings.retry_seconds,
        )
        if not send:
            log.debug("envio adiado: %s", reason)
            return False
        if not self.settings.number:
            log.error("WHATSAPP_NUMBER nao configurado; envio ignorado")
            return False

        self.state["lastAttemptAt"] = now.isoformat()
        try:
            farol = _build_farol(self.client, self.settings, now)
            image = render_farol(farol)
            targets = (
                _mention_targets(self.sender, self.settings, self.settings.number)
                if farol.total
                else []
            )
            self.sender.send_media(
                self.settings.number,
                image,
                _message_text(farol, targets),
                filename(farol),
                mentioned=targets,
                mention_everyone=False,
            )
        except Exception as exc:  # noqa: BLE001
            self.state["lastError"] = str(exc)
            self._save()
            log.error("falha ao enviar farol: %s", exc)
            return False

        self.state.update(
            lastSentAt=now.isoformat(),
            lastSentSuccessAt=status["lastSuccessAt"],
            lastError="",
        )
        self._save()
        log.info(
            "farol enviado para %s (%s com pendência)",
            self.settings.number,
            farol.total,
        )
        return True


def _is_group(number: str) -> bool:
    return number.strip().lower().endswith("@g.us")


def _mention_targets(sender: Any, settings: Settings, number: str) -> list[str]:
    """Numeros mencionados em grupos: lista explicita ou todos os participantes."""
    if not _is_group(number):
        return []
    if settings.mentioned:
        return [item.strip() for item in settings.mentioned if item.strip()]
    if not settings.mention_everyone:
        return []
    try:
        return list(sender.group_participants(number))
    except Exception as exc:  # noqa: BLE001
        log.warning("nao foi possivel obter participantes de %s: %s", number, exc)
        return []


def _message_text(farol: Farol, targets: list[str]) -> str:
    text = caption(farol)
    if not targets:
        return text
    tokens = " ".join("@" + target for target in targets)
    return text + "\n" * (1 + MENTION_BLANK_LINES) + tokens


def _build_farol(client: Any, settings: Settings, now: datetime) -> Farol:
    now_brt = now.astimezone(BRT)
    window_start = now_brt - timedelta(hours=settings.window_past_hours)
    window_end = now_brt + timedelta(hours=settings.window_future_hours)
    payload = build_dashboard(
        client,
        start_date=window_start.date().isoformat(),
        end_date=window_end.date().isoformat(),
    )
    return build_farol(
        payload,
        now=now_brt,
        max_rows=settings.max_rows,
        past_hours=settings.window_past_hours,
        future_hours=settings.window_future_hours,
    )


def send_farol_now(
    client: Any,
    sender: Any,
    settings: Settings,
    number: str = "",
    now: datetime | None = None,
) -> Farol:
    """Gera e envia o farol imediatamente, sem alterar o estado do agendador."""
    now = now or datetime.now(timezone.utc)
    farol = _build_farol(client, settings, now)
    target = number or settings.number
    targets = _mention_targets(sender, settings, target) if farol.total else []
    sender.send_media(
        target,
        render_farol(farol),
        _message_text(farol, targets),
        filename(farol),
        mentioned=targets,
        mention_everyone=False,
    )
    return farol


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Notifier do farol de alocacoes")
    parser.add_argument(
        "--test",
        action="store_true",
        help="gera e envia o farol agora e encerra (nao altera o estado do agendador)",
    )
    parser.add_argument(
        "--number",
        default="",
        help="numero de destino para --test (sobrescreve WHATSAPP_NUMBER)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = _parse_args(argv)
    settings = Settings.from_env()
    number = args.number or settings.number

    if args.test:
        if not number:
            log.error("WHATSAPP_NUMBER nao configurado; use --number")
            return 2
        client = GrpcAlocacaoClient(
            settings.grpc_target,
            api_key=settings.grpc_api_key,
            timeout=settings.grpc_timeout,
        )
        sender = EvolutionClient(
            settings.evolution_base_url,
            settings.instance,
            api_key=settings.evolution_api_key,
            timeout=settings.evolution_timeout,
        )
        try:
            farol = send_farol_now(client, sender, settings, number=number)
        except Exception as exc:  # noqa: BLE001
            log.error("falha no envio de teste: %s", exc)
            return 1
        finally:
            client.close()
        log.info(
            "farol de teste enviado para %s (%s com pendência)",
            number,
            farol.total,
        )
        return 0

    if not settings.enabled:
        log.info("FAROL_ENABLED=false; notifier em espera")
        while True:
            time.sleep(3600)
    if not number:
        log.error("WHATSAPP_NUMBER nao configurado; encerrando")
        return 2

    client = GrpcAlocacaoClient(
        settings.grpc_target,
        api_key=settings.grpc_api_key,
        timeout=settings.grpc_timeout,
    )
    sender = EvolutionClient(
        settings.evolution_base_url,
        settings.instance,
        api_key=settings.evolution_api_key,
        timeout=settings.evolution_timeout,
    )
    notifier = Notifier(client, sender, settings)
    stop = threading.Event()

    def _handle_stop(*_args: Any) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    log.info(
        "notifier iniciado: numero=%s instancia=%s intervalo=%ss delay=%ss",
        settings.number,
        settings.instance,
        settings.interval_seconds,
        settings.delay_seconds,
    )
    while not stop.is_set():
        try:
            notifier.tick()
        except Exception:  # noqa: BLE001
            log.exception("erro no ciclo do farol")
        stop.wait(settings.check_seconds)
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
