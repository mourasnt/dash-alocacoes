"""Servidor HTTP: entrega o index.html e expoe /api/* sobre gRPC."""
from __future__ import annotations

import json
import logging
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .client import GatewayError
from .farol import build_farol
from .mapper import day_to_dict, status_to_dict
from .render import render_farol
from .service import build_dashboard

log = logging.getLogger("dashboard.gateway")

ROOT = Path(__file__).resolve().parent.parent


class GatewayHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], client: Any, static_dir: Path) -> None:
        super().__init__(address, Handler)
        self.client = client
        self.static_dir = static_dir


class Handler(BaseHTTPRequestHandler):
    server_version = "AlocacoesGateway/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        log.info("%s - %s", self.address_string(), fmt % args)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(
        self, status: int, body: bytes, content_type: str, cache: str = "no-store"
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, name: str, content_type: str) -> None:
        path = (self.server.static_dir / name).resolve()
        if path.parent != self.server.static_dir.resolve() or not path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "nao encontrado"})
            return
        body = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        client = self.server.client
        try:
            if path in ("/", "/index.html"):
                self._send_file("index.html", "text/html; charset=utf-8")
                return
            if path == "/favicon.ico":
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
                return
            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True})
                return
            if path == "/api/status":
                self._send_json(HTTPStatus.OK, status_to_dict(client.get_status()))
                return
            if path == "/api/days":
                start = (query.get("start_date") or [""])[0].strip()
                end = (query.get("end_date") or [""])[0].strip()
                response = client.list_days(start_date=start, end_date=end)
                self._send_json(
                    HTTPStatus.OK, {"days": [day_to_dict(day) for day in response.days]}
                )
                return
            if path == "/api/dashboard":
                date = (query.get("date") or [""])[0].strip()
                start = (query.get("start_date") or [""])[0].strip()
                end = (query.get("end_date") or [""])[0].strip()
                self._send_json(
                    HTTPStatus.OK,
                    build_dashboard(client, date=date, start_date=start, end_date=end),
                )
                return
            if path == "/api/farol.png":
                date = (query.get("date") or [""])[0].strip()
                start = (query.get("start_date") or [""])[0].strip()
                end = (query.get("end_date") or [""])[0].strip()
                payload = build_dashboard(
                    client, date=date, start_date=start, end_date=end
                )
                max_rows = int(os.environ.get("FAROL_MAX_ROWS", "15"))
                past_hours = int(os.environ.get("FAROL_WINDOW_PAST_HOURS", "4"))
                future_hours = int(os.environ.get("FAROL_WINDOW_FUTURE_HOURS", "12"))
                farol = build_farol(
                    payload,
                    max_rows=max_rows,
                    past_hours=past_hours,
                    future_hours=future_hours,
                )
                image = render_farol(farol)
                self._send_bytes(
                    HTTPStatus.OK,
                    image,
                    "image/png",
                    cache="no-cache",
                )
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "rota nao encontrada"})
        except GatewayError as exc:
            self._send_json(exc.http_status, {"error": exc.message})
        except Exception as exc:  # noqa: BLE001
            log.exception("erro ao atender %s", path)
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})


def create_server(
    host: str, port: int, client: Any, static_dir: Path | None = None
) -> GatewayHTTPServer:
    return GatewayHTTPServer((host, port), client, static_dir or ROOT)
