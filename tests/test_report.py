import json
from datetime import date, datetime

import pytest

from alocacao.envios_api import parse_week_labels
from alocacao.report import (
    flatten_all,
    format_summary,
    snapshot_records,
    summarize_by_day,
    write_outputs,
)


SAMPLE_SERVICES = [
    {
        "travelID": "1",
        "serviceID": 183795,
        "serviceName": "BRES01-SRJ4.SOW.VEN",
        "carrierName": "3ZX TRANSPORTES",
        "vehicleType": {"ID": 23, "name": "Truck", "capacity": 50},
        "facility": "BRES01",
        "startDate": "2026-12-07",
        "assignments": [
            {
                "ID": 119842876,
                "status": "done",
                "travelStatus": "finished",
                "drivers": [
                    {"ID": 1, "sequence": 1, "name": "Alan Moreira", "documentType": "CPF",
                     "documentValue": "50244324875", "status": "active"}
                ],
                "vehicles": [
                    {"ID": 2, "plate": "GCV3E06", "sequence": 1,
                     "type": {"ID": 23, "name": "Truck"}}
                ],
                "locked": True,
                "lockedDrivers": {"locked": True, "reason": "No permitido"},
                "lockedVehicles": {"locked": True, "reason": ""},
            }
        ],
    },
    {
        "travelID": "2",
        "serviceID": 183796,
        "serviceName": "BRES01-SRJ4.SOW.VEN",
        "carrierName": "3ZX TRANSPORTES",
        "vehicleType": {"ID": 23, "name": "Truck"},
        "facility": "BRES01",
        "startDate": "2026-12-08",
        "assignments": [
            {
                "ID": 119842877,
                "status": "draft",
                "travelStatus": "created",
                "drivers": [],
                "vehicles": [],
                "locked": False,
                "lockedDrivers": {"locked": False, "reason": ""},
                "lockedVehicles": {"locked": False, "reason": ""},
            }
        ],
    },
]


def test_flatten_service_one_row_per_service():
    rows = flatten_all(SAMPLE_SERVICES)
    assert len(rows) == 2
    first = rows[0]
    assert first["data"] == "2026-12-07"
    assert first["motorista_alocado"] is True
    assert first["veiculo_alocado"] is True
    assert first["motoristas"] == "Alan Moreira"
    assert first["veiculos"] == "GCV3E06"
    assert first["motorista_travado"] is True
    assert first["veiculo_travado"] is True
    assert first["motivo_trava_motorista"] == "No permitido"


def test_flatten_empty_assignments_is_not_allocated():
    svc = {**SAMPLE_SERVICES[1], "assignments": []}
    row = flatten_all([svc])[0]
    assert row["motorista_alocado"] is False
    assert row["veiculo_alocado"] is False
    assert row["qtd_assignments"] == 0


def test_summary_by_day_and_format():
    rows = flatten_all(SAMPLE_SERVICES)
    summary = summarize_by_day(rows)
    by_day = {s["data"]: s for s in summary}
    assert by_day["2026-12-07"]["motorista_veiculo"] == 1
    assert by_day["2026-12-08"]["sem_alocacao"] == 1
    text = format_summary(summary)
    assert "TOTAL" in text
    assert "2026-12-07" in text


def test_parse_week_labels_handles_year_rollover():
    html = (
        '<a href="?date=2026-12-15">x</a>'
        '<span>07/12 - 13/12</span><span>14/12 - 20/12</span>'
        '<span>21/12 - 27/12</span><span>28/12 - 03/01</span>'
    )
    weeks = parse_week_labels(html)
    assert weeks == [
        (date(2026, 12, 7), date(2026, 12, 13)),
        (date(2026, 12, 14), date(2026, 12, 20)),
        (date(2026, 12, 21), date(2026, 12, 27)),
        (date(2026, 12, 28), date(2027, 1, 3)),
    ]


def test_parse_week_labels_no_anchor_uses_anchor_fallback():
    html = "<span>28/12 - 03/01</span>"
    weeks = parse_week_labels(html, anchor=date(2026, 12, 15))
    assert weeks == [(date(2026, 12, 28), date(2027, 1, 3))]


def test_write_outputs_creates_json_and_csv(tmp_path):
    rows = flatten_all(SAMPLE_SERVICES)
    meta = {"gerado_em": datetime(2026, 12, 15, 7, 0).isoformat(), "semanas": []}
    json_path, csv_path = write_outputs(rows, tmp_path, "alocacao_x", meta)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(payload["servicos"]) == 2
    assert payload["resumo_por_dia"]
    csv_text = csv_path.read_text(encoding="utf-8-sig")
    lines = csv_text.strip().splitlines()
    assert len(lines) == 3
    assert "GCV3E06" in csv_text
