"""Transformacao dos servicos da API em linhas de relatorio, CSV, JSON e resumo."""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

CSV_COLUMNS = [
    "data",
    "servico",
    "servico_id",
    "travel_id",
    "transportadora",
    "tipo_veiculo",
    "facility",
    "motorista_alocado",
    "veiculo_alocado",
    "motoristas",
    "documentos_motorista",
    "veiculos",
    "status",
    "travel_status",
    "travado",
    "motorista_travado",
    "motivo_trava_motorista",
    "veiculo_travado",
    "motivo_trava_veiculo",
    "qtd_assignments",
]


def _lock(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def flatten_service(service: dict[str, Any]) -> dict[str, Any]:
    """Uma linha por servico; junta os assignments (quando ha mais de um)."""
    assignments = [a for a in (service.get("assignments") or []) if isinstance(a, dict)]
    drivers = [d for a in assignments for d in (a.get("drivers") or []) if isinstance(d, dict)]
    vehicles = [v for a in assignments for v in (a.get("vehicles") or []) if isinstance(v, dict)]

    driver_names = [str(d.get("name") or "").strip() for d in drivers if d.get("name")]
    driver_docs = [
        f"{d.get('documentType', '')} {d.get('documentValue', '')}".strip()
        for d in drivers
        if d.get("documentValue")
    ]
    plates = [str(v.get("plate") or "").strip() for v in vehicles if v.get("plate")]

    statuses = []
    travel_statuses = []
    locked_any = False
    locked_drivers = False
    locked_vehicles = False
    reason_driver = ""
    reason_vehicle = ""
    for a in assignments:
        st = a.get("status")
        if st and st not in statuses:
            statuses.append(str(st))
        ts = a.get("travelStatus")
        if ts and ts not in travel_statuses:
            travel_statuses.append(str(ts))
        if a.get("locked"):
            locked_any = True
        ld = _lock(a.get("lockedDrivers"))
        lv = _lock(a.get("lockedVehicles"))
        if ld.get("locked"):
            locked_drivers = True
            if ld.get("reason") and not reason_driver:
                reason_driver = str(ld["reason"])
        if lv.get("locked"):
            locked_vehicles = True
            if lv.get("reason") and not reason_vehicle:
                reason_vehicle = str(lv["reason"])

    vtype = service.get("vehicleType") or {}
    return {
        "data": str(service.get("startDate") or "")[:10],
        "servico": str(service.get("serviceName") or ""),
        "servico_id": service.get("serviceID"),
        "travel_id": service.get("travelID"),
        "transportadora": str(service.get("carrierName") or ""),
        "tipo_veiculo": str(vtype.get("name") or "") if isinstance(vtype, dict) else "",
        "facility": str(service.get("facility") or ""),
        "motorista_alocado": bool(drivers),
        "veiculo_alocado": bool(vehicles),
        "motoristas": "; ".join(dict.fromkeys(driver_names)),
        "documentos_motorista": "; ".join(dict.fromkeys(driver_docs)),
        "veiculos": "; ".join(dict.fromkeys(plates)),
        "status": "; ".join(statuses),
        "travel_status": "; ".join(travel_statuses),
        "travado": locked_any,
        "motorista_travado": locked_drivers,
        "motivo_trava_motorista": reason_driver,
        "veiculo_travado": locked_vehicles,
        "motivo_trava_veiculo": reason_vehicle,
        "qtd_assignments": len(assignments),
    }


def flatten_all(services: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [flatten_service(s) for s in services if isinstance(s, dict)]
    rows.sort(key=lambda r: (r["data"], r["servico"], str(r["servico_id"] or "")))
    return rows


def summarize_by_day(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    days: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        days[row["data"]].append(row)
    summary = []
    for day in sorted(days):
        items = days[day]
        both = sum(1 for r in items if r["motorista_alocado"] and r["veiculo_alocado"])
        drv_only = sum(1 for r in items if r["motorista_alocado"] and not r["veiculo_alocado"])
        veh_only = sum(1 for r in items if r["veiculo_alocado"] and not r["motorista_alocado"])
        none = sum(1 for r in items if not r["motorista_alocado"] and not r["veiculo_alocado"])
        summary.append(
            {
                "data": day,
                "servicos": len(items),
                "motorista_veiculo": both,
                "so_motorista": drv_only,
                "so_veiculo": veh_only,
                "sem_alocacao": none,
                "motoristas_travados": sum(1 for r in items if r["motorista_travado"]),
                "veiculos_travados": sum(1 for r in items if r["veiculo_travado"]),
            }
        )
    return summary


def format_summary(summary: list[dict[str, Any]]) -> str:
    if not summary:
        return "Nenhum servico retornado."
    header = f"{'data':<10} {'serv':>5} {'ambos':>6} {'so_mot':>6} {'so_vei':>6} {'nenhum':>6} {'trv_m':>5} {'trv_v':>5}"
    lines = [header, "-" * len(header)]
    totals = defaultdict(int)
    for s in summary:
        lines.append(
            f"{s['data']:<10} {s['servicos']:>5} {s['motorista_veiculo']:>6} "
            f"{s['so_motorista']:>6} {s['so_veiculo']:>6} {s['sem_alocacao']:>6} "
            f"{s['motoristas_travados']:>5} {s['veiculos_travados']:>5}"
        )
        for k in ("servicos", "motorista_veiculo", "so_motorista", "so_veiculo", "sem_alocacao",
                  "motoristas_travados", "veiculos_travados"):
            totals[k] += s[k]
    lines.append("-" * len(header))
    lines.append(
        f"{'TOTAL':<10} {totals['servicos']:>5} {totals['motorista_veiculo']:>6} "
        f"{totals['so_motorista']:>6} {totals['so_veiculo']:>6} {totals['sem_alocacao']:>6} "
        f"{totals['motoristas_travados']:>5} {totals['veiculos_travados']:>5}"
    )
    return "\n".join(lines)


def write_outputs(
    rows: list[dict[str, Any]],
    out_dir: Path,
    stem: str,
    meta: dict[str, Any] | None = None,
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{stem}.json"
    csv_path = out_dir / f"{stem}.csv"
    payload = {
        "gerado_em": meta.get("gerado_em") if meta else None,
        "semanas": meta.get("semanas") if meta else None,
        "resumo_por_dia": summarize_by_day(rows),
        "servicos": rows,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return json_path, csv_path

def snapshot_records(services: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Converte servicos da API em registros prontos para service_snapshots."""
    records: list[dict[str, Any]] = []
    for svc in services:
        if not isinstance(svc, dict):
            continue
        row = flatten_service(svc)
        raw_date = row["data"]
        try:
            service_date = date.fromisoformat(raw_date)
        except ValueError:
            continue
        travel_id = row.get("travel_id")
        if not travel_id:
            continue
        assignments = [a for a in (svc.get("assignments") or []) if isinstance(a, dict)]
        drivers = [
            d for a in assignments for d in (a.get("drivers") or []) if isinstance(d, dict)
        ]
        vehicles = [
            v for a in assignments for v in (a.get("vehicles") or []) if isinstance(v, dict)
        ]
        records.append(
            {
                "service_date": service_date,
                "service_id": row.get("servico_id"),
                "travel_id": str(travel_id),
                "service_name": row["servico"],
                "carrier_name": row["transportadora"],
                "facility": row["facility"],
                "vehicle_type": row["tipo_veiculo"],
                "driver_allocated": row["motorista_alocado"],
                "vehicle_allocated": row["veiculo_alocado"],
                "drivers": drivers,
                "vehicles": vehicles,
                "status": row["status"],
                "travel_status": row["travel_status"],
                "locked": row["travado"],
                "locked_driver": row["motorista_travado"],
                "locked_driver_reason": row["motivo_trava_motorista"],
                "locked_vehicle": row["veiculo_travado"],
                "locked_vehicle_reason": row["motivo_trava_veiculo"],
                "raw": svc,
            }
        )
    return records
