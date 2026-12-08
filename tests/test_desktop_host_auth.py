"""Desktop shell, private host and in-memory credential probes."""

from __future__ import annotations

from pathlib import Path

import pytest

from magiplace.auth import COOKIE_NAME, SECRET_RE, DesktopAuth, make_secret
from magiplace.contract import HostContract, Principal
from magiplace.desktop import DesktopApplication, UpdateSchedule
from magiplace.startup import parse_desktop_args
from tests.fakes import InMemoryMarketplace


class _Transport:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, object]] = []

    async def call(self, method: str, params: object) -> object:
        self.calls.append((method, params))
        if self.fail:
            raise RuntimeError("controller failed")
        return {"ok": method}


def test_auth() -> None:
    secret = make_secret()
    assert len(secret) == 43
    assert SECRET_RE.fullmatch(secret)
    auth = DesktopAuth(lambda: secret)
    cookie = f"{COOKIE_NAME}={secret}; other=x"
    assert auth.authenticate(cookie) is True
    assert auth.authenticate(None) is False
    assert auth.authenticate(123) is False  # type: ignore[arg-type]
    assert auth.authenticate(f"other={secret}") is False
    assert auth.authenticate(f"{COOKIE_NAME}={secret}; {COOKIE_NAME}={secret}") is False
    assert auth.authenticate(f"{COOKIE_NAME}=short") is False
    assert auth.authenticate(f"{COOKIE_NAME}={'A' * 43}") is False
    view = auth.public_view()
    assert secret not in view.values()
    assert view["credential"] == "<redacted>"


def test_desktop_application(tmp_path: Path) -> None:
    startup = parse_desktop_args(["--window-size", "900x600"])
    app = DesktopApplication(
        startup,
        HostContract(_Transport()),
        Principal("owner", "desktop"),
        InMemoryMarketplace(),
    )
    window = app.window
    assert (window.width, window.height, window.frameless) == (900, 600, True)
    assert app.updates.due(None) is True
    assert app.updates.due(100, now=100) is False
    assert app.updates.due(100, now=100 + 86400) is True
    with pytest.raises(ValueError, match="positive"):
        UpdateSchedule(0)
    assert app.auth.authenticate(f"{COOKIE_NAME}={app._secret}") is True
