"""Regras do farol: somente cargas expressas, pendencias e contagem regressiva."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from .mapper import is_express

BRT = timezone(timedelta(hours=-3))

OK = "ok"
WARN = "warn"
BAD = "bad"


def parse_iso(value: Any) -> datetime | None:
    """Interpreta timestamps ISO com 'Z' ou offset; assume Brasilia quando ausente."""
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=BRT)
    return parsed


def _span(seconds: int) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{max(1, seconds)}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}min"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h{minutes:02d}" if minutes else f"{hours}h"
    days, hours = divmod(hours, 24)
    return f"{days}d{hours}h"


def format_countdown(eta: datetime | None, now: datetime) -> tuple[str, bool]:
    """Retorna (texto, atrasada) para o ETA de coleta."""
    if eta is None:
        return "sem ETA", False
    delta = int((eta - now).total_seconds())
    if delta < 0:
        return f"atrasada há {_span(-delta)}", True
    if delta <= 60:
        return "agora", False
    return f"em {_span(delta)}", False


def format_datetime(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.astimezone(BRT).strftime("%d/%m %H:%M")


def route_label(load: dict[str, Any]) -> str:
    origin = (load.get("origin") or ["", ""])[0]
    dests = [item[0] for item in load.get("dests") or [] if item and item[0]]
    codes: list[str] = []
    for code in [origin, *dests]:
        if code and (not codes or codes[-1] != code):
            codes.append(code)
    return " → ".join(codes)


def _driver_state(load: dict[str, Any]) -> tuple[str, str]:
    required = int(load.get("recommendedDrivers") or 0) or 1
    have = len(load.get("drivers") or [])
    if have <= 0:
        return "Sem motorista", BAD
    if have < required:
        return f"Falta {required - have}", WARN
    return f"{have}/{required}", OK


def _vehicle_state(load: dict[str, Any]) -> tuple[str, str]:
    if load.get("vehicle"):
        return "OK", OK
    return "Sem veículo", BAD


@dataclass(frozen=True)
class FarolRow:
    travel_id: str
    route: str
    eta: datetime | None
    eta_label: str
    countdown: str
    late: bool
    driver_label: str
    driver_state: str
    vehicle_label: str
    vehicle_state: str

    @property
    def pending(self) -> bool:
        return self.driver_state != OK or self.vehicle_state != OK


@dataclass
class Farol:
    rows: list[FarolRow]
    total: int
    driver_pending: int
    vehicle_pending: int
    late: int
    hidden: int
    start_date: str
    end_date: str
    generated_at: datetime
    window_start: datetime
    window_end: datetime
    last_success_at: datetime | None
    next_run_at: datetime | None


def build_farol(
    payload: dict[str, Any],
    now: datetime | None = None,
    max_rows: int = 15,
    past_hours: int = 4,
    future_hours: int = 12,
) -> Farol:
    now = now or datetime.now(BRT)
    window_start = now - timedelta(hours=past_hours)
    window_end = now + timedelta(hours=future_hours)

    rows: list[FarolRow] = []
    for load in payload.get("loads") or []:
        if not is_express(float(load.get("transit") or 0.0)):
            continue
        eta = parse_iso(load.get("etaCollection"))
        if eta is None or eta < window_start or eta > window_end:
            continue
        driver_label, driver_state = _driver_state(load)
        vehicle_label, vehicle_state = _vehicle_state(load)
        if driver_state == OK and vehicle_state == OK:
            continue
        countdown, late = format_countdown(eta, now)
        rows.append(
            FarolRow(
                travel_id=str(load.get("id") or ""),
                route=route_label(load),
                eta=eta,
                eta_label=format_datetime(eta),
                countdown=countdown,
                late=late,
                driver_label=driver_label,
                driver_state=driver_state,
                vehicle_label=vehicle_label,
                vehicle_state=vehicle_state,
            )
        )

    rows.sort(key=lambda row: (row.eta is None, row.eta or now, row.travel_id))
    total = len(rows)
    limit = int(max_rows) if int(max_rows or 0) > 0 else total
    shown = rows[:limit]

    status = payload.get("status") or {}
    return Farol(
        rows=shown,
        total=total,
        driver_pending=sum(1 for row in rows if row.driver_state != OK),
        vehicle_pending=sum(1 for row in rows if row.vehicle_state != OK),
        late=sum(1 for row in rows if row.late),
        hidden=max(0, total - len(shown)),
        start_date=str(payload.get("startDate") or ""),
        end_date=str(payload.get("endDate") or ""),
        generated_at=now,
        window_start=window_start,
        window_end=window_end,
        last_success_at=parse_iso(status.get("lastSuccessAt")),
        next_run_at=parse_iso(status.get("nextRunAt")),
    )


def caption(farol: Farol) -> str:
    stamp = format_datetime(farol.generated_at)
    if farol.total == 0:
        return f"Farol de Alocações — {stamp}\nNenhuma carga expressa com pendência"
    if farol.total == 1:
        summary = "1 carga expressa com pendência"
    else:
        summary = f"{farol.total} cargas expressas com pendência"
    return f"Farol de Alocações — {stamp}\n{summary}"


def filename(farol: Farol) -> str:
    return farol.generated_at.astimezone(BRT).strftime("farol-alocacoes-%Y%m%d-%H%M.png")
