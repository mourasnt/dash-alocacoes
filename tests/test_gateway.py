from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from alocacao.v1 import alocacao_pb2 as pb
from gateway.client import GatewayError
from gateway.mapper import day_to_dict, parse_hhmm, service_to_load, status_to_dict
from gateway.server import create_server
from gateway.service import build_dashboard, choose_day


def _service(**overrides):
    service = pb.Service(
        service_date="2026-12-16",
        service_id=190006,
        travel_id="84154561",
        service_name="BRMG03-BRMG01-SSP50.SOW.VEN",
        carrier_name="3ZX TRANSPORTES",
        facility="BRMG03",
        vehicle_type="Carreta",
        transit_time_hours=4.5,
        eta_collection="2026-12-16T23:00:00-03:00",
        recommended_drivers=1,
        status="done",
        travel_status="finished",
        polled_at="2026-12-16T12:00:00Z",
        steps=[
            pb.RouteStep(facility="BRMG03", sequence=1, eta="23:00", etd="01:00",
                         transit_time="01:00"),
            pb.RouteStep(facility="BRMG01", sequence=2, eta="02:00", etd="03:00",
                         transit_time="03:30"),
            pb.RouteStep(facility="SSP50", sequence=3, eta="06:30", etd="08:30",
                         transit_time="00:00"),
        ],
        vehicles=[
            pb.Vehicle(id=1, plate="LTQ7I95", sequence=1, type_name="Cavalo"),
            pb.Vehicle(id=2, plate="UFL9E39", sequence=2, type_name="Carreta"),
        ],
        drivers=[
            pb.Driver(id=10, sequence=2, name="Marcos T."),
            pb.Driver(id=9, sequence=1, name="Diego S."),
        ],
    )
    for field, value in overrides.items():
        setattr(service, field, value)
    return service


def _status():
    return pb.Status(
        last_run=pb.PollRun(
            id=3,
            started_at="2026-12-16T12:00:00Z",
            finished_at="2026-12-16T12:00:05Z",
            status="success",
            services_count=34,
        ),
        last_success=pb.PollRun(
            id=3,
            started_at="2026-12-16T12:00:00Z",
            finished_at="2026-12-16T12:00:05Z",
            status="success",
            services_count=34,
        ),
        next_run_at="2026-12-16T12:15:00Z",
        snapshot_count=490,
        weeks=[
            pb.WeekCoverage(
                start_date="2026-12-14",
                end_date="2026-12-20",
                day_count=7,
                last_polled_at="2026-12-16T12:00:05Z",
            )
        ],
    )


def _days():
    return pb.ListDaysResponse(
        days=[
            pb.DaySummary(
                date="2026-12-15", services=10, both_allocated=5, driver_only=1,
                vehicle_only=2, none_allocated=2, locked_drivers=0, locked_vehicles=1,
                last_polled_at="2026-12-16T12:00:05Z",
            ),
            pb.DaySummary(
                date="2026-12-18", services=4, last_polled_at="2026-12-16T12:00:05Z"
            ),
        ]
    )


class FakeClient:
    def __init__(self, services=None):
        self.services = services if services is not None else [_service()]
        self.requests = []

    def get_status(self):
        return _status()

    def list_days(self, start_date="", end_date=""):
        return _days()

    def list_services(self, date="", start_date="", end_date=""):
        self.requests.append((date, start_date, end_date))
        return pb.ListServicesResponse(
            services=self.services,
            total=len(self.services),
        )


def test_parse_hhmm_and_service_mapping():
    assert parse_hhmm("26:00") == 26.0
    assert parse_hhmm("02:30") == 2.5
    assert parse_hhmm("") == 0.0
    load = service_to_load(_service())
    assert load["id"] == "84154561"
    assert load["etaCollection"] == "2026-12-16T23:00:00-03:00"
    assert load["transit"] == 4.5
    assert load["origin"] == ["BRMG03", ""]
    assert load["dests"] == [["BRMG01", ""], ["SSP50", ""]]
    assert [step["facility"] for step in load["routeSteps"]] == ["BRMG03", "BRMG01", "SSP50"]
    assert load["routeSteps"][0]["eta"] == "23:00"
    assert load["routeSteps"][0]["etd"] == "01:00"
    assert load["vehicle"] == {"plate": "LTQ7I95 + UFL9E39", "type": "Carreta"}
    assert load["drivers"] == ["Diego S.", "Marcos T."]
    assert load["recommendedDrivers"] == 1
    assert load["serviceName"] == "BRMG03-BRMG01-SSP50.SOW.VEN"


def test_service_mapping_fallbacks():
    bare = pb.Service(
        service_date="2026-12-16",
        service_id=1,
        travel_id="",
        service_name="BRSP22-BRSP9.SOW.VEN",
        facility="BRSP22",
        transit_time_hours=12.0,
        recommended_drivers=0,
    )
    load = service_to_load(bare)
    assert load["id"] == "1"
    assert load["origin"] == ["BRSP22", ""]
    assert load["dests"] == [["BRSP9", ""]]
    assert load["vehicle"] is None
    assert load["drivers"] == []
    assert load["recommendedDrivers"] == 2  # expressa (>10h e <128h)

    no_route = pb.Service(travel_id="2", facility="BRSP22", transit_time_hours=5)
    load2 = service_to_load(no_route)
    assert load2["origin"] == ["BRSP22", ""]
    assert load2["dests"] == [["BRSP22", ""]]
    assert load2["recommendedDrivers"] == 1


