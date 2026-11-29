"""Desktop shell, private host and in-memory credential probes."""

from __future__ import annotations

from pathlib import Path

import pytest

from magitech_ui.auth import COOKIE_NAME, SECRET_RE, DesktopAuth, make_secret
from magitech_ui.contract import HostContract, HostError, Principal
from magitech_ui.desktop import (
    DEFAULT_KEYBINDINGS,
    DesktopApplication,
    UpdateSchedule,
)
from magitech_ui.host import DesktopHost
from magitech_ui.marketplace import InMemoryMarketplace
from magitech_ui.startup import parse_desktop_args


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


async def test_desktop_host() -> None:
    secret = make_secret()
    auth = DesktopAuth(lambda: secret)
    transport = _Transport()
    host = DesktopHost(HostContract(transport), auth)
    assert host.is_running is False
    with pytest.raises(HostError, match="HOST_NOT_STARTED"):
        await host.submit(secret, Principal("owner"), "session.list")
    await host.stop()

    await host.start()
    await host.start()  # idempotent
    assert host.is_running is True
    cookie = f"{COOKIE_NAME}={secret}"
    with pytest.raises(HostError, match="UNAUTHORIZED"):
        await host.submit(cookie, Principal("guest"), "session.list")
    with pytest.raises(HostError, match="UNAUTHORIZED"):
        await host.submit("bad", Principal("owner"), "session.list")
    assert await host.submit(cookie, Principal("owner"), "session.list") == {
        "ok": "session_list"
    }
    assert transport.calls[-1][0] == "session_list"
    await host.stop()
    assert host.settled == 1
    assert host.is_running is False

    failing = DesktopHost(HostContract(_Transport(fail=True)), auth)
    await failing.start()
    with pytest.raises(RuntimeError, match="controller failed"):
        await failing.submit(cookie, Principal("owner"), "job.list")
    await failing.stop()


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
    assert app.keybindings == DEFAULT_KEYBINDINGS
    assert app.updates.due(None) is True
    assert app.updates.due(100, now=100) is False
    assert app.updates.due(100, now=100 + 86400) is True
    with pytest.raises(ValueError, match="positive"):
        UpdateSchedule(0)
    directory = app.owned_directory(tmp_path)
    assert directory.is_dir()
    assert app.background_notice("indexing") == {
        "channel": "log",
        "text": "indexing\n",
    }
    assert app.auth.authenticate(f"{COOKIE_NAME}={app._secret}") is True
