"""Explicit Windows desktop service entry point. Never start a server on import."""

import os
import sys
from pathlib import Path

from .protocol import validate_host


def main():
    if sys.platform != "win32":
        raise SystemExit(
            "The native execution service requires an authorized Windows SOLIDWORKS desktop"
        )
    import uvicorn
    from filelock import FileLock

    from .service import Bridge

    host = os.getenv("OPENCAD_BRIDGE_HOST", "127.0.0.1")
    cert = os.getenv("OPENCAD_BRIDGE_CERT")
    key = os.getenv("OPENCAD_BRIDGE_KEY")
    if bool(cert) != bool(key):
        raise SystemExit("Both TLS certificate and private key are required")
    validate_host(host, bool(cert and key))
    if not os.getenv("OPENCAD_PART_TEMPLATE"):
        raise SystemExit("Set OPENCAD_PART_TEMPLATE to a trusted, blank local .prtdot")
    root = Path(os.environ["LOCALAPPDATA"]) / "OpenCAD-MCP" / "bridge"
    bridge = Bridge(root)
    with FileLock(str(root / "desktop.lock"), timeout=0):
        uvicorn.run(
            bridge.app(),
            host=host,
            port=int(os.getenv("OPENCAD_BRIDGE_PORT", "8765")),
            ssl_certfile=cert,
            ssl_keyfile=key,
            access_log=False,
            proxy_headers=False,
            limit_concurrency=32,
        )


if __name__ == "__main__":
    main()