def test_day_and_status_mapping():
    day = day_to_dict(_days().days[0])
    assert day["bothAllocated"] == 5
    assert day["lockedVehicles"] == 1
    status = status_to_dict(_status())
    assert status["lastSuccessAt"] == "2026-12-16T12:00:05Z"
    assert status["nextRunAt"] == "2026-12-16T12:15:00Z"
    assert status["lastRun"]["servicesCount"] == 34
    assert status["weeks"][0]["dayCount"] == 7


def test_choose_day():
    days = _days().days
    assert choose_day(days, "2026-12-15") == "2026-12-15"
    assert choose_day(days, today="2026-12-15") == "2026-12-15"
    assert choose_day(days, today="2026-12-17") == "2026-12-18"
    assert choose_day(days, today="2026-12-20") == "2026-12-18"
    assert choose_day([], today="2026-12-16") == ""


def test_build_dashboard_defaults_to_today_brt():
    client = FakeClient()
    payload = build_dashboard(client, today="2026-12-16")
    assert payload["startDate"] == "2026-12-18"  # proximo dia com cargas
    assert payload["endDate"] == "2026-12-18"
    assert payload["loads"][0]["id"] == "84154561"
    assert client.requests == [("", "2026-12-18", "2026-12-18")]


def test_build_dashboard_explicit_period_and_validation():
    client = FakeClient()
    payload = build_dashboard(
        client, start_date="2026-12-15", end_date="2026-12-18", today="2026-12-16"
    )
    assert payload["startDate"] == "2026-12-15"
    assert payload["endDate"] == "2026-12-18"
    assert client.requests == [("", "2026-12-15", "2026-12-18")]

    # dia unico retrocompativel
    payload = build_dashboard(client, date="2026-12-15", today="2026-12-16")
    assert payload["startDate"] == payload["endDate"] == "2026-12-15"
    assert client.requests[-1] == ("", "2026-12-15", "2026-12-15")

    with pytest.raises(GatewayError) as err:
        build_dashboard(
            client, start_date="2026-12-18", end_date="2026-12-15", today="2026-12-16"
        )
    assert err.value.http_status == 400


def test_http_server_serves_static_and_api():
    client = FakeClient()
    server = create_server("127.0.0.1", 0, client)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with urllib.request.urlopen(base + "/", timeout=5) as response:
            html = response.read().decode("utf-8")
            assert response.status == 200
            assert "Dashboard de Aloca" in html

        with urllib.request.urlopen(base + "/api/dashboard?date=2026-12-18", timeout=5) as response:
            body = json.loads(response.read().decode("utf-8"))
            assert body["startDate"] == body["endDate"] == "2026-12-18"
            assert body["loads"][0]["id"] == "84154561"
            assert body["status"]["snapshotCount"] == 490
            assert len(body["days"]) == 2

        with urllib.request.urlopen(
            base + "/api/dashboard?start_date=2026-12-15&end_date=2026-12-18", timeout=5
        ) as response:
            body = json.loads(response.read().decode("utf-8"))
            assert body["startDate"] == "2026-12-15"
            assert body["endDate"] == "2026-12-18"

        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(
                base + "/api/dashboard?start_date=2026-12-18&end_date=2026-12-15", timeout=5
            )
        assert err.value.code == 400

        with urllib.request.urlopen(base + "/api/days", timeout=5) as response:
            body = json.loads(response.read().decode("utf-8"))
            assert body["days"][0]["date"] == "2026-12-15"

        with urllib.request.urlopen(base + "/api/status", timeout=5) as response:
            body = json.loads(response.read().decode("utf-8"))
            assert body["snapshotCount"] == 490

        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(base + "/nao-existe", timeout=5)
        assert err.value.code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_http_server_serves_farol_png_preview():
    express = _service(travel_id="84133573", transit_time_hours=19.0, recommended_drivers=2)
    client = FakeClient([_service(), express])
    server = create_server("127.0.0.1", 0, client)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(
            base_url(port) + "/api/farol.png?start_date=2026-12-15&end_date=2026-12-18",
            timeout=5,
        ) as response:
            body = response.read()
            assert response.status == 200
            assert response.headers["Content-Type"] == "image/png"
            assert body[:8] == b"\x89PNG\r\n\x1a\n"
            assert int.from_bytes(body[16:20], "big") == 1080
    finally:
        server.shutdown()
        server.server_close()


def base_url(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def test_http_server_maps_gateway_error():
    class BrokenClient:
        def get_status(self):
            raise GatewayError(400, "date invalido")

    server = create_server("127.0.0.1", 0, BrokenClient())
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5)
        assert err.value.code == 400
        body = json.loads(err.value.read().decode("utf-8"))
        assert body["error"] == "date invalido"
    finally:
        server.shutdown()
        server.server_close()
