"""Servidor gRPC do microservico de alocacao."""
from __future__ import annotations

import inspect
import logging
from datetime import date, datetime, timezone
from typing import Any

import grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from grpc_reflection.v1alpha import reflection

from .v1 import alocacao_pb2 as pb
from .v1 import alocacao_pb2_grpc as pb_grpc
from .collector import Collector
from .db import Repository, decode_page_token, encode_page_token

log = logging.getLogger("alocacao.server")

DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 1000


def _parse_date(value: str, field: str) -> date | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} invalido (use YYYY-MM-DD): {value!r}") from exc


def _page_args(page_size: int, page_token: str) -> tuple[int, int]:
    size = page_size if page_size > 0 else DEFAULT_PAGE_SIZE
    size = min(size, MAX_PAGE_SIZE)
    return size, decode_page_token(page_token)


def _week_result(week: dict[str, Any]) -> pb.WeekResult:
    return pb.WeekResult(
        start_date=str(week.get("start_date", "")),
        end_date=str(week.get("end_date", "")),
        services_count=int(week.get("services_count", 0) or 0),
        error=str(week.get("error", "") or ""),
    )


def _poll_run(run: dict[str, Any] | None) -> pb.PollRun | None:
    if not run:
        return None
    return pb.PollRun(
        id=int(run.get("id", 0)),
        started_at=str(run.get("started_at", "")),
        finished_at=str(run.get("finished_at", "")),
        status=str(run.get("status", "")),
        services_count=int(run.get("services_count", 0)),
        error=str(run.get("error", "") or ""),
        weeks=[_week_result(w) for w in (run.get("weeks") or []) if isinstance(w, dict)],
    )


def _driver(item: dict[str, Any]) -> pb.Driver:
    return pb.Driver(
        id=int(item.get("ID") or 0),
        sequence=int(item.get("sequence") or 0),
        name=str(item.get("name") or ""),
        document_type=str(item.get("documentType") or ""),
        document_value=str(item.get("documentValue") or ""),
        status=str(item.get("status") or ""),
    )


def _vehicle(item: dict[str, Any]) -> pb.Vehicle:
    vtype = item.get("type") if isinstance(item.get("type"), dict) else {}
    return pb.Vehicle(
        id=int(item.get("ID") or 0),
        plate=str(item.get("plate") or ""),
        sequence=int(item.get("sequence") or 0),
        type_name=str(vtype.get("name") or ""),
    )


def _parse_hhmm(value: Any) -> float:
    """Converte 'HH:MM' (horas podem passar de 24) em horas decimais."""
    text = str(value or "").strip()
    if ":" not in text:
        return 0.0
    try:
        hours, minutes = text.split(":", 1)
        return int(hours) + int(minutes[:2]) / 60.0
    except (ValueError, TypeError):
        return 0.0


def _raw_route(row: dict[str, Any]) -> tuple[list[pb.RouteStep], float, str, int]:
    raw = row.get("raw")
    if not isinstance(raw, dict):
        raw = {}
    raw_steps = [s for s in (raw.get("steps") or []) if isinstance(s, dict)]
    raw_steps.sort(key=lambda s: int(s.get("sequence") or 0))
    steps = [
        pb.RouteStep(
            facility=str(s.get("facility") or ""),
            sequence=int(s.get("sequence") or 0),
            eta=str(s.get("ETA") or ""),
            etd=str(s.get("ETD") or ""),
            transit_time=str(s.get("transitTime") or ""),
        )
        for s in raw_steps
    ]
    transit_hours = _parse_hhmm(raw.get("total_transit_time"))
    eta_collection = ""
    if steps and steps[0].eta:
        service_date = str(row.get("service_date", ""))[:10]
        if service_date:
            eta_collection = f"{service_date}T{steps[0].eta}:00-03:00"
    if not eta_collection:
        limit = raw.get("limitDate")
        if isinstance(limit, str):
            eta_collection = limit
    recommended = int(raw.get("recommended_drivers") or 0)
    return steps, transit_hours, eta_collection, recommended


