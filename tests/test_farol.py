from __future__ import annotations

from datetime import datetime, timedelta, timezone

from gateway.farol import (
    build_farol,
    caption,
    filename,
    format_countdown,
    parse_iso,
    route_label,
)
from gateway.render import FAROL_WIDTH, render_farol

BRT = timezone(timedelta(hours=-3))
NOW = datetime(2026, 12, 16, 11, 0, tzinfo=BRT)


def _load(
    travel_id: str,
    *,
    transit: float = 19.0,
    eta: str = "2026-12-16T13:00:00-03:00",
    drivers: list[str] | None = None,
    recommended: int = 2,
    vehicle: dict | None = None,
    route: tuple[str, list[str]] = ("BRSP17", ["SES2"]),
) -> dict:
    origin, dests = route
    return {
        "id": travel_id,
        "transit": transit,
        "etaCollection": eta,
        "drivers": drivers or [],
        "recommendedDrivers": recommended,
        "vehicle": vehicle,
        "origin": [origin, ""],
        "dests": [[code, ""] for code in dests],
    }


def _payload(loads: list[dict], start="2026-12-16", end="2026-12-27") -> dict:
    return {
        "startDate": start,
        "endDate": end,
        "loads": loads,
        "status": {
            "lastSuccessAt": "2026-12-16T13:55:00Z",
            "nextRunAt": "2026-12-16T14:10:00Z",
        },
    }


def test_parse_iso_accepts_z_and_offsets():
    assert parse_iso("2026-12-16T13:55:00Z") == datetime(2026, 12, 16, 13, 55, tzinfo=timezone.utc)
    assert parse_iso("2026-12-16T13:55:00-03:00") == datetime(2026, 12, 16, 13, 55, tzinfo=BRT)
    assert parse_iso("") is None
    assert parse_iso("ontem") is None


def test_format_countdown():
    assert format_countdown(datetime(2026, 12, 16, 13, 15, tzinfo=BRT), NOW) == (
        "em 2h15",
        False,
    )
    assert format_countdown(datetime(2026, 12, 16, 9, 0, tzinfo=BRT), NOW) == (
        "atrasada há 2h",
        True,
    )
    assert format_countdown(datetime(2026, 12, 16, 11, 0, 30, tzinfo=BRT), NOW) == (
        "agora",
        False,
    )
    assert format_countdown(datetime(2026, 12, 16, 10, 59, 30, tzinfo=BRT), NOW) == (
        "atrasada há 30s",
        True,
    )
    assert format_countdown(datetime(2026, 12, 18, 14, 0, tzinfo=BRT), NOW) == (
        "em 2d3h",
        False,
    )
    assert format_countdown(None, NOW) == ("sem ETA", False)


def test_route_label_dedupes_single_facility():
    assert route_label(_load("1")) == "BRSP17 → SES2"
    assert route_label(_load("2", route=("BRSP17", ["BRSP17"]))) == "BRSP17"
    assert route_label(_load("3", route=("", []))) == ""


def test_build_farol_filters_express_and_flags_pending():
    loads = [
        _load("normal", transit=4.5, recommended=1, drivers=["Ana"], vehicle={"plate": "ABC"}),
        _load(
            "p1",
            transit=19.0,
            eta="2026-12-16T13:15:00-03:00",
            drivers=["Ana"],
            vehicle={"plate": "ABC"},
        ),
        _load(
            "p2",
            transit=11.5,
            eta="2026-12-16T09:00:00-03:00",
            drivers=[],
            vehicle=None,
        ),
        _load("longa", transit=130.0, recommended=1, drivers=["Bia"], vehicle={"plate": "XYZ"}),
    ]

    farol = build_farol(_payload(loads), now=NOW)

    assert farol.total == 2
    assert farol.driver_pending == 2
    assert farol.vehicle_pending == 1
    assert farol.late == 1
    assert [row.travel_id for row in farol.rows] == ["p2", "p1"]
    assert farol.start_date == "2026-12-16"
    assert farol.end_date == "2026-12-27"

    late, warn = farol.rows
    assert late.countdown == "atrasada há 2h"
    assert late.late is True
    assert late.driver_label == "Sem motorista"
    assert late.driver_state == "bad"
    assert late.vehicle_label == "Sem veículo"
    assert late.vehicle_state == "bad"

    assert warn.countdown == "em 2h15"
    assert warn.driver_label == "Falta 1"
    assert warn.driver_state == "warn"
    assert warn.vehicle_label == "OK"
    assert warn.vehicle_state == "ok"


