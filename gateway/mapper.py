"""Converte mensagens do proto alocacao.v1 para o formato do dashboard."""
from __future__ import annotations

from typing import Any


def parse_hhmm(value: Any) -> float:
    """Converte 'HH:MM' (horas podem passar de 24) em horas decimais."""
    text = str(value or "").strip()
    if ":" not in text:
        return 0.0
    try:
        hours, minutes = text.split(":", 1)
        return int(hours) + int(minutes[:2]) / 60.0
    except (ValueError, TypeError):
        return 0.0


def is_express(transit_hours: float) -> bool:
    return 10.0 < transit_hours < 128.0


def split_route_codes(service_name: str) -> list[str]:
    head = str(service_name or "").split(".", 1)[0]
    return [part for part in head.split("-") if part]


def service_to_load(service: Any) -> dict[str, Any]:
    steps = sorted(service.steps, key=lambda step: int(step.sequence or 0))
    origin = ""
    dests: list[str] = []
    if steps:
        origin = steps[0].facility
        dests = [step.facility for step in steps[1:] if step.facility]
    if not origin:
        codes = split_route_codes(service.service_name)
        if codes:
            origin = codes[0]
            dests = dests or codes[1:]
    if not origin:
        origin = service.facility
    if not dests:
        dests = [origin]

    vehicles = sorted(service.vehicles, key=lambda v: int(v.sequence or 0))
    vehicle = None
    if vehicles:
        plates = [v.plate for v in vehicles if v.plate]
        vtype = service.vehicle_type or next(
            (v.type_name for v in vehicles if v.type_name), ""
        )
        if plates:
            vehicle = {"plate": " + ".join(plates), "type": vtype}

    drivers = [
        d.name
        for d in sorted(service.drivers, key=lambda d: int(d.sequence or 0))
        if d.name
    ]

    transit = float(service.transit_time_hours or 0.0)
    recommended = int(service.recommended_drivers or 0)
    if recommended <= 0:
        recommended = 2 if is_express(transit) else 1

    return {
        "id": service.travel_id or str(service.service_id),
        "serviceId": int(service.service_id or 0),
        "serviceDate": service.service_date,
        "serviceName": service.service_name,
        "carrierName": service.carrier_name,
        "facility": service.facility,
        "etaCollection": service.eta_collection,
        "transit": round(transit, 4),
        "origin": [origin, ""],
        "dests": [[code, ""] for code in dests],
        "routeSteps": [
            {
                "facility": step.facility,
                "sequence": int(step.sequence or 0),
                "eta": step.eta,
                "etd": step.etd,
                "transitTime": step.transit_time,
            }
            for step in steps
        ],
        "vehicle": vehicle,
        "drivers": drivers,
        "recommendedDrivers": recommended,
        "status": service.status,
        "travelStatus": service.travel_status,
        "locked": bool(service.locked),
        "polledAt": service.polled_at,
    }


def day_to_dict(day: Any) -> dict[str, Any]:
    return {
        "date": day.date,
        "services": int(day.services or 0),
        "bothAllocated": int(day.both_allocated or 0),
        "driverOnly": int(day.driver_only or 0),
        "vehicleOnly": int(day.vehicle_only or 0),
        "noneAllocated": int(day.none_allocated or 0),
        "lockedDrivers": int(day.locked_drivers or 0),
        "lockedVehicles": int(day.locked_vehicles or 0),
        "lastPolledAt": day.last_polled_at,
    }


def poll_run_to_dict(run: Any) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "id": int(run.id or 0),
        "startedAt": run.started_at,
        "finishedAt": run.finished_at,
        "status": run.status,
        "servicesCount": int(run.services_count or 0),
        "error": run.error,
    }


def status_to_dict(status: Any) -> dict[str, Any]:
    last_run = status.last_run if status.HasField("last_run") else None
    last_success = status.last_success if status.HasField("last_success") else None
    last_success_at = last_success.finished_at if last_success is not None else ""
    if not last_success_at and last_run is not None and last_run.status == "success":
        last_success_at = last_run.finished_at
    return {
        "lastRun": poll_run_to_dict(last_run),
        "lastSuccess": poll_run_to_dict(last_success),
        "lastSuccessAt": last_success_at,
        "nextRunAt": status.next_run_at,
        "snapshotCount": int(status.snapshot_count or 0),
        "currentError": status.current_error,
        "weeks": [
            {
                "startDate": week.start_date,
                "endDate": week.end_date,
                "dayCount": int(week.day_count or 0),
                "lastPolledAt": week.last_polled_at,
            }
            for week in status.weeks
        ],
    }
