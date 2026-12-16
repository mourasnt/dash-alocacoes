"""Gera os stubs Python do proto em alocacao/v1/."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    proto_dir = ROOT / "proto"
    proto_file = proto_dir / "alocacao" / "v1" / "alocacao.proto"
    out_dir = ROOT
    cmd = [
        sys.executable,
        "-m",
        "grpc_tools.protoc",
        f"-I{proto_dir}",
        f"--python_out={out_dir}",
        f"--grpc_python_out={out_dir}",
        str(proto_file),
    ]
    subprocess.run(cmd, check=True)
    init = ROOT / "alocacao" / "v1" / "__init__.py"
    init.parent.mkdir(parents=True, exist_ok=True)
    init.touch(exist_ok=True)
    print("Stubs gerados em", init.parent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
