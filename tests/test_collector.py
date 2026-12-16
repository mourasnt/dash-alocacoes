from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone

import pytest

from alocacao.collector import Collector, split_range
from alocacao.envios_api import LoginError

WEEKS_HTML = (
    '<a href="?date=2026-12-15">x</a>'
    "<span>07/12 - 13/12</span><span>14/12 - 20/12</span>"
    "<span>21/12 - 27/12</span><span>28/12 - 03/01</span>"
)


def _service(day: str, travel_id: str) -> dict:
    return {
        "travelID": travel_id,
        "serviceID": 183795,
        "serviceName": "BRES01-SRJ4.SOW.VEN",
        "carrierName": "3ZX",
        "vehicleType": {"name": "Truck"},
        "facility": "BRES01",
        "startDate": day,
        "assignments": [
            {
                "status": "done",
                "travelStatus": "finished",
                "drivers": [{"ID": 1, "name": "Alan", "documentType": "CPF",
                             "documentValue": "123", "sequence": 1, "status": "active"}],
                "vehicles": [{"ID": 2, "plate": "ABC1D23", "sequence": 1,
                              "type": {"name": "Truck"}}],
                "locked": True,
                "lockedDrivers": {"locked": True, "reason": "x"},
                "lockedVehicles": {"locked": False, "reason": ""},
            }
        ],
    }


class FakeRepo:
    def __init__(self) -> None:
        self.runs: dict[int, dict] = {}
        self.inserted: list[dict] = []
        self.next_id = 1

    async def create_run(self, started_at: datetime) -> int:
        run_id = self.next_id
        self.next_id += 1
        self.runs[run_id] = {"started_at": started_at, "status": "running"}
        return run_id

    async def insert_snapshots(self, run_id, polled_at, records) -> None:
        self.inserted.extend(records)

    async def finish_run(self, run_id, status, weeks, services_count, error, finished_at=None):
        self.runs[run_id].update(
            status=status, weeks=weeks, services_count=services_count, error=error
        )

    async def apply_retention(self, cutoff) -> int:
        return 0


class FakeClient:
    def __init__(self, *, fail_login=False, fail_weeks=()) -> None:
        self.logins = 0
        self.fail_login = fail_login
        self.fail_weeks = set(fail_weeks)
        self.closed = 0

    def login(self) -> None:
        self.logins += 1
        if self.fail_login:
            raise LoginError("bad credentials")

    def weekly_page(self) -> str:
        return WEEKS_HTML

    def fetch_services(self, start: date, end: date) -> list[dict]:
        if (start, end) in self.fail_weeks:
            raise RuntimeError(f"boom {start}")
        return [_service(start.isoformat(), f"{start.isoformat()}-a")]

    def close(self) -> None:
        self.closed += 1


def _collector(client: FakeClient, interval: float = 900) -> Collector:
    repo = FakeRepo()
    now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    collector = Collector(repo, lambda: client, poll_interval_seconds=interval, now=lambda: now)
    return collector


def test_split_range_respects_api_limit():
    chunks = split_range(date(2026, 12, 1), date(2026, 12, 25))
    assert chunks[0] == (date(2026, 12, 1), date(2026, 12, 10))
    assert chunks[-1] == (date(2026, 12, 21), date(2026, 12, 25))
    assert all((e - s).days + 1 <= 10 for s, e in chunks)


def test_poll_once_collects_all_weeks_and_persists():
    client = FakeClient()
    collector = _collector(client)
    outcome = asyncio.run(collector.poll_once())
    assert outcome.status == "success"
    assert outcome.services_count == 4
    assert client.logins == 1
    run = collector.repo.runs[outcome.run_id]
    assert run["status"] == "success"
    assert len(run["weeks"]) == 4
    assert run["weeks"][0]["start_date"] == "2026-12-07"
    assert len(collector.repo.inserted) == 4
    first = collector.repo.inserted[0]
    assert first["travel_id"] == "2026-12-07-a"
    assert first["driver_allocated"] is True
    assert first["locked_driver_reason"] == "x"
    assert first["drivers"][0]["name"] == "Alan"


def test_poll_once_reuses_session_between_cycles():
    client = FakeClient()
    collector = _collector(client)
    asyncio.run(collector.poll_once())
    asyncio.run(collector.poll_once())
    assert client.logins == 1


def test_poll_once_login_failure_records_error_without_snapshot():
    client = FakeClient(fail_login=True)
    collector = _collector(client)
    outcome = asyncio.run(collector.poll_once())
    assert outcome.status == "error"
    assert outcome.services_count == 0
    assert "bad credentials" in outcome.error
    assert collector.repo.inserted == []
    assert collector.repo.runs[outcome.run_id]["status"] == "error"


def test_poll_once_partial_when_one_week_fails_and_relogins():
    client = FakeClient(fail_weeks={(date(2026, 12, 14), date(2026, 12, 20))})
    collector = _collector(client)
    outcome = asyncio.run(collector.poll_once())
    assert outcome.status == "partial"
    assert outcome.services_count == 3
    assert "2026-12-14" in outcome.error
    # ao falhar uma semana o cliente e resetado e faz login de novo na proxima
    assert client.logins == 2
    run = collector.repo.runs[outcome.run_id]
    failed = [w for w in run["weeks"] if w["error"]]
    assert len(failed) == 1 and failed[0]["start_date"] == "2026-12-14"
