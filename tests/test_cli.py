"""`magi-web` and `magi-desktop` entry-point probes."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from magimoire.profiles.launcher import PROFILE_FILE

from magiplace import cli
from magiplace.contract import HostContract, InProcessTransport, Principal
from magiplace.web_app import WebEntryUrl
from tests.fakes import InMemoryMarketplace


class _Transport:
    async def call(self, method: str, params: object) -> object:
        return None


def test_default_contract(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: object,
) -> None:
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    contract = cli.default_contract()
    assert isinstance(contract, HostContract)
    assert "session.list" in contract.methods


def test_default_contract_named_web_profile(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: object,
) -> None:
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    contract = cli.default_contract("web")
    assert isinstance(contract, HostContract)
    assert isinstance(contract.transport, InProcessTransport)
    profile_ctx = contract.transport.context.get("profileContext")
    assert profile_ctx["name"] == "web"
    assert Path(profile_ctx["profileFile"]).name == PROFILE_FILE


def test_serve_web_surfaces_invalid_profile_ui_bundles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from magimoire.profiles import launcher

    def fail_read(_profile: str) -> list[str]:
        raise ValueError("invalid profile bundle list")

    monkeypatch.setattr(launcher, "read_components", fail_read)
    with pytest.raises(ValueError, match="invalid profile bundle list"):
        cli.serve_web(
            ["--profile", "web"],
            contract=HostContract(_Transport()),
            run=lambda **kwargs: None,
            out=io.StringIO(),
        )


def test_serve_web(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: dict[str, Any] = {}
    opened: list[tuple[str, str, int]] = []

    def _run(**kwargs: Any) -> None:
        seen.update(kwargs)

    def _open(url: str, host: str, port: int) -> None:
        opened.append((url, host, port))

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
        browser_opener=_open,
    )
    assert startup.public_url == "https://app.example/ui/"
    printed = stream.getvalue().strip()
    assert printed.startswith("magi web: https://app.example/ui/?token=")
    assert seen["port"] == 9999
    assert seen["ssl_certfile"] == "c.pem"
    assert seen["ssl_keyfile"] == "k.pem"
    assert seen["show"] is False
    assert opened == [(printed.removeprefix("magi web: "), "10.0.0.7", 9999)]

    seen.clear()
    opened.clear()
    cli.serve_web(
        ["--no-open"],
        contract=HostContract(_Transport()),
        run=_run,
        out=io.StringIO(),
        browser_opener=_open,
    )
    assert seen["show"] is False
    assert opened == []
    assert "ssl_certfile" not in seen

    third = io.StringIO()
    cli.serve_web(
        ["--host", "10.0.0.7"],
        contract=HostContract(_Transport()),
        run=_run,
        out=third,
        browser_opener=_open,
    )
    assert "plain HTTP" in capsys.readouterr().err
    assert opened == [
        (
            third.getvalue().strip().removeprefix("magi web: "),
            "10.0.0.7",
            8080,
        )
    ]


def test_serve_web_forwards_entry_providers() -> None:
    """serve_web passes entry_providers into WebApp; their URLs are announced."""

    def _provider(base: str, entries: list[WebEntryUrl]) -> None:
        entries.append(WebEntryUrl("extra", f"{base}extra/", False))

    stream = io.StringIO()
    cli.serve_web(
        ["--no-open"],
        contract=HostContract(_Transport()),
        principal=Principal("owner", "probe-web"),
        marketplace=InMemoryMarketplace(),
        run=lambda **kwargs: None,
        out=stream,
        entry_providers=[_provider],
    )
    assert "extra: http://127.0.0.1:8080/extra/" in stream.getvalue()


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
    from nicegui import app as nicegui_app

    assert nicegui_app.native.window_args.get("easy_drag") is False


def test_serve_passes_generous_reconnect_timeout() -> None:
    """Heavy timeline replays block the client main thread for >2s.

    NiceGUI's default reconnect_timeout (3s) sets a 2s ping timeout;
    a client busy rendering a large replay misses pongs and the socket
    drops mid-replay ("Connection lost" popup, delayed updates). Both
    serve entry points must pass a generous reconnect_timeout.
    """
    web_seen: dict[str, Any] = {}
    cli.serve_web(
        ["--no-open"],
        contract=HostContract(_Transport()),
        run=lambda **kwargs: web_seen.update(kwargs),
        out=io.StringIO(),
    )
    assert web_seen["reconnect_timeout"] >= 30.0

    desktop_seen: dict[str, Any] = {}
    cli.serve_desktop(
        [],
        contract=HostContract(_Transport()),
        principal=Principal("owner", "probe-timeout"),
        marketplace=InMemoryMarketplace(),
        run=lambda **kwargs: desktop_seen.update(kwargs),
    )
    assert desktop_seen["reconnect_timeout"] >= 30.0


def test_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(cli, "serve_web", lambda: seen.append("web"))
    monkeypatch.setattr(cli, "serve_desktop", lambda: seen.append("desktop"))
    cli.web_main()
    cli.desktop_main()
    assert seen == ["web", "desktop"]


def test_load_host_env_reads_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    import os

    env_file = tmp_path / ".env"  # type: ignore[attr-defined]
    env_file.write_text("MAGI_OIDC_ISSUER=https://issuer.example\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MAGI_OIDC_ISSUER", raising=False)
    cli.load_host_env()
    assert os.getenv("MAGI_OIDC_ISSUER") == "https://issuer.example"


def test_host_entrypoints_load_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    seen: list[str] = []
    monkeypatch.setattr(cli, "load_host_env", lambda: seen.append("env"))
    monkeypatch.setattr(
        cli, "default_contract", lambda *args: HostContract(_Transport())
    )
    monkeypatch.setattr(cli.ui, "run", lambda **kwargs: seen.append("run"))
    monkeypatch.setattr(cli, "register_pages", lambda *args, **kwargs: None)
    monkeypatch.setattr(cli, "schedule_browser_open", lambda *args: seen.append("open"))
    cli.serve_web([], out=io.StringIO())
    cli.serve_desktop([])
    assert seen.count("env") == 2
    assert seen.count("open") == 1


def test_serve_desktop_viewer_client_when_relay_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    real_init = cli.DesktopApplication.__init__

    def capturing_init(
        self,
        startup,
        contract,
        principal,
        marketplace=None,
        viewer_client=None,
    ) -> None:
        seen["viewer_client"] = viewer_client
        real_init(
            self,
            startup,
            contract,
            principal,
            marketplace,
            viewer_client,
        )

    monkeypatch.setattr(cli.DesktopApplication, "__init__", capturing_init)
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_URL", "https://relay.example")
    monkeypatch.setenv("MAGI_LIVESHARE_VIEWER_TOKEN", "viewer-token")
    monkeypatch.setattr(cli.ui, "run", lambda **kwargs: None)

    cli.serve_desktop(
        [],
        contract=HostContract(_Transport()),
        principal=Principal("owner", "probe-desktop"),
        marketplace=InMemoryMarketplace(),
        run=lambda **kwargs: None,
    )

    assert seen["viewer_client"] is not None
    assert isinstance(seen["viewer_client"], cli.HttpViewerRelayClient)


def test_serve_desktop_no_viewer_client_when_relay_not_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    real_init = cli.DesktopApplication.__init__

    def capturing_init(
        self,
        startup,
        contract,
        principal,
        marketplace=None,
        viewer_client=None,
    ) -> None:
        seen["viewer_client"] = viewer_client
        real_init(
            self,
            startup,
            contract,
            principal,
            marketplace,
            viewer_client,
        )

    monkeypatch.setattr(cli.DesktopApplication, "__init__", capturing_init)
    monkeypatch.delenv("MAGI_LIVESHARE_RELAY_URL", raising=False)
    monkeypatch.delenv("MAGI_LIVESHARE_VIEWER_TOKEN", raising=False)
    monkeypatch.setattr(cli.ui, "run", lambda **kwargs: None)

    cli.serve_desktop(
        [],
        contract=HostContract(_Transport()),
        principal=Principal("owner", "probe-desktop"),
        marketplace=InMemoryMarketplace(),
        run=lambda **kwargs: None,
    )

    assert seen["viewer_client"] is None


def test_repo_gitignore_covers_dotenv_and_cwd_is_isolated() -> None:
    """Repo-local .gitignore excludes .env variants without global config, and test cwd is isolated."""
    import subprocess
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]
    assert Path.cwd() != repo_root
    assert not (Path.cwd() / ".env").exists()

    for secret_name in (".env", ".env.local", "sub/nested.env"):
        proc = subprocess.run(
            [
                "git",
                "-c",
                "core.excludesfile=/dev/null",
                "check-ignore",
                "-q",
                secret_name,
            ],
            cwd=repo_root,
            check=False,
        )
        assert proc.returncode == 0, f"{secret_name} must be ignored by repo .gitignore"

    for example_name in (".env.example", "sub/.env.example"):
        example_proc = subprocess.run(
            [
                "git",
                "-c",
                "core.excludesfile=/dev/null",
                "check-ignore",
                "-q",
                example_name,
            ],
            cwd=repo_root,
            check=False,
        )
        assert example_proc.returncode == 1, f"{example_name} must remain trackable"
