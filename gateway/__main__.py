"""Entrypoint do gateway: python -m gateway."""
from __future__ import annotations

import logging
import os
import signal
import sys

from .client import GrpcAlocacaoClient
from .server import create_server


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8080"))
    target = os.environ.get("GRPC_TARGET", "localhost:50051")
    api_key = os.environ.get("GRPC_API_KEY", "")
    timeout = float(os.environ.get("GRPC_TIMEOUT_SECONDS", "15"))

    client = GrpcAlocacaoClient(target, api_key=api_key, timeout=timeout)
    server = create_server(host, port, client)
    logging.getLogger("dashboard.gateway").info(
        "HTTP em http://%s:%s -> gRPC %s", host, port, target
    )

    def _stop(*_args):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
