"""`mth-web` and `mth-desktop` entry-point probes."""

from __future__ import annotations

import io
from typing import Any

import pytest

from magitech_ui import cli
from magitech_ui.contract import HostContract, Principal
from magitech_ui.marketplace import InMemoryMarketplace


class _Transport:
    async def call(self, method: str, params: object) -> object:
        return None


def test_default_contract() -> None:
    contract = cli.default_contract()
    assert isinstance(contract, HostContract)
    assert "session.list" in contract.methods


def test_serve_web(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: dict[str, Any] = {}

    def _run(**kwargs: Any) -> None:
        seen.update(kwargs)

    stream = io.StringIO()
    startup = cli.serve_web(
        [
            "--host",
            "10.0.0.7",
            "--port",
            "9999",
            "--public-url",
            "https://app.example/ui",
            "--tls-cert",
            "c.pem",
            "--tls-key",
            "k.pem",
        ],
        contract=HostContract(_Transport()),
        principal=Principal("owner", "probe-web"),
        marketplace=InMemoryMarketplace(),
        run=_run,
        out=stream,
    )
    assert startup.public_url == "https://app.example/ui/"
    assert "mth web: https://app.example/ui/" in stream.getvalue()
    assert seen["port"] == 9999
    assert seen["ssl_certfile"] == "c.pem"
    assert seen["ssl_keyfile"] == "k.pem"
    assert seen["show"] is True

    seen.clear()
    cli.serve_web(
        ["--no-open"],
        contract=HostContract(_Transport()),
        run=_run,
        out=io.StringIO(),
    )
    assert seen["show"] is False
    assert "ssl_certfile" not in seen

    cli.serve_web(
        ["--host", "10.0.0.7"],
        contract=HostContract(_Transport()),
        run=_run,
        out=io.StringIO(),
    )
    assert "plain HTTP" in capsys.readouterr().err


def test_serve_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def _run(**kwargs: Any) -> None:
        seen.update(kwargs)

    app = cli.serve_desktop(
        ["--window-size", "640x480"],
        contract=HostContract(_Transport()),
        principal=Principal("owner", "probe-desktop"),
        marketplace=InMemoryMarketplace(),
        run=_run,
    )
    assert app.window.width == 640
    assert app.window.height == 480
    assert seen["native"] is True
    assert seen["window_size"] == (640, 480)
    assert seen["frameless"] is True


def test_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(cli, "serve_web", lambda: seen.append("web"))
    monkeypatch.setattr(cli, "serve_desktop", lambda: seen.append("desktop"))
    cli.web_main()
    cli.desktop_main()
    assert seen == ["web", "desktop"]
