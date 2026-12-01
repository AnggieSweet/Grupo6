"""Launcher script starting both Specialist A2A Server and Principal Orchestrator API."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import httpx


def main() -> int:
    api_port = os.getenv("PORT", os.getenv("API_PORT", "8000"))
    spec_host = os.getenv("SPECIALIST_HOST", "127.0.0.1")
    spec_port = os.getenv("SPECIALIST_PORT", "8001")
    os.environ.setdefault("SPECIALIST_A2A_URL", f"http://{spec_host}:{spec_port}")

    spec_proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.agents.specialist_a2a:specialist_app",
            "--host",
            spec_host,
            "--port",
            str(spec_port),
            "--log-level",
            "warning",
        ]
    )

    # Wait until A2A specialist agent is healthy
    for _ in range(30):
        try:
            r = httpx.get(f"http://{spec_host}:{spec_port}/health", timeout=1.0)
            if r.status_code == 200:
                break
        except Exception:
            time.sleep(0.25)

    api_proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            str(api_port),
        ]
    )

    def _shutdown(*_args: object) -> None:
        for p in (api_proc, spec_proc):
            if p.poll() is None:
                p.terminate()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    try:
        return api_proc.wait()
    finally:
        _shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
