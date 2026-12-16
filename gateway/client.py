"""Cliente gRPC do servico alocacao.v1.AlocacaoService."""
from __future__ import annotations

import grpc

from alocacao.v1 import alocacao_pb2 as pb
from alocacao.v1 import alocacao_pb2_grpc as pb_grpc

MAX_PAGE_SIZE = 1000


class GatewayError(Exception):
    def __init__(self, http_status: int, message: str) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.message = message


class GrpcAlocacaoClient:
    def __init__(self, target: str, api_key: str = "", timeout: float = 15.0) -> None:
        self.channel = grpc.insecure_channel(target)
        self.stub = pb_grpc.AlocacaoServiceStub(self.channel)
        self.metadata = (("x-api-key", api_key),) if api_key else None
        self.timeout = timeout

    def close(self) -> None:
        self.channel.close()

    def _call(self, method, request):
        try:
            return method(request, timeout=self.timeout, metadata=self.metadata)
        except grpc.RpcError as exc:
            code = exc.code() if hasattr(exc, "code") else None
            details = exc.details() if hasattr(exc, "details") else str(exc)
            http_status = 400 if code == grpc.StatusCode.INVALID_ARGUMENT else 502
            raise GatewayError(http_status, details or str(exc)) from exc

    def get_status(self) -> pb.Status:
        return self._call(self.stub.GetStatus, pb.GetStatusRequest())

    def list_days(self, start_date: str = "", end_date: str = "") -> pb.ListDaysResponse:
        return self._call(
            self.stub.ListDays,
            pb.ListDaysRequest(start_date=start_date, end_date=end_date),
        )

    def list_services(
        self, date: str = "", start_date: str = "", end_date: str = ""
    ) -> pb.ListServicesResponse:
        page_token = ""
        services = []
        total = 0
        while True:
            request = pb.ListServicesRequest(
                date=date,
                start_date=start_date,
                end_date=end_date,
                page_size=MAX_PAGE_SIZE,
                page_token=page_token,
            )
            response = self._call(self.stub.ListServices, request)
            services.extend(response.services)
            total = response.total
            page_token = response.next_page_token
            if not page_token or not response.services:
                break
        return pb.ListServicesResponse(services=services, total=total)