def _service(row: dict[str, Any]) -> pb.Service:
    drivers = row.get("drivers") or []
    vehicles = row.get("vehicles") or []
    if isinstance(drivers, str):
        drivers = []
    if isinstance(vehicles, str):
        vehicles = []
    steps, transit_hours, eta_collection, recommended = _raw_route(row)
    return pb.Service(
        service_date=str(row.get("service_date", "")),
        service_id=int(row.get("service_id") or 0),
        travel_id=str(row.get("travel_id", "")),
        service_name=str(row.get("service_name", "")),
        carrier_name=str(row.get("carrier_name", "")),
        facility=str(row.get("facility", "")),
        vehicle_type=str(row.get("vehicle_type", "")),
        driver_allocated=bool(row.get("driver_allocated")),
        vehicle_allocated=bool(row.get("vehicle_allocated")),
        drivers=[_driver(d) for d in drivers if isinstance(d, dict)],
        vehicles=[_vehicle(v) for v in vehicles if isinstance(v, dict)],
        status=str(row.get("status", "")),
        travel_status=str(row.get("travel_status", "")),
        locked=bool(row.get("locked")),
        locked_driver=bool(row.get("locked_driver")),
        locked_driver_reason=str(row.get("locked_driver_reason") or ""),
        locked_vehicle=bool(row.get("locked_vehicle")),
        locked_vehicle_reason=str(row.get("locked_vehicle_reason") or ""),
        polled_at=str(row.get("polled_at", "")),
        steps=steps,
        transit_time_hours=transit_hours,
        eta_collection=eta_collection,
        recommended_drivers=recommended,
    )


class AlocacaoServicer(pb_grpc.AlocacaoServiceServicer):
    def __init__(self, repo: Repository, collector: Collector | None = None) -> None:
        self.repo = repo
        self.collector = collector

    async def GetStatus(self, request, context) -> pb.Status:  # noqa: N802
        data = await self.repo.get_status()
        next_run = ""
        if self.collector is not None and self.collector.next_run_at is not None:
            next_at = self.collector.next_run_at
            if next_at.tzinfo is None:
                next_at = next_at.replace(tzinfo=timezone.utc)
            next_run = next_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        last_run = _poll_run(data.get("last_run"))
        current_error = ""
        if data.get("last_run") and data["last_run"].get("status") in ("error", "partial"):
            current_error = data["last_run"].get("error") or ""
        weeks = [
            pb.WeekCoverage(
                start_date=w.get("start_date", ""),
                end_date=w.get("end_date", ""),
                day_count=int(w.get("day_count", 0)),
                last_polled_at=w.get("last_polled_at", ""),
            )
            for w in data.get("weeks", [])
        ]
        return pb.Status(
            last_run=last_run,
            last_success=_poll_run(data.get("last_success")),
            next_run_at=next_run,
            snapshot_count=int(data.get("snapshot_count", 0)),
            weeks=weeks,
            current_error=current_error,
        )

    async def ListDays(self, request, context) -> pb.ListDaysResponse:  # noqa: N802
        try:
            start = _parse_date(request.start_date, "start_date")
            end = _parse_date(request.end_date, "end_date")
            if start and end and start > end:
                raise ValueError("start_date maior que end_date")
        except ValueError as exc:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(exc))
        rows = await self.repo.list_days(start, end)
        return pb.ListDaysResponse(
            days=[
                pb.DaySummary(
                    date=r["date"],
                    services=int(r["services"]),
                    both_allocated=int(r["both_allocated"]),
                    driver_only=int(r["driver_only"]),
                    vehicle_only=int(r["vehicle_only"]),
                    none_allocated=int(r["none_allocated"]),
                    locked_drivers=int(r["locked_drivers"]),
                    locked_vehicles=int(r["locked_vehicles"]),
                    last_polled_at=str(r["last_polled_at"]),
                )
                for r in rows
            ]
        )

    async def ListServices(self, request, context) -> pb.ListServicesResponse:  # noqa: N802
        try:
            day = _parse_date(request.date, "date")
            start = day or _parse_date(request.start_date, "start_date")
            end = day or _parse_date(request.end_date, "end_date")
            if start and end and start > end:
                raise ValueError("start_date maior que end_date")
            size, offset = _page_args(request.page_size, request.page_token)
        except ValueError as exc:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(exc))
        driver_alloc = (
            request.driver_allocated if request.HasField("driver_allocated") else None
        )
        vehicle_alloc = (
            request.vehicle_allocated if request.HasField("vehicle_allocated") else None
        )
        locked = request.locked if request.HasField("locked") else None
        rows, total = await self.repo.list_services(
            start=start,
            end=end,
            carrier=request.carrier.strip(),
            facility=request.facility.strip(),
            driver_allocated=driver_alloc,
            vehicle_allocated=vehicle_alloc,
            locked=locked,
            page_size=size,
            offset=offset,
        )
        next_token = encode_page_token(offset + size) if offset + size < total else ""
        return pb.ListServicesResponse(
            services=[_service(r) for r in rows],
            next_page_token=next_token,
            total=total,
        )

    async def GetServiceHistory(self, request, context) -> pb.GetServiceHistoryResponse:  # noqa: N802
        try:
            day = _parse_date(request.date, "date")
            start = day or _parse_date(request.start_date, "start_date")
            end = day or _parse_date(request.end_date, "end_date")
            if start and end and start > end:
                raise ValueError("start_date maior que end_date")
            if not request.travel_id and not request.service_id:
                raise ValueError("informe travel_id ou service_id")
            size, offset = _page_args(request.page_size, request.page_token)
        except ValueError as exc:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(exc))
        rows, total = await self.repo.get_history(
            travel_id=request.travel_id.strip(),
            service_id=int(request.service_id),
            start=start,
            end=end,
            page_size=size,
            offset=offset,
        )
        next_token = encode_page_token(offset + size) if offset + size < total else ""
        return pb.GetServiceHistoryResponse(
            snapshots=[_service(r) for r in rows],
            next_page_token=next_token,
            total=total,
        )


