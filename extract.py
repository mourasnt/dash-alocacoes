"""Extracao diaria/semanal de alocacao (motorista/veiculo) dos servicos do envios.

Uso:
  python extract.py                 # todas as semanas exibidas na pagina semanal
  python extract.py --day 2026-12-21
  python extract.py --week 2026-12-21
  python extract.py --summary       # so imprime o resumo por dia (sem arquivos)
  python extract.py --out C:\\dados  --quiet
  python extract.py --setup         # grava credenciais no Windows Credential Manager
"""
from __future__ import annotations

import argparse
import os
import sys
import warnings
from datetime import date, datetime, timedelta
from pathlib import Path

warnings.filterwarnings("ignore", message=r".*80-bit OTP secret.*")

import credentials  # noqa: E402
from alocacao.envios_api import EnviosClient, LoginError, ApiError, parse_week_labels  # noqa: E402
from alocacao.report import (  # noqa: E402
    flatten_all,
    format_summary,
    summarize_by_day,
    write_outputs,
)


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Data invalida (use YYYY-MM-DD): {value}") from exc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Extrai alocacao de motorista/veiculo por servico do envios.")
    p.add_argument("--setup", action="store_true", help="Configura credenciais no Windows Credential Manager")
    p.add_argument("--day", type=_parse_date, help="Extrai apenas um dia (YYYY-MM-DD)")
    p.add_argument("--week", type=_parse_date, help="Extrai a semana (7 dias) comecando nessa data")
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "output",
                   help="Pasta de saida (padrao: ./output)")
    p.add_argument("--summary", action="store_true", help="Imprime apenas o resumo por dia, sem gravar arquivos")
    p.add_argument("--quiet", action="store_true", help="Nao imprime o resumo no terminal")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.setup:
        try:
            credentials.setup()
            return 0
        except credentials.CredentialsError as exc:
            print(f"Erro: {exc}", file=sys.stderr)
            return 2

    try:
        user, password, totp_secret = credentials.resolve()
    except credentials.CredentialsError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2

    if args.day and args.week:
        print("Erro: use --day ou --week, nao os dois.", file=sys.stderr)
        return 2

    client = EnviosClient(user, password, totp_secret)
    try:
        client.login()
        if args.day:
            weeks = [(args.day, args.day)]
        elif args.week:
            weeks = [(args.week, args.week + timedelta(days=6))]
        else:
            weeks = parse_week_labels(client.weekly_page())
            if not weeks:
                print("Erro: nenhuma semana encontrada na pagina semanal.", file=sys.stderr)
                return 1

        all_services: list[dict] = []
        for start, end in weeks:
            services = client.fetch_services(start, end)
            all_services.extend(services)
    except (LoginError, ApiError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    finally:
        client.close()

    rows = flatten_all(all_services)
    summary = summarize_by_day(rows)
    if not args.quiet:
        print(format_summary(summary))
    if args.summary:
        return 0

    now = datetime.now()
    stem = f"alocacao_{now.strftime('%Y%m%d_%H%M%S')}"
    meta = {
        "gerado_em": now.isoformat(timespec="seconds"),
        "semanas": [{"inicio": s.isoformat(), "fim": e.isoformat()} for s, e in weeks],
    }
    json_path, csv_path = write_outputs(rows, args.out, stem, meta)
    if not args.quiet:
        print(f"\nJSON: {json_path}")
        print(f"CSV:  {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
