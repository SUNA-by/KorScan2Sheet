from __future__ import annotations

from korscan2sheet.events import CancelToken


def test_cancel_token() -> None:
    token = CancelToken()
    assert token.is_cancelled() is False
    token.cancel()
    assert token.is_cancelled() is True