class ApiKeyInterceptor(grpc.aio.ServerInterceptor):
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def intercept_service(self, continuation, handler_call_details):
        handler = await continuation(handler_call_details)
        if handler is None or not self.api_key:
            return handler
        method = handler_call_details.method or ""
        if method.startswith("/grpc.health."):
            return handler
        metadata = dict(handler_call_details.invocation_metadata or [])
        if metadata.get("x-api-key") == self.api_key:
            return handler

        async def abort(request, context):
            await context.abort(grpc.StatusCode.UNAUTHENTICATED, "invalid or missing x-api-key")

        if handler.unary_unary:
            return grpc.unary_unary_rpc_method_handler(
                abort,
                request_deserializer=handler.request_deserializer,
                response_serializer=handler.response_serializer,
            )
        return handler


async def create_server(
    repo: Repository,
    collector: Collector | None,
    port: int,
    api_key: str = "",
) -> tuple[grpc.aio.Server, int]:
    interceptors = [ApiKeyInterceptor(api_key)] if api_key else []
    server = grpc.aio.server(interceptors=interceptors)
    pb_grpc.add_AlocacaoServiceServicer_to_server(AlocacaoServicer(repo, collector), server)

    health_servicer = health.aio.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)
    for service_name in ("", pb.DESCRIPTOR.services_by_name["AlocacaoService"].full_name):
        result = health_servicer.set(service_name, health_pb2.HealthCheckResponse.SERVING)
        if inspect.isawaitable(result):
            await result

    reflection.enable_server_reflection(
        (
            pb.DESCRIPTOR.services_by_name["AlocacaoService"].full_name,
            health_pb2.DESCRIPTOR.services_by_name["Health"].full_name,
            reflection.SERVICE_NAME,
        ),
        server,
    )
    address = f"[::]:{port}"
    bound = server.add_insecure_port(address)
    if bound == 0:
        raise RuntimeError(f"nao consegui abrir a porta gRPC {port}")
    log.info("gRPC ouvindo em %s (api key: %s)", address, "sim" if api_key else "nao")
    return server, bound
