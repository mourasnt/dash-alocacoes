from __future__ import annotations

import base64
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from alocacao.v1 import alocacao_pb2 as pb
from gateway.evolution import EvolutionClient, EvolutionError
from gateway.farol import build_farol
from gateway.notifier import (
    Notifier,
    Settings,
    decide,
    load_state,
    save_state,
    send_farol_now,
)
from gateway.render import render_farol

BRT = timezone(timedelta(hours=-3))


class _FakeEvolution:
    def __init__(
        self,
        status: int = 201,
        body: dict | None = None,
        participants: list[dict] | None = None,
    ) -> None:
        self.requests: list[dict] = []
        self.gets: list[dict] = []
        self.status = status
        self.body = body if body is not None else {"status": "PENDING"}
        self.participants = participants if participants is not None else []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, status: int, data: dict) -> None:
                payload = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                outer.gets.append(
                    {
                        "path": self.path,
                        "apikey": self.headers.get("apikey"),
                    }
                )
                self._reply(200, {"participants": outer.participants})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                outer.requests.append(
                    {
                        "path": self.path,
                        "apikey": self.headers.get("apikey"),
                        "content_type": self.headers.get("Content-Type"),
                        "json": json.loads(raw.decode("utf-8")),
                    }
                )
                self._reply(outer.status, outer.body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_evolution_send_media_payload():
    fake = _FakeEvolution()
    try:
        client = EvolutionClient(fake.url, "farol", "secret", timeout=5)
        result = client.send_media(
            number="5511931664049",
            image=b"\x89PNG fake",
            caption="Farol",
            filename="farol.png",
            mentioned=["5511988888888"],
            mention_everyone=True,
        )
        assert result["status"] == "PENDING"
        assert len(fake.requests) == 1
        request = fake.requests[0]
        assert request["path"] == "/message/sendMedia/farol"
        assert request["apikey"] == "secret"
        assert request["content_type"] == "application/json"
        body = request["json"]
        assert body["number"] == "5511931664049"
        assert body["mediatype"] == "image"
        assert body["mimetype"] == "image/png"
        assert body["fileName"] == "farol.png"
        assert base64.b64decode(body["media"]) == b"\x89PNG fake"
        assert body["caption"] == "Farol"
        assert body["mentionsEveryOne"] is True
        assert body["mentioned"] == ["5511988888888"]
    finally:
        fake.close()


def test_evolution_group_participants_returns_phone_numbers():
    fake = _FakeEvolution(
        participants=[
            {"id": "165790653366341@lid", "phoneNumber": "5511991498871@s.whatsapp.net"},
            {"id": "5511969231989@s.whatsapp.net"},
            {"id": "90946469413037@lid"},
            {"id": "x@lid", "phoneNumber": "5511991498871@s.whatsapp.net"},
        ]
    )
    try:
        client = EvolutionClient(fake.url, "farol", "secret", timeout=5)
        numbers = client.group_participants("120363414431205578@g.us")
        assert numbers == ["5511991498871", "5511969231989"]
        assert fake.gets[0]["path"] == (
            "/group/participants/farol?groupJid=120363414431205578%40g.us"
        )
        assert fake.gets[0]["apikey"] == "secret"
    finally:
        fake.close()


def test_evolution_send_media_reports_http_error():
    fake = _FakeEvolution(status=500, body={"error": "instancia desconectada"})
    try:
        client = EvolutionClient(fake.url, "farol", "secret", timeout=5)
        with pytest.raises(EvolutionError) as err:
            client.send_media("5511999999999", b"img", "cap", "f.png")
        assert "500" in str(err.value)
        assert "instancia desconectada" in str(err.value)
    finally:
        fake.close()


class _FakeGrpcClient:
    def __init__(self, services: list[pb.Service], last_success: str) -> None:
        self.services = services
        self.last_success = last_success

    def get_status(self):
        run = pb.PollRun(
            id=1,
            started_at=self.last_success,
            finished_at=self.last_success,
            status="success",
            services_count=len(self.services),
        )
        return pb.Status(
            last_run=run,
            last_success=run,
            next_run_at="2026-12-16T12:30:00Z",
            snapshot_count=len(self.services),
        )

    def list_days(self, start_date="", end_date=""):
        return pb.ListDaysResponse(
            days=[pb.DaySummary(date="2026-12-16", services=len(self.services))]
        )

    def list_services(self, date="", start_date="", end_date=""):
        return pb.ListServicesResponse(services=self.services, total=len(self.services))


def _express_service(travel_id="84133573", eta="2026-12-16T16:00:00-03:00"):
    return pb.Service(
        service_date="2026-12-16",
        service_id=int(travel_id),
        travel_id=travel_id,
        service_name="BRXSP17-SES2.SOW.VEN",
        transit_time_hours=19.0,
        eta_collection=eta,
        recommended_drivers=2,
        steps=[
            pb.RouteStep(facility="BRXSP17", sequence=1, eta="04:00"),
            pb.RouteStep(facility="SES2", sequence=2, eta="23:00"),
        ],
    )


class _FakeSender:
    def __init__(
        self, fail: bool = False, participants: list[str] | None = None
    ) -> None:
        self.calls: list[dict] = []
        self.fail = fail
        self.participants = list(participants or [])
        self.participants_calls: list[str] = []

    def group_participants(self, group_jid):
        self.participants_calls.append(group_jid)
        return list(self.participants)

    def send_media(
        self,
        number,
        image,
        caption,
        filename,
        mentioned=None,
        mention_everyone=False,
    ):
        self.calls.append(
            {
                "number": number,
                "image": image,
                "caption": caption,
                "filename": filename,
                "mentioned": mentioned,
                "mention_everyone": mention_everyone,
            }
        )
        if self.fail:
            raise EvolutionError("falhou")
        return {"status": "PENDING"}


def _settings(tmp_path, **overrides) -> Settings:
    base = dict(
        number="5511931664049",
        instance="farol",
        evolution_base_url="http://localhost:8081",
        evolution_api_key="secret",
        interval_seconds=1800,
        delay_seconds=60,
        retry_seconds=300,
        max_rows=15,
        state_path=tmp_path / "state.json",
    )
    base.update(overrides)
    return Settings(**base)


def _status(last_success: str) -> dict:
    return {"lastSuccessAt": last_success, "nextRunAt": "2026-12-16T12:30:00Z"}


def test_decide_sends_one_minute_after_new_collection():
    now = datetime(2026, 12, 16, 12, 1, tzinfo=timezone.utc)
    send, _ = decide({}, _status("2026-12-16T12:00:00Z"), now - timedelta(seconds=30))
    assert send is False
    send, _ = decide({}, _status("2026-12-16T12:00:00Z"), now + timedelta(seconds=1))
    assert send is True


def test_decide_respects_interval_and_avoids_duplicates():
    status = _status("2026-12-16T12:00:00Z")
    sent = {
        "lastSentAt": (datetime(2026, 12, 16, 12, 1, tzinfo=timezone.utc)).isoformat(),
        "lastSentSuccessAt": "2026-12-16T12:00:00Z",
    }
    assert decide(sent, status, datetime(2026, 12, 16, 12, 5, tzinfo=timezone.utc))[0] is False

    # nova coleta as 12:15 + 1 min, mas ainda dentro dos 30 min desde o envio
    newer = _status("2026-12-16T12:15:00Z")
    assert decide(sent, newer, datetime(2026, 12, 16, 12, 16, 5, tzinfo=timezone.utc))[0] is False
    # as 12:31 completa 30 min do envio anterior e 1 min da coleta das 12:30
    newest = _status("2026-12-16T12:30:00Z")
    assert decide(sent, newest, datetime(2026, 12, 16, 12, 31, 5, tzinfo=timezone.utc))[0] is True


def test_decide_retries_after_failure_with_backoff():
    status = _status("2026-12-16T12:00:00Z")
    failed = {
        "lastError": "falhou",
        "lastAttemptAt": "2026-12-16T12:01:05+00:00",
    }
    assert decide(failed, status, datetime(2026, 12, 16, 12, 2, tzinfo=timezone.utc))[0] is False
    assert decide(failed, status, datetime(2026, 12, 16, 12, 6, 10, tzinfo=timezone.utc))[0] is True


def test_notifier_tick_sends_and_persists_state(tmp_path):
    settings = _settings(tmp_path)
    sender = _FakeSender()
    client = _FakeGrpcClient([_express_service()], last_success="2026-12-16T12:00:00Z")
    notifier = Notifier(client, sender, settings)
    now = datetime(2026, 12, 16, 12, 1, 5, tzinfo=timezone.utc)

    assert notifier.tick(now) is True
    assert len(sender.calls) == 1
    call = sender.calls[0]
    assert call["number"] == "5511931664049"
    assert call["image"][:8] == b"\x89PNG\r\n\x1a\n"
    assert call["filename"] == "farol-alocacoes-20261216-0901.png"
    assert "1 carga expressa com pendência" in call["caption"]

    saved = load_state(settings.state_path)
    assert saved["lastSentSuccessAt"] == "2026-12-16T12:00:00Z"
    assert saved["lastSentAt"]
    assert saved["lastError"] == ""

    # mesma coleta e dentro do intervalo: nao reenvia
    assert notifier.tick(now + timedelta(minutes=2)) is False
    assert len(sender.calls) == 1

    # apos restart, estado persistido evita duplicidade
    restarted = Notifier(client, sender, settings)
    assert restarted.tick(now + timedelta(minutes=3)) is False
    assert len(sender.calls) == 1


def test_notifier_mentions_all_participants_below_message(tmp_path):
    settings = _settings(
        tmp_path,
        number="120363414431205578@g.us",
        mention_everyone=True,
    )
    sender = _FakeSender(participants=["5511991498871", "5511969231989"])
    client = _FakeGrpcClient([_express_service()], last_success="2026-12-16T12:00:00Z")
    notifier = Notifier(client, sender, settings)
    now = datetime(2026, 12, 16, 12, 1, 5, tzinfo=timezone.utc)

    assert notifier.tick(now) is True
    call = sender.calls[0]
    assert sender.participants_calls == ["120363414431205578@g.us"]
    assert call["mention_everyone"] is False
    assert call["mentioned"] == ["5511991498871", "5511969231989"]
    assert "@all" not in call["caption"]
    assert call["caption"].endswith(
        "\n\n\n@5511991498871 @5511969231989"
    )
    assert call["caption"].startswith("Farol de Alocações")


def test_notifier_skips_mentions_when_no_pending_loads(tmp_path):
    service = _express_service()
    service.drivers.extend(
        [
            pb.Driver(id=1, sequence=1, name="Ana"),
            pb.Driver(id=2, sequence=2, name="Bia"),
        ]
    )
    service.vehicles.extend(
        [pb.Vehicle(id=1, plate="ABC1D23", sequence=1, type_name="Cavalo")]
    )
    settings = _settings(
        tmp_path,
        number="120363414431205578@g.us",
        mention_everyone=True,
    )
    sender = _FakeSender(participants=["5511991498871", "5511969231989"])
    client = _FakeGrpcClient([service], last_success="2026-12-16T12:00:00Z")
    notifier = Notifier(client, sender, settings)
    now = datetime(2026, 12, 16, 12, 1, 5, tzinfo=timezone.utc)

    assert notifier.tick(now) is True
    call = sender.calls[0]
    assert sender.participants_calls == []
    assert call["mentioned"] == []
    assert call["caption"] == (
        "Farol de Alocações — 16/12 09:01\nNenhuma carga expressa com pendência"
    )


def test_notifier_uses_explicit_mentioned_list(tmp_path):
    settings = _settings(
        tmp_path,
        number="120363414431205578@g.us",
        mention_everyone=True,
        mentioned=("5511988888888",),
    )
    sender = _FakeSender(participants=["5511991498871"])
    client = _FakeGrpcClient([_express_service()], last_success="2026-12-16T12:00:00Z")
    notifier = Notifier(client, sender, settings)
    now = datetime(2026, 12, 16, 12, 1, 5, tzinfo=timezone.utc)

    assert notifier.tick(now) is True
    call = sender.calls[0]
    assert sender.participants_calls == []
    assert call["mentioned"] == ["5511988888888"]
    assert call["caption"].endswith("\n\n\n@5511988888888")


def test_notifier_mentions_fallback_when_participants_fail(tmp_path):
    class _BrokenSender(_FakeSender):
        def group_participants(self, group_jid):
            raise EvolutionError("grupo indisponivel")

    settings = _settings(
        tmp_path,
        number="120363414431205578@g.us",
        mention_everyone=True,
    )
    sender = _BrokenSender()
    client = _FakeGrpcClient([_express_service()], last_success="2026-12-16T12:00:00Z")
    notifier = Notifier(client, sender, settings)
    now = datetime(2026, 12, 16, 12, 1, 5, tzinfo=timezone.utc)

    assert notifier.tick(now) is True
    call = sender.calls[0]
    assert call["mentioned"] == []
    assert call["caption"].endswith("1 carga expressa com pendência")


def test_notifier_does_not_mention_direct_number(tmp_path):
    settings = _settings(tmp_path, number="5511931664049")
    sender = _FakeSender(participants=["5511991498871"])
    client = _FakeGrpcClient([_express_service()], last_success="2026-12-16T12:00:00Z")
    notifier = Notifier(client, sender, settings)
    now = datetime(2026, 12, 16, 12, 1, 5, tzinfo=timezone.utc)

    assert notifier.tick(now) is True
    assert sender.participants_calls == []
    assert sender.calls[0]["mentioned"] == []
    assert sender.calls[0]["caption"] == (
        "Farol de Alocações — 16/12 09:01\n1 carga expressa com pendência"
    )


def test_notifier_tick_records_failure_and_retries(tmp_path):
    settings = _settings(tmp_path)
    sender = _FakeSender(fail=True)
    client = _FakeGrpcClient([_express_service()], last_success="2026-12-16T12:00:00Z")
    notifier = Notifier(client, sender, settings)
    now = datetime(2026, 12, 16, 12, 1, 5, tzinfo=timezone.utc)

    assert notifier.tick(now) is False
    saved = load_state(settings.state_path)
    assert saved["lastError"] == "falhou"
    assert "lastSentAt" not in saved

    sender.fail = False
    assert notifier.tick(now + timedelta(seconds=301)) is True
    saved = load_state(settings.state_path)
    assert saved["lastError"] == ""
    assert saved["lastSentSuccessAt"] == "2026-12-16T12:00:00Z"


def test_send_farol_now_uses_override_number_and_keeps_state(tmp_path):
    settings = _settings(tmp_path)
    sender = _FakeSender()
    client = _FakeGrpcClient([_express_service()], last_success="2026-12-16T12:00:00Z")
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    farol = send_farol_now(client, sender, settings, number="5511900000000", now=now)

    assert farol.total == 1
    assert len(sender.calls) == 1
    assert sender.calls[0]["number"] == "5511900000000"
    assert sender.calls[0]["image"][:8] == b"\x89PNG\r\n\x1a\n"
    assert not settings.state_path.exists()


def test_state_roundtrip_and_corrupt_file(tmp_path):
    path = tmp_path / "nested" / "state.json"
    save_state(path, {"lastSentAt": "2026-12-16T12:01:00+00:00"})
    assert load_state(path) == {"lastSentAt": "2026-12-16T12:01:00+00:00"}

    path.write_text("nao e json", encoding="utf-8")
    assert load_state(path) == {}
    assert load_state(tmp_path / "missing.json") == {}
