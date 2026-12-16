"""Helper para a instancia WhatsApp da Evolution API usada pelo farol.

Exemplos (rodando no host, com a porta 8081 publicada pelo stack ../evolution):

    python scripts/evolution_instance.py create
    python scripts/evolution_instance.py qr --show
    python scripts/evolution_instance.py status

Usa apenas a biblioteca padrao. Le EVOLUTION_API_KEY / EVOLUTION_INSTANCE do
ambiente ou do arquivo .env (nao versionado).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_file = ROOT / ".env"
    if not env_file.is_file():
        return
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _request(base_url: str, api_key: str, method: str, path: str, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["apikey"] = api_key
    req = urllib.request.Request(
        base_url.rstrip("/") + path, data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        raise SystemExit(f"HTTP {exc.code}: {raw[:500]}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"Evolution API inacessivel em {base_url}: {exc.reason}") from exc
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {"raw": raw}


def _save_qr(data: dict, out: Path, show: bool = False) -> None:
    qr = data.get("qrcode") if isinstance(data, dict) else None
    if not isinstance(qr, dict):
        qr = data if isinstance(data, dict) and ("base64" in data or "code" in data) else None
    if not isinstance(qr, dict):
        print("Resposta sem qrcode:", json.dumps(data, ensure_ascii=False)[:800])
        return
    base64_data = qr.get("base64") or ""
    if base64_data:
        if "," in base64_data:
            base64_data = base64_data.split(",", 1)[1]
        out.write_bytes(base64.b64decode(base64_data))
        print(f"QR salvo em {out}")
        if show:
            _open_file(out)
    pairing = qr.get("pairingCode")
    if pairing:
        print(f"Codigo de pareamento: {pairing}")


def _open_file(path: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            os.system(f'open "{path}"')
        else:
            os.system(f'xdg-open "{path}" >/dev/null 2>&1 &')
    except OSError:
        pass


def main() -> int:
    _load_dotenv()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--base-url", default=argparse.SUPPRESS)
    common.add_argument("--api-key", default=argparse.SUPPRESS)
    common.add_argument("--instance", default=argparse.SUPPRESS)
    common.add_argument("--qr-out", default=argparse.SUPPRESS)
    common.add_argument("--show", action="store_true", default=argparse.SUPPRESS)

    parser = argparse.ArgumentParser(
        description="Instancia WhatsApp da Evolution API", parents=[common]
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create", help="cria a instancia (se ainda nao existir)", parents=[common])
    sub.add_parser("qr", help="gera/atualiza o QR code de conexao", parents=[common])
    sub.add_parser("status", help="mostra o estado da conexao", parents=[common])
    args = parser.parse_args()

    args.base_url = getattr(
        args, "base_url", os.environ.get("EVOLUTION_HOST_URL", "http://localhost:8081")
    )
    args.api_key = getattr(args, "api_key", os.environ.get("EVOLUTION_API_KEY", ""))
    args.instance = getattr(
        args, "instance", os.environ.get("EVOLUTION_INSTANCE", "farol")
    )
    args.qr_out = getattr(args, "qr_out", str(ROOT / "farol-qrcode.png"))
    args.show = getattr(args, "show", False)

    if not args.api_key:
        print("EVOLUTION_API_KEY nao configurada (use --api-key ou .env)", file=sys.stderr)
        return 2

    base = args.base_url.rstrip("/")
    instance = args.instance
    out = Path(args.qr_out)

    if args.command == "create":
        data = _request(
            base,
            args.api_key,
            "POST",
            "/instance/create",
            {
                "instanceName": instance,
                "qrcode": True,
                "integration": "WHATSAPP-BAILEYS",
            },
        )
        print("Instancia:", instance)
        _save_qr(data, out, args.show)
        return 0

    if args.command == "qr":
        data = _request(base, args.api_key, "GET", f"/instance/connect/{instance}")
        _save_qr(data, out, args.show)
        return 0

    if args.command == "status":
        state = _request(
            base, args.api_key, "GET", f"/instance/connectionState/{instance}"
        )
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