def test_build_farol_excludes_allocated_and_outside_window():
    # janela padrao: NOW (11:00) - 4h (07:00) ate NOW + 12h (23:00)
    loads = [
        _load("ok", eta="2026-12-16T13:00:00-03:00", drivers=["Ana", "Bia"],
              vehicle={"plate": "ABC"}),
        _load("cedo", eta="2026-12-16T06:59:00-03:00"),
        _load("inicio", eta="2026-12-16T07:00:00-03:00"),
        _load("fim", eta="2026-12-16T23:00:00-03:00"),
        _load("tarde", eta="2026-12-16T23:01:00-03:00"),
        _load("naoexpressa", transit=4.5, eta="2026-12-16T13:00:00-03:00", recommended=1),
    ]
    farol = build_farol(_payload(loads), now=NOW)
    assert [row.travel_id for row in farol.rows] == ["inicio", "fim"]
    assert farol.total == 2
    assert farol.window_start == datetime(2026, 12, 16, 7, 0, tzinfo=BRT)
    assert farol.window_end == datetime(2026, 12, 16, 23, 0, tzinfo=BRT)


def test_build_farol_marks_driver_ok_when_one_pending_side():
    farol = build_farol(
        _payload(
            [
                _load(
                    "ok1",
                    drivers=["Ana", "Bia"],
                    vehicle=None,
                )
            ]
        ),
        now=NOW,
    )
    row = farol.rows[0]
    assert row.driver_label == "2/2"
    assert row.driver_state == "ok"
    assert row.vehicle_label == "Sem veículo"
    assert row.vehicle_state == "bad"
    assert farol.driver_pending == 0
    assert farol.vehicle_pending == 1


def test_build_farol_limits_rows_and_counts_all():
    loads = [
        _load(
            f"t{i}",
            eta=f"2026-12-16T{13 + i:02d}:00:00-03:00",
            drivers=["Ana"],
            vehicle={"plate": "ABC"},
        )
        for i in range(3)
    ]
    farol = build_farol(_payload(loads), now=NOW, max_rows=2)
    assert farol.total == 3
    assert len(farol.rows) == 2
    assert farol.hidden == 1
    assert farol.driver_pending == 3
    assert farol.vehicle_pending == 0
    assert [row.travel_id for row in farol.rows] == ["t0", "t1"]

    unlimited = build_farol(_payload(loads), now=NOW, max_rows=0)
    assert len(unlimited.rows) == 3
    assert unlimited.hidden == 0


def test_build_farol_empty_period():
    farol = build_farol(_payload([]), now=NOW)
    assert farol.total == 0
    assert farol.rows == []
    assert farol.driver_pending == 0
    assert farol.vehicle_pending == 0
    assert farol.late == 0
    assert farol.last_success_at == datetime(2026, 12, 16, 13, 55, tzinfo=timezone.utc)


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def test_caption_and_filename():
    farol = build_farol(
        _payload(
            [
                _load("p1", eta="2026-12-16T09:00:00-03:00"),
                _load("p2", eta="2026-12-16T13:00:00-03:00"),
            ]
        ),
        now=NOW,
    )
    assert caption(farol) == (
        "Farol de Alocações — 16/12 11:00\n2 cargas expressas com pendência"
    )
    assert filename(farol) == "farol-alocacoes-20261216-1100.png"

    single = build_farol(_payload([_load("p1")]), now=NOW)
    assert caption(single).endswith("1 carga expressa com pendência")

    empty = build_farol(_payload([]), now=NOW)
    assert "Nenhuma carga expressa com pendência" in caption(empty)


def test_render_farol_png_and_dynamic_height():
    one = build_farol(
        _payload([_load("p1")]),
        now=NOW,
    )
    three = build_farol(
        _payload(
            [
                _load("a", drivers=["Ana"], vehicle=None),
                _load("b", eta="2026-12-16T09:00:00-03:00"),
                _load("c", route=("BRSP17", ["BRSP10", "SES2", "SPR8", "SSP50"]),
                      drivers=["Ana"], vehicle={"plate": "ABC"}),
            ]
        ),
        now=NOW,
    )
    png_one = render_farol(one)
    png_three = render_farol(three)
    width_one, height_one = _png_size(png_one)
    width_three, height_three = _png_size(png_three)
    assert width_one == width_three == FAROL_WIDTH == 1080
    assert height_three > height_one


def test_render_farol_empty_state():
    png = render_farol(build_farol(_payload([]), now=NOW))
    assert _png_size(png)[0] == FAROL_WIDTH
