from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import grpc
import pytest
from grpc_health.v1 import health_pb2, health_pb2_grpc

from alocacao.v1 import alocacao_pb2 as pb
from alocacao.v1 import alocacao_pb2_grpc as pb_grpc
from alocacao.server import create_server


def _row(**overrides):
    row = {
        "service_date": "2026-12-15",
        "service_id": 183795,
        "travel_id": "84134114",
        "service_name": "BRES01-SRJ4.SOW.VEN",
        "carrier_name": "3ZX TRANSPORTES",
        "facility": "BRES01",
        "vehicle_type": "Truck",
        "driver_allocated": True,
        "vehicle_allocated": True,
        "drivers": [{"ID": 1, "sequence": 1, "name": "Jhonny", "documentType": "CPF",
                     "documentValue": "17628230717", "status": "active"}],
        "vehicles": [{"ID": 2, "plate": "SFS6G10", "sequence": 1,
                      "type": {"ID": 23, "name": "Truck"}}],
        "status": "done",
        "travel_status": "started",
        "locked": False,
        "locked_driver": False,
        "locked_driver_reason": "",
        "locked_vehicle": True,
        "locked_vehicle_reason": "No permitido",
        "polled_at": "2026-12-15T12:00:00Z",
        "raw": {
            "total_transit_time": "26:00",
            "recommended_drivers": 2,
            "limitDate": "2026-12-15T06:00:00-03:00",
            "steps": [
                {"sequence": 2, "facility": "SRJ4", "ETA": "08:00", "ETD": "10:00",
                 "transitTime": "00:00"},
                {"sequence": 1, "facility": "BRES01", "ETA": "06:00", "ETD": "08:00",
                 "transitTime": "26:00"},
            ],
        },
    }
    row.update(overrides)
    return row


class FakeRepo:
    def __init__(self) -> None:
        self.last_list_kwargs = None

    async def get_status(self):
        return {
            "last_run": {
                "id": 7,
                "started_at": "2026-12-15T12:00:00Z",
                "finished_at": "2026-12-15T12:00:05Z",
                "status": "success",
                "services_count": 1,
                "error": "",
                "weeks": [
                    {"start_date": "2026-12-14", "end_date": "2026-12-20",
                     "services_count": 1, "error": ""}
                ],
            },
            "last_success": None,
            "snapshot_count": 1,
            "weeks": [
                {"start_date": "2026-12-14", "end_date": "2026-12-20",
                 "day_count": 1, "last_polled_at": "2026-12-15T12:00:05Z"}
            ],
        }

    async def list_days(self, start, end):
        return [
            {"date": "2026-12-15", "services": 1, "both_allocated": 1, "driver_only": 0,
             "vehicle_only": 0, "none_allocated": 0, "locked_drivers": 0, "locked_vehicles": 1,
             "last_polled_at": "2026-12-15T12:00:05Z"}
        ]

    async def list_services(self, **kwargs):
        self.last_list_kwargs = kwargs
        if kwargs["offset"] > 0:
            return [], 2
        return [_row()], 2

    async def get_history(self, **kwargs):
        return [_row(), _row(polled_at="2026-12-15T12:15:00Z")], 2


class StubCollector:
    next_run_at = datetime(2026, 12, 15, 12, 15, tzinfo=timezone.utc)


async def _start(repo, api_key=""):
    server, port = await create_server(repo, StubCollector(), 0, api_key)
    await server.start()
    return server, port


def test_grpc_endpoints_roundtrip_and_validation():
    async def scenario():
        repo = FakeRepo()
        server, port = await _start(repo)
        channel = grpc.aio.insecure_channel(f"localhost:{port}")
        try:
            stub = pb_grpc.AlocacaoServiceStub(channel)
            status = await stub.GetStatus(pb.GetStatusRequest())
            assert status.last_run.id == 7
            assert status.next_run_at == "2026-12-15T12:15:00Z"
            assert status.snapshot_count == 1
            assert status.weeks[0].day_count == 1

            days = await stub.ListDays(pb.ListDaysRequest())
            assert days.days[0].services == 1
            assert days.days[0].locked_vehicles == 1

            page1 = await stub.ListServices(
                pb.ListServicesRequest(date="2026-12-15", page_size=1)
            )
            assert page1.total == 2
            assert page1.next_page_token
            svc = page1.services[0]
            assert svc.travel_id == "84134114"
            assert svc.drivers[0].name == "Jhonny"
            assert svc.vehicles[0].plate == "SFS6G10"
            assert svc.locked_vehicle_reason == "No permitido"
            assert svc.transit_time_hours == 26.0
            assert svc.eta_collection == "2026-12-15T06:00:00-03:00"
            assert svc.recommended_drivers == 2
            assert [s.facility for s in svc.steps] == ["BRES01", "SRJ4"]
            assert svc.steps[0].eta == "06:00"
            assert svc.steps[0].transit_time == "26:00"
            assert repo.last_list_kwargs["driver_allocated"] is None

            page2 = await stub.ListServices(
                pb.ListServicesRequest(page_token=page1.next_page_token, page_size=1)
            )
            assert page2.services == []
            assert page2.next_page_token == ""
            assert repo.last_list_kwargs["offset"] == 1

            hist = await stub.GetServiceHistory(
                pb.GetServiceHistoryRequest(travel_id="84134114")
            )
            assert hist.total == 2
            assert len(hist.snapshots) == 2

            with pytest.raises(grpc.aio.AioRpcError) as err:
                await stub.ListServices(pb.ListServicesRequest(date="15/12/2026"))
            assert err.value.code() == grpc.StatusCode.INVALID_ARGUMENT

            with pytest.raises(grpc.aio.AioRpcError) as err:
                await stub.GetServiceHistory(pb.GetServiceHistoryRequest())
            assert err.value.code() == grpc.StatusCode.INVALID_ARGUMENT

            health_stub = health_pb2_grpc.HealthStub(channel)
            resp = await health_stub.Check(health_pb2.HealthCheckRequest())
            assert resp.status == health_pb2.HealthCheckResponse.SERVING
        finally:
            await channel.close()
            await server.stop(0)

    asyncio.run(scenario())


def test_grpc_api_key_interceptor():
    async def scenario():
        repo = FakeRepo()
        server, port = await _start(repo, api_key="segredo")
        channel = grpc.aio.insecure_channel(f"localhost:{port}")
        try:
            stub = pb_grpc.AlocacaoServiceStub(channel)
            with pytest.raises(grpc.aio.AioRpcError) as err:
                await stub.GetStatus(pb.GetStatusRequest())
            assert err.value.code() == grpc.StatusCode.UNAUTHENTICATED

            ok = await stub.GetStatus(
                pb.GetStatusRequest(), metadata=(("x-api-key", "segredo"),)
            )
            assert ok.last_run.id == 7

            # health nao exige api key
            health_stub = health_pb2_grpc.HealthStub(channel)
            resp = await health_stub.Check(health_pb2.HealthCheckRequest())
            assert resp.status == health_pb2.HealthCheckResponse.SERVING
        finally:
            await channel.close()
            await server.stop(0)

    asyncio.run(scenario())
