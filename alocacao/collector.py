"""Ciclo de coleta periodica: login reaproveitado, todas as semanas, persistencia."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from .db import Repository
from .envios_api import MAX_RANGE_DAYS, EnviosClient, parse_week_labels
from .report import snapshot_records

log = logging.getLogger("alocacao.collector")


@dataclass
class CollectionResult:
    weeks: list[dict[str, Any]] = field(default_factory=list)
    services: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class PollOutcome:
    run_id: int
    status: str
    services_count: int
    error: str


def split_range(start: date, end: date, max_days: int = MAX_RANGE_DAYS) -> list[tuple[date, date]]:
    """Divide um intervalo em blocos de ate max_days (limite da API)."""
    chunks = []
    cur = start
    while cur <= end:
        chunk_end = min(end, cur + timedelta(days=max_days - 1))
        chunks.append((cur, chunk_end))
        cur = chunk_end + timedelta(days=1)
    return chunks


class Collector:
    def __init__(
        self,
        repo: Repository,
        client_factory: Callable[[], EnviosClient],
        poll_interval_seconds: float = 900.0,
        retention_days: int = 0,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.repo = repo
        self._client_factory = client_factory
        self.poll_interval_seconds = poll_interval_seconds
        self.retention_days = retention_days
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._client: EnviosClient | None = None
        self._logged_in = False
        self.stop_event: asyncio.Event | None = None
        self.next_run_at: datetime | None = None

    def _reset_client(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
        self._client = None
        self._logged_in = False

    def _ensure_client(self) -> EnviosClient:
        if self._client is None:
            self._client = self._client_factory()
        if not self._logged_in:
            self._client.login()
            self._logged_in = True
        return self._client

    def _collect_sync(self) -> CollectionResult:
        result = CollectionResult()
        try:
            client = self._ensure_client()
            raw_weeks = parse_week_labels(client.weekly_page())
        except Exception as exc:
            result.errors.append(f"login/pagina semanal: {exc}")
            self._reset_client()
            return result
        if not raw_weeks:
            result.errors.append("nenhuma semana encontrada na pagina semanal")
            return result

        for start, end in raw_weeks:
            week_services: list[dict[str, Any]] = []
            week_errors: list[str] = []
            for chunk_start, chunk_end in split_range(start, end):
                try:
                    client = self._ensure_client()
                    week_services.extend(client.fetch_services(chunk_start, chunk_end))
                except Exception as exc:
                    week_errors.append(f"{chunk_start}..{chunk_end}: {exc}")
                    self._reset_client()
            result.services.extend(week_services)
            result.weeks.append(
                {
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "services_count": len(week_services),
                    "error": "; ".join(week_errors),
                }
            )
            result.errors.extend(week_errors)
        return result

    async def poll_once(self) -> PollOutcome:
        started = self._now()
        run_id = await self.repo.create_run(started)
        try:
            result = await asyncio.to_thread(self._collect_sync)
            polled_at = self._now()
            records = snapshot_records(result.services)
            if records:
                await self.repo.insert_snapshots(run_id, polled_at, records)
            if not result.errors:
                status = "success"
            elif records:
                status = "partial"
            else:
                status = "error"
            error = "; ".join(result.errors) or None
            await self.repo.finish_run(
                run_id, status, result.weeks, len(records), error, finished_at=polled_at
            )
            if self.retention_days > 0:
                cutoff = polled_at - timedelta(days=self.retention_days)
                await self.repo.apply_retention(cutoff)
            log.info(
                "poll run=%s status=%s services=%s weeks=%s error=%s",
                run_id,
                status,
                len(records),
                [(w["start_date"], w["services_count"]) for w in result.weeks],
                error,
            )
            return PollOutcome(run_id, status, len(records), error or "")
        except Exception as exc:
            log.exception("falha ao persistir poll run=%s", run_id)
            error = f"persistencia: {exc}"
            try:
                await self.repo.finish_run(run_id, "error", [], 0, error, finished_at=self._now())
            except Exception:
                log.exception("falha ao marcar poll run=%s como error", run_id)
            return PollOutcome(run_id, "error", 0, error)

    async def run_forever(self, on_cycle: Callable[[PollOutcome], Awaitable[None]] | None = None) -> None:
        self.stop_event = self.stop_event or asyncio.Event()
        while not self.stop_event.is_set():
            self.next_run_at = None
            outcome = await self.poll_once()
            if on_cycle is not None:
                await on_cycle(outcome)
            self.next_run_at = self._now() + timedelta(seconds=self.poll_interval_seconds)
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=self.poll_interval_seconds)
            except asyncio.TimeoutError:
                pass
        self._reset_client()
