"""Monta a resposta JSON do dashboard a partir do cliente gRPC."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from .client import GatewayError
from .mapper import day_to_dict, service_to_load, status_to_dict

BRT = timezone(timedelta(hours=-3))


def today_brt() -> str:
    return datetime.now(BRT).date().isoformat()


def choose_day(days: list[Any], requested: str = "", today: str | None = None) -> str:
    if requested:
        return requested
    dates = [str(d.date) for d in days if getattr(d, "date", "")]
    if not dates:
        return ""
    today = today or today_brt()
    if today in dates:
        return today
    with_services = [str(d.date) for d in days if getattr(d, "date", "") and int(d.services or 0) > 0]
    upcoming = sorted(d for d in with_services if d > today)
    if upcoming:
        return upcoming[0]
    if with_services:
        return sorted(with_services)[-1]
    return sorted(dates)[0]


def build_dashboard(
    client: Any,
    date: str = "",
    start_date: str = "",
    end_date: str = "",
    today: str | None = None,
) -> dict[str, Any]:
    status = client.get_status()
    days_response = client.list_days()
    days = list(days_response.days)

    if date:
        start = end = date
    else:
        dates = sorted(str(d.date) for d in days if getattr(d, "date", ""))
        if dates:
            with_services = sorted(
                str(d.date)
                for d in days
                if getattr(d, "date", "") and int(d.services or 0) > 0
            )
            latest = with_services[-1] if with_services else dates[-1]
            default_start = choose_day(days, "", today)
            default_end = latest if latest >= default_start else default_start
            start = start_date or default_start
            end = end_date or default_end
        else:
            start = start_date
            end = end_date
        if start and end and start > end:
            raise GatewayError(400, "start_date maior que end_date")

    services = []
    if start or end:
        services_response = client.list_services(start_date=start, end_date=end)
        services = list(services_response.services)

    return {
        "startDate": start,
        "endDate": end,
        "days": [day_to_dict(day) for day in days],
        "status": status_to_dict(status),
        "loads": [service_to_load(service) for service in services],
        "generatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
