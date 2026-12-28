from __future__ import annotations

import socket
from typing import Any

import pytest


class _OfflineGuardViolation(RuntimeError):
    pass


def _blocked(*args: Any, **kwargs: Any) -> Any:
    raise _OfflineGuardViolation(
        "Network access is blocked during tests. "
        "M0/M1 baseline tests must run offline; use explicit mocks."
    )


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Block outbound network access for the default test suite.

    This enforces PRD NFR: convert/batch/inspect/bench and default pytest runs
    must not make HTTP/socket requests.
    """

    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(socket, "getaddrinfo", _blocked)

    real_connect = socket.socket.connect

    def _guard_connect(self: socket.socket, address: Any) -> Any:
        # Block all connect attempts. Tests that need sockets must opt into an
        # explicit marker/fixture in the future.
        raise _OfflineGuardViolation(
            f"Network connect blocked during tests (attempted: {address!r})"
        )

    monkeypatch.setattr(socket.socket, "connect", _guard_connect)
    # Keep reference to avoid lint complaints about unused variable in some tools.
    _ = real_connect
