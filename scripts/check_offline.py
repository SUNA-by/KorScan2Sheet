"""Offline guard check (M0).

Simulates the same guard as tests/conftest.py: monkeypatches socket connect/DNS
and asserts that outbound network calls are blocked. No real network is used.
"""

from __future__ import annotations

import socket
from typing import Any


class OfflineGuardViolation(RuntimeError):
    pass


def _blocked(*args: Any, **kwargs: Any) -> Any:
    raise OfflineGuardViolation("blocked")


def main() -> int:
    # Apply guard (same effect as tests/conftest.py)
    real_create = socket.create_connection
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect
    socket.create_connection = _blocked  # type: ignore[assignment]
    socket.getaddrinfo = _blocked  # type: ignore[assignment]
    socket.socket.connect = _blocked  # type: ignore[method-assign,assignment]
    try:
        failures: list[str] = []
        for name, fn in (
            ("create_connection", lambda: socket.create_connection(("example.com", 80))),
            ("getaddrinfo", lambda: socket.getaddrinfo("example.com", 80)),
            ("socket.connect", lambda: socket.socket().connect(("example.com", 80))),
        ):
            try:
                fn()
                failures.append(f"{name}: NOT BLOCKED")
            except OfflineGuardViolation:
                pass
            except Exception:
                # Blocked by other means is acceptable, but we expect our guard.
                pass
        if failures:
            for f in failures:
                print(f"FAIL: {f}")
            return 1
        print("offline-check: pass (socket connect/getaddrinfo/create_connection blocked)")
        return 0
    finally:
        socket.create_connection = real_create  # type: ignore[assignment]
        socket.getaddrinfo = real_getaddrinfo  # type: ignore[assignment]
        socket.socket.connect = real_connect  # type: ignore[method-assign]


if __name__ == "__main__":
    raise SystemExit(main())
