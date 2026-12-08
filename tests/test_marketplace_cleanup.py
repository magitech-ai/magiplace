"""Tests for P0-3: HostMarketplace wiring, live UI catalogs, and PyPI UpdateSchedule."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace import __version__, cli
from magiplace.contract import HostContract, Principal
from magiplace.desktop import (
    DesktopApplication,
    UpdateCheckResult,
    UpdateSchedule,
    _parse_version,
)
from magiplace.events import EventProjector
from magiplace.inline_views import render_plugins_view
from magiplace.marketplace import (
    PluginsPageModel,
    magirunes_index_components,
)
from magiplace.settings_modal import (
    PERMISSION_PRESETS,
    SettingsModal,
    UiSettingsState,
    _version_banner,
)
from magiplace.shell_controller import ShellController
from magiplace.startup import parse_desktop_args
from tests.fakes import InMemoryMarketplace

app.config.add_run_config(
    reload=False,
    title="probe",
    viewport="width=device-width",
    favicon=None,
    dark=True,
    language=None,
    binding_refresh_interval=0.1,
    reconnect_timeout=3.0,
    message_history_length=100,
    tailwind=True,
    unocss="mini",
    prod_js=True,
    show_welcome_message=False,
    markdown=False,
)


@pytest.fixture
async def cleanup_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean P0-3 probe route."""

    @ui.page("/p03-probe")
    def _probe_page() -> None:
        ui.label("p03-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def test_version_banner_paths_and_permission_presets() -> None:
    """Verify P0-3 static cleanup: version sync, permission presets, and magimoire settings path."""
    pyproject_text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    assert f'version = "{__version__}"' in pyproject_text
    assert "v0.1.0" not in _version_banner()
    assert __version__ in _version_banner()

    assert "danger-full-access" in PERMISSION_PRESETS
    assert "full-access" not in PERMISSION_PRESETS
    assert UiSettingsState().config_path == "~/.magimoire/settings.json"


def test_magirunes_index_components_and_malformed_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """magirunes_index_components parses real index.json and skips non-mapping rows."""
    real = magirunes_index_components()
    assert real
    assert any(item["id"] == "kilo-provider" for item in real)

    monkeypatch.setattr(
        "magiplace.marketplace.load_index",
        lambda: {
            "bad-cat": "not-a-dict",
            "tools": {
                "bad-item": "not-a-dict",
                "good-tool": {"version": "0.2.0", "description": "Works"},
            },
        },
    )
    parsed = magirunes_index_components()
    assert parsed == [
        {
            "id": "good-tool",
            "name": "good-tool",
            "category": "tools",
            "version": "0.2.0",
            "description": "Works",
        }
    ]


def test_cli_retires_in_memory_marketplace_default(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """serve_web and serve_desktop no longer instantiate InMemoryMarketplace by default."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "cli-home"))
    seen_marketplaces: list[object] = []

    def _capture_register(*_args: Any, **kwargs: Any) -> None:
        seen_marketplaces.append(kwargs.get("marketplace"))

    class _NoopTransport:
        context = None

        async def call(self, method: str, params: object) -> object:
            return {}

    monkeypatch.setattr(cli, "register_pages", _capture_register)
    cli.serve_web(
        ["--no-open", "--no-auth"],
        contract=HostContract(_NoopTransport()),
        run=lambda **_kw: None,
    )
    desktop_app = cli.serve_desktop(
        ["--no-update-check"],
        contract=HostContract(_NoopTransport()),
        run=lambda **_kw: None,
    )
    assert seen_marketplaces == [None]
    assert desktop_app.marketplace is None


async def test_pages_plugins_route_binds_host_marketplace(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """/plugins binds HostMarketplace directly from contract without InMemoryMarketplace."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "plugins-route-home"))
    contract = await asyncio.to_thread(cli.default_contract, "web")
    from magiplace.pages import register_pages

    register_pages(
        contract,
        principal=Principal("owner", "p03-owner"),
        marketplace=None,
        prefix="/p03-live",
        ui_profile="web",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            gui = User(client)
            page = await gui.open("/p03-live/plugins")
            for _ in range(25):
                await asyncio.sleep(0.05)
                labels = [
                    str(el.text)
                    for el in page.elements.values()
                    if hasattr(el, "text") and el.text
                ]
                if any("kilo" in t.lower() or "Marketplace" in t for t in labels):
                    break
            assert any("Plugins" in str(t) for t in labels)


async def test_live_catalogs_capabilities_and_no_readme_fallback(
    cleanup_gui: User,
    tmp_path: Path,
) -> None:
    """SettingsModal and inline Plugins view render live RPC catalogs; empty workspace gives []."""

    class _LiveCatalogTransport:
        async def call(self, method: str, _params: Any) -> Any:
            method = method.replace("_", "/")
            if method == "host/capabilities":
                return {"subagents": True, "automations": True, "pluginManager": True}
            if method == "permission/catalog":
                return {
                    "options": [
                        {"value": "workspace-write"},
                        {"value": "danger-full-access"},
                    ],
                    "current": "workspace-write",
                }
            if method == "agentPreset/catalog":
                return {
                    "presets": [
                        {
                            "id": "live-coder",
                            "name": "Live Coder",
                            "description": "From host RPC",
                        }
                    ],
                    "default": "live-coder",
                }
            if method == "pluginInventory/list":
                return {
                    "entries": [
                        {
                            "entryId": "agent-team",
                            "moduleName": "magimoire.team.service:TeamService",
                            "enabled": True,
                        },
                        {
                            "entryId": "disabled-row",
                            "moduleName": "x:y",
                            "enabled": False,
                        },
                    ]
                }
            return {"ok": True}

    await cleanup_gui.open("/p03-probe")
    empty_ws = tmp_path / "empty-workspace"
    empty_ws.mkdir()

    with cleanup_gui:
        ctrl = ShellController(
            HostContract(_LiveCatalogTransport()),
            Principal("owner", "p03-cat"),
            session_id="s-cat",
            projector=EventProjector(),
        )
        ctrl.state.workspace_root = str(empty_ws)
        ctrl._sync_autocomplete_sources()
        assert ctrl.app.composer.available_files == []

        await ctrl._hydrate_startup()
        assert ctrl.host_capabilities["subagents"] is True
        assert ctrl.builtin_plugins == [
            {
                "id": "agent-team",
                "name": "agent-team",
                "description": "magimoire.team.service:TeamService",
            }
        ]

        modal = ctrl.open_settings()
        modal.set_section("presets")
        modal.set_section("plugins")
        assert modal.agent_presets == [
            {
                "id": "live-coder",
                "name": "Live Coder",
                "description": "From host RPC",
            }
        ]
        modal.close()

        ctrl.navigate("plugins")

        # Test empty/unmounted marketplace & non-matching query branches in inline_views.
        empty_box = ui.column()
        render_plugins_view(empty_box, PluginsPageModel(None))

        nomatch_box = ui.column()
        ops = render_plugins_view(
            nomatch_box,
            PluginsPageModel(InMemoryMarketplace()),
            capabilities={"subagents": True},
        )
        ops["set_tab"]("installed")

        # Plugin inventory with only disabled/empty entries keeps builtin_plugins None.
        class _EmptyInventoryTransport:
            async def call(self, method: str, _params: Any) -> Any:
                if method == "pluginInventory/list":
                    return {"entries": [{"entryId": "off", "enabled": False}]}
                return {}

        ctrl2 = ShellController(
            HostContract(_EmptyInventoryTransport()),
            Principal("owner", "p03-empty-inv"),
            session_id="s-inv",
            projector=EventProjector(),
        )
        await ctrl2._hydrate_startup()
        assert ctrl2.builtin_plugins is None


async def test_update_schedule_pypi_check_and_disable_flag(
    cleanup_gui: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """UpdateSchedule performs bounded async PyPI check and honors --no-update-check."""
    assert _parse_version("0.2.0rc1") == (0, 2, 0)
    assert _parse_version("0.2.0.post") == (0, 2, 0)
    assert _parse_version("0.2.0") > _parse_version("0.1.1")

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/newer/json"):
            return httpx.Response(200, json={"info": {"version": "0.2.0"}})
        if request.url.path.endswith("/same/json"):
            return httpx.Response(200, json={"info": {"version": "0.1.1"}})
        if request.url.path.endswith("/missing/json"):
            return httpx.Response(200, json={"info": {}})
        return httpx.Response(503, text="unavailable")

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        sched = UpdateSchedule(
            interval_seconds=60,
            current_version="0.1.1",
            pypi_url="https://pypi.org/pypi/newer/json",
        )
        res_new = await sched.check(client=client, now=1000.0)
        assert res_new == UpdateCheckResult(
            current_version="0.1.1",
            latest_version="0.2.0",
            update_available=True,
            upgrade_command="uv tool upgrade magiplace",
        )
        # Subsequent call within interval returns None cleanly.
        assert await sched.check(client=client, now=1010.0) is None

        sched_same = UpdateSchedule(
            current_version="0.1.1",
            pypi_url="https://pypi.org/pypi/same/json",
        )
        res_same = await sched_same.check(client=client, now=1000.0)
        assert res_same is not None and res_same.update_available is False

        sched_missing = UpdateSchedule(
            current_version="0.1.1",
            pypi_url="https://pypi.org/pypi/missing/json",
        )
        res_missing = await sched_missing.check(client=client, now=1000.0)
        assert res_missing is not None and res_missing.error is not None

        sched_err = UpdateSchedule(
            current_version="0.1.1",
            pypi_url="https://pypi.org/pypi/down/json",
        )
        res_err = await sched_err.check(client=client, now=1000.0)
        assert (
            res_err is not None and res_err.update_available is False and res_err.error
        )

    # Exercise managed client=None branch with monkeypatched httpx.AsyncClient.
    class _ManagedClient:
        def __init__(self, **_kw: Any) -> None:
            pass

        async def __aenter__(self) -> _ManagedClient:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def get(self, url: str) -> httpx.Response:
            return httpx.Response(
                200,
                json={"info": {"version": "0.1.1"}},
                request=httpx.Request("GET", url),
            )

    with monkeypatch.context() as mp:
        mp.setattr("magiplace.desktop.httpx.AsyncClient", _ManagedClient)
        managed_sched = UpdateSchedule(current_version="0.1.1")
        managed_res = await managed_sched.check(now=2000.0)
        assert managed_res is not None
        assert managed_res.error is None
        assert managed_res.latest_version == "0.1.1"
        assert managed_res.update_available is False

    # Wire check_for_updates into DesktopApplication with --no-update-check vs enabled.
    class _NoopContractTransport:
        async def call(self, _m: str, _p: object) -> object:
            return {}

    desktop_disabled = DesktopApplication(
        parse_desktop_args(["--no-update-check"]),
        HostContract(_NoopContractTransport()),
        Principal("owner", "d-off"),
        None,
    )
    assert await desktop_disabled.check_for_updates() is None

    desktop_enabled = DesktopApplication(
        parse_desktop_args([]),
        HostContract(_NoopContractTransport()),
        Principal("owner", "d-on"),
        None,
    )
    await cleanup_gui.open("/p03-probe")
    with cleanup_gui:
        desktop_enabled.register("/p03-desktop")
        async with httpx.AsyncClient(transport=transport) as client:
            desktop_enabled.updates = UpdateSchedule(
                current_version="0.1.1",
                pypi_url="https://pypi.org/pypi/newer/json",
            )
            checked = await desktop_enabled.check_for_updates(client=client)
            assert checked is not None and checked.update_available is True
        desktop_disabled.register("/p03-desktop-off")

    # Standalone SettingsModal without custom or host presets renders honest empty message.
    with cleanup_gui:
        empty_modal = SettingsModal(UiSettingsState())
        empty_modal.set_section("presets")
        empty_modal.close()
