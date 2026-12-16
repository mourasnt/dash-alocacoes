"""Acesso ao Postgres (snapshots de alocacao e execucoes de coleta)."""
from __future__ import annotations

import base64
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema.sql"

SNAPSHOT_COLUMNS = (
    "poll_id",
    "polled_at",
    "service_date",
    "service_id",
    "travel_id",
    "service_name",
    "carrier_name",
    "facility",
    "vehicle_type",
    "driver_allocated",
    "vehicle_allocated",
    "drivers",
    "vehicles",
    "status",
    "travel_status",
    "locked",
    "locked_driver",
    "locked_driver_reason",
    "locked_vehicle",
    "locked_vehicle_reason",
    "raw",
)


def _iso(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def encode_page_token(offset: int) -> str:
    if offset <= 0:
        return ""
    return base64.urlsafe_b64encode(str(offset).encode()).decode()


def decode_page_token(token: str) -> int:
    if not token:
        return 0
    try:
        offset = int(base64.urlsafe_b64decode(token.encode()).decode())
    except Exception as exc:
        raise ValueError("page_token invalido") from exc
    if offset < 0:
        raise ValueError("page_token invalido")
    return offset


class Repository:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.pool: AsyncConnectionPool | None = None

    async def open(self) -> None:
        self.pool = AsyncConnectionPool(
            conninfo=self.dsn,
            min_size=1,
            max_size=5,
            open=False,
            kwargs={"row_factory": dict_row},
        )
        await self.pool.open(wait=True)
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        async with self.pool.connection() as conn:
            await conn.execute(schema)

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()
            self.pool = None

    def _pool(self) -> AsyncConnectionPool:
        if self.pool is None:
            raise RuntimeError("Repository nao aberto")
        return self.pool

    # ---- escrita --------------------------------------------------------
    async def create_run(self, started_at: datetime) -> int:
        async with self._pool().connection() as conn:
            cur = await conn.execute(
                "INSERT INTO poll_runs (started_at, status) VALUES (%s, 'running') RETURNING id",
                (started_at,),
            )
            row = await cur.fetchone()
            return int(row["id"])

    async def finish_run(
        self,
        run_id: int,
        status: str,
        weeks: list[dict[str, Any]],
        services_count: int,
        error: str | None,
        finished_at: datetime | None = None,
    ) -> None:
        async with self._pool().connection() as conn:
            await conn.execute(
                """
                UPDATE poll_runs
                   SET finished_at = %s, status = %s, weeks = %s::jsonb,
                       services_count = %s, error = %s
                 WHERE id = %s
                """,
                (
                    finished_at or datetime.now(timezone.utc),
                    status,
                    json.dumps(weeks, ensure_ascii=False),
                    services_count,
                    error,
                    run_id,
                ),
            )

    async def insert_snapshots(
        self, run_id: int, polled_at: datetime, records: list[dict[str, Any]]
    ) -> None:
        if not records:
            return
        rows = []
        for rec in records:
            rows.append(
                (
                    run_id,
                    polled_at,
                    rec["service_date"],
                    rec.get("service_id"),
                    str(rec["travel_id"]),
                    rec.get("service_name", ""),
                    rec.get("carrier_name", ""),
                    rec.get("facility", ""),
                    rec.get("vehicle_type", ""),
                    bool(rec.get("driver_allocated")),
                    bool(rec.get("vehicle_allocated")),
                    json.dumps(rec.get("drivers") or [], ensure_ascii=False),
                    json.dumps(rec.get("vehicles") or [], ensure_ascii=False),
                    rec.get("status", ""),
                    rec.get("travel_status", ""),
                    bool(rec.get("locked")),
                    bool(rec.get("locked_driver")),
                    rec.get("locked_driver_reason", ""),
                    bool(rec.get("locked_vehicle")),
                    rec.get("locked_vehicle_reason", ""),
                    json.dumps(rec.get("raw"), ensure_ascii=False),
                )
            )
        placeholders = ", ".join(["%s"] * len(SNAPSHOT_COLUMNS))
        columns = ", ".join(SNAPSHOT_COLUMNS)
        async with self._pool().connection() as conn:
            async with conn.cursor() as cur:
                await cur.executemany(
                    f"INSERT INTO service_snapshots ({columns}) VALUES ({placeholders})", rows
                )

    async def apply_retention(self, cutoff: datetime) -> int:
        """Remove execucoes (e snapshots em cascata) anteriores ao corte."""
        async with self._pool().connection() as conn:
            cur = await conn.execute("DELETE FROM poll_runs WHERE started_at < %s", (cutoff,))
            return cur.rowcount or 0

    # ---- leitura --------------------------------------------------------
    async def _run_row(self, where: str = "", params: tuple = ()) -> dict[str, Any] | None:
        query = f"SELECT * FROM poll_runs {where} ORDER BY started_at DESC, id DESC LIMIT 1"
        async with self._pool().connection() as conn:
            cur = await conn.execute(query, params)
            row = await cur.fetchone()
            return _format_run(row) if row else None

    async def get_status(self) -> dict[str, Any]:
        last_run = await self._run_row()
        last_success = await self._run_row("WHERE status = 'success'")
        async with self._pool().connection() as conn:
            cur = await conn.execute("SELECT COUNT(*)::bigint AS n FROM service_snapshots")
            snapshot_count = int((await cur.fetchone())["n"])
            weeks: list[dict[str, Any]] = []
            source_weeks = (last_success or {}).get("weeks") or []
            for week in source_weeks:
                cur = await conn.execute(
                    """
                    SELECT COUNT(DISTINCT service_date)::int AS day_count,
                           MAX(polled_at) AS last_polled_at
                      FROM service_snapshots
                     WHERE service_date BETWEEN %s AND %s
                    """,
                    (week.get("start_date"), week.get("end_date")),
                )
                agg = await cur.fetchone()
                weeks.append(
                    {
                        "start_date": week.get("start_date", ""),
                        "end_date": week.get("end_date", ""),
                        "day_count": int(agg["day_count"] or 0),
                        "last_polled_at": _iso(agg["last_polled_at"]),
                    }
                )
        return {
            "last_run": last_run,
            "last_success": last_success,
            "snapshot_count": snapshot_count,
            "weeks": weeks,
        }

    async def list_days(self, start: date | None, end: date | None) -> list[dict[str, Any]]:
        query = """
        WITH latest AS (
          SELECT DISTINCT ON (service_date, travel_id) *
            FROM service_snapshots
           WHERE (%s::date IS NULL OR service_date >= %s::date)
             AND (%s::date IS NULL OR service_date <= %s::date)
           ORDER BY service_date, travel_id, polled_at DESC, id DESC
        )
        SELECT service_date AS date,
               COUNT(*)::int AS services,
               COUNT(*) FILTER (WHERE driver_allocated AND vehicle_allocated)::int AS both_allocated,
               COUNT(*) FILTER (WHERE driver_allocated AND NOT vehicle_allocated)::int AS driver_only,
               COUNT(*) FILTER (WHERE vehicle_allocated AND NOT driver_allocated)::int AS vehicle_only,
               COUNT(*) FILTER (WHERE NOT driver_allocated AND NOT vehicle_allocated)::int AS none_allocated,
               COUNT(*) FILTER (WHERE locked_driver)::int AS locked_drivers,
               COUNT(*) FILTER (WHERE locked_vehicle)::int AS locked_vehicles,
               MAX(polled_at) AS last_polled_at
          FROM latest
         GROUP BY service_date
         ORDER BY service_date
        """
        async with self._pool().connection() as conn:
            cur = await conn.execute(query, (start, start, end, end))
            rows = await cur.fetchall()
        for row in rows:
            row["date"] = _iso(row["date"])
            row["last_polled_at"] = _iso(row["last_polled_at"])
        return rows

    @staticmethod
    def _latest_cte(start: date | None, end: date | None) -> tuple[str, list[Any]]:
        cte = """
        WITH latest AS (
          SELECT DISTINCT ON (service_date, travel_id) *
            FROM service_snapshots
           WHERE (%s::date IS NULL OR service_date >= %s::date)
             AND (%s::date IS NULL OR service_date <= %s::date)
           ORDER BY service_date, travel_id, polled_at DESC, id DESC
        )
        """
        return cte, [start, start, end, end]

    async def list_services(
        self,
        *,
        start: date | None,
        end: date | None,
        carrier: str = "",
        facility: str = "",
        driver_allocated: bool | None = None,
        vehicle_allocated: bool | None = None,
        locked: bool | None = None,
        page_size: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        cte, params = self._latest_cte(start, end)
        where = []
        if carrier:
            where.append("carrier_name ILIKE %s")
            params.append(f"%{carrier}%")
        if facility:
            where.append("facility ILIKE %s")
            params.append(f"%{facility}%")
        if driver_allocated is not None:
            where.append("driver_allocated = %s")
            params.append(driver_allocated)
        if vehicle_allocated is not None:
            where.append("vehicle_allocated = %s")
            params.append(vehicle_allocated)
        if locked is not None:
            where.append("(locked_driver OR locked_vehicle) = %s")
            params.append(locked)
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""
        async with self._pool().connection() as conn:
            cur = await conn.execute(
                cte + f" SELECT COUNT(*)::int AS n FROM latest{where_sql}", params
            )
            total = int((await cur.fetchone())["n"])
            cur = await conn.execute(
                cte
                + f" SELECT * FROM latest{where_sql}"
                + " ORDER BY service_date, service_name, travel_id LIMIT %s OFFSET %s",
                params + [page_size, offset],
            )
            rows = await cur.fetchall()
        return self._format_services(rows), total

    async def get_history(
        self,
        *,
        travel_id: str = "",
        service_id: int = 0,
        start: date | None = None,
        end: date | None = None,
        page_size: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        if not travel_id and not service_id:
            raise ValueError("informe travel_id ou service_id")
        where = []
        params: list[Any] = []
        if travel_id:
            where.append("travel_id = %s")
            params.append(travel_id)
        if service_id:
            where.append("service_id = %s")
            params.append(service_id)
        if start is not None:
            where.append("service_date >= %s")
            params.append(start)
        if end is not None:
            where.append("service_date <= %s")
            params.append(end)
        where_sql = " WHERE " + " AND ".join(where)
        async with self._pool().connection() as conn:
            cur = await conn.execute(
                f"SELECT COUNT(*)::int AS n FROM service_snapshots{where_sql}", params
            )
            total = int((await cur.fetchone())["n"])
            cur = await conn.execute(
                f"SELECT * FROM service_snapshots{where_sql}"
                " ORDER BY polled_at DESC, id DESC LIMIT %s OFFSET %s",
                params + [page_size, offset],
            )
            rows = await cur.fetchall()
        return self._format_services(rows), total

    @staticmethod
    def _format_services(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for row in rows:
            row["service_date"] = _iso(row["service_date"])
            row["polled_at"] = _iso(row["polled_at"])
        return rows


def _format_run(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "started_at": _iso(row["started_at"]),
        "finished_at": _iso(row["finished_at"]),
        "status": row["status"],
        "services_count": int(row["services_count"] or 0),
        "error": row["error"] or "",
        "weeks": row["weeks"] or [],
    }
