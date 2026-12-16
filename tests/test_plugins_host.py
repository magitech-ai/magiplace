"""Host-backed Plugins page probes (PARITY row 124).

The page's install/enable/disable/remove/detail flows are wired to the
contract's ``plugins/*`` methods through :class:`HostMarketplace` whenever the
transport owns a mounted plugin manager; the deterministic in-memory
marketplace stays the fallback when it does not.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from animas import Context
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.marketplace import (
    HostMarketplace,
    PluginsPageModel,
    host_marketplace_from_transport,
)
from magiplace.shell_controller import ShellController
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


class _PluginTransport:
    """Serves the plugins/* contract surface over an in-memory manager."""

    def __init__(self, *, has_manager: bool = True) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_on: set[str] = set()
        self.context = Context()
        if has_manager:
            self.context.provide("pluginManager", object())
        self.enabled = True
        self.removed = False

    async def call(self, method: str, params: Any) -> Any:
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method in self.fail_on:
            raise RuntimeError(f"boom:{method}")
        if method == "plugins/list":
            return {
                "bundles": [
                    {
                        "name": "mcp-tools",
                        "title": "MCP Tools",
                        "version": "0.3.0",
                        "kind": "extension",
                        "installed": True,
                        "enabled": self.enabled,
                        "removable": True,
                        "description": "Extra MCP tools",
                    },
                    {
                        "name": "kilo",
                        "title": "Kilo Provider",
                        "version": "1.0.0",
                        "kind": "provider",
                        "installed": True,
                        "enabled": True,
                        "removable": False,
                        "description": "Official Kilo models",
                    },
                    {
                        "name": "planner",
                        "title": "Planner",
                        "version": "0.1.0",
                        "kind": "extension",
                        "installed": False,
                        "enabled": False,
                        "removable": False,
                        "description": "Optional planner",
                    },
                ],
                "plugins": [],
            }
        if method == "plugins/install":
            return {"installed": str(params.get("spec"))}
        if method in ("plugins/enable", "plugins/disable"):
            self.enabled = method == "plugins/enable"
            return {"ok": True}
        if method == "plugins/remove":
            self.removed = True
            return {"removed": True}
        if method == "plugins/detail":
            return {
                "name": "MCP Tools",
                "description": "Extra MCP tools",
                "version": "0.3.0",
            }
        if method == "interactions/list":
            return {"approvals": [], "questions": []}
        return {"ok": True}


@pytest.fixture
async def plugins_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean probe route."""

    @ui.page("/plugins-host-probe")
    def _probe_page() -> None:
        ui.label("plugins-host-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _contract(transport: _PluginTransport) -> HostContract:
    return HostContract(transport)


def _calls(transport: _PluginTransport, method: str) -> list[dict[str, Any]]:
    return [params for name, params in transport.calls if name == method]


def test_contract_maps_plugins_surface() -> None:
    """The contract exposes every plugins/* operation."""
    contract = HostContract(_PluginTransport())
    assert {
        "plugins.list",
        "plugins.install",
        "plugins.enable",
        "plugins.disable",
        "plugins.remove",
        "plugins.detail",
    } <= set(contract.methods)


def test_host_marketplace_gate_and_rows() -> None:
    """The gate needs a mounted manager; rows mirror the host bundles."""
    gated = _PluginTransport(has_manager=False)
    assert (
        host_marketplace_from_transport(_contract(gated), Principal("owner", "x"))
        is None
    )
    transport = _PluginTransport()
    principal = Principal("owner", "web")
    host = host_marketplace_from_transport(_contract(transport), principal)
    assert host is not None
    assert HostMarketplace(_contract(transport), principal).bundles == ()

    asyncio.run(host.refresh())
    assert [row["id"] for row in host.rows()] == ["mcp-tools", "kilo", "planner"]
    assert host.rows()[0] == {
        "id": "mcp-tools",
        "name": "MCP Tools",
        "description": "Extra MCP tools",
        "version": "0.3.0",
        "kind": "extension",
        "installed": True,
        "enabled": True,
        "removable": True,
        "managed": True,
    }
    assert _calls(transport, "plugins/list") == [{}]


def test_host_rows_official_enabled_counts_as_installed() -> None:
    """Official bundles: install means enable; enabled ones read as installed.

    The host plugin manager reports official bundles as installed=False
    (that flag means profile-installed third-party) even after install
    enables them, so the Plugins page Installed tab would stay empty and
    the All tab would keep offering Install. Enabled officials must read
    as installed; disabled officials must not.
    """

    class _OfficialTransport(_PluginTransport):
        async def call(self, method: str, params: Any) -> Any:
            if method == "plugins/list":
                return {
                    "bundles": [
                        {
                            "name": "web-search-tool",
                            "title": "Web Search Tool",
                            "version": "0.1.0",
                            "kind": "tool",
                            "installed": False,
                            "enabled": True,
                            "removable": False,
                        },
                        {
                            "name": "planner",
                            "title": "Planner",
                            "version": "0.1.0",
                            "kind": "extension",
                            "installed": False,
                            "enabled": False,
                            "removable": False,
                        },
                    ]
                }
            return await super().call(method, params)

    host = HostMarketplace(_contract(_OfficialTransport()), Principal("owner", "web"))
    asyncio.run(host.refresh())
    rows = {str(row["id"]): row for row in host.rows()}
    assert rows["web-search-tool"]["installed"] is True
    assert rows["planner"]["installed"] is False


def test_host_marketplace_failures_and_mapping() -> None:
    """Non-dict payloads and toggles map through the contract methods."""
    transport = _PluginTransport()
    transport.fail_on.add("plugins/detail")
    host = HostMarketplace(_contract(transport), Principal("owner", "web"))

    async def _scenario() -> None:
        transport.calls.clear()
        assert await host.install("git+https://example.com/b") == {
            "installed": "git+https://example.com/b"
        }
        assert await host.set_enabled("mcp-tools", False) == {"ok": True}
        assert await host.set_enabled("mcp-tools", True) == {"ok": True}
        assert await host.remove("mcp-tools") == {"removed": True}
        with pytest.raises(RuntimeError, match="plugins/detail"):
            await host.detail("mcp-tools")
        # The contract surface saw every mapped plugins/* method, in order.
        assert [name for name, _ in transport.calls] == [
            "plugins/install",
            "plugins/disable",
            "plugins/enable",
            "plugins/remove",
            "plugins/detail",
        ]
        # A non-dict list payload collapses to an empty bundle set.
        transport.calls.clear()

        class _Raw:
            async def call(self, _method: str, _params: Any) -> Any:
                return "not-a-dict"

        raw_host = HostMarketplace(HostContract(_Raw()), Principal("owner", "web"))
        assert await raw_host.refresh() == ()
        assert raw_host.rows() == []

    asyncio.run(_scenario())


def test_model_host_operations_cache_rows() -> None:
    """The page model caches host rows and records operation notices."""
    transport = _PluginTransport()
    model = PluginsPageModel(
        InMemoryMarketplace(),
        host=HostMarketplace(_contract(transport), Principal("owner", "web")),
    )
    assert model.rows() == []  # host-backed pages start empty until refreshed

    async def _scenario() -> None:
        await model.refresh_host()
        assert [row["id"] for row in model.rows()] == ["mcp-tools", "kilo", "planner"]
        await model.install_host("git+https://example.com/b")
        await model.set_host_enabled("mcp-tools", False)
        await model.remove_host("mcp-tools")
        detail = await model.host_detail("mcp-tools")
        assert detail["name"] == "MCP Tools"
        assert "installed git+https://example.com/b" in model.notices
        assert "disabled mcp-tools" in model.notices
        assert "removed mcp-tools" in model.notices
        assert "refreshed" in model.notices

        bare = PluginsPageModel(InMemoryMarketplace())
        with pytest.raises(Exception) as exc_info:
            await bare.refresh_host()
        assert exc_info.value.code == "PLUGIN_MANAGER_UNAVAILABLE"  # type: ignore[attr-defined]
        with pytest.raises(Exception) as install_exc:
            await bare.install_host("spec")
        assert install_exc.value.code == "PLUGIN_MANAGER_UNAVAILABLE"  # type: ignore[attr-defined]
        with pytest.raises(Exception) as toggle_exc:
            await bare.set_host_enabled("x", True)
        assert toggle_exc.value.code == "PLUGIN_MANAGER_UNAVAILABLE"  # type: ignore[attr-defined]
        with pytest.raises(Exception) as remove_exc:
            await bare.remove_host("x")
        assert remove_exc.value.code == "PLUGIN_MANAGER_UNAVAILABLE"  # type: ignore[attr-defined]
        with pytest.raises(Exception) as detail_exc:
            await bare.host_detail("x")
        assert detail_exc.value.code == "PLUGIN_MANAGER_UNAVAILABLE"  # type: ignore[attr-defined]

    asyncio.run(_scenario())


async def test_plugins_page_host_flows(plugins_gui: User) -> None:
    """Install, toggle, remove and detail actions drive the host manager."""
    await plugins_gui.open("/plugins-host-probe")
    transport = _PluginTransport()
    with plugins_gui:
        controller = ShellController(
            _contract(transport),
            Principal("owner", "web"),
            session_id="s-1",
            projector=EventProjector(),
        )
        assert controller.plugins_host is not None
        controller.navigate("plugins")
    await asyncio.sleep(0.25)

    async def _click(label: str) -> None:
        with plugins_gui:
            for btn in list(plugins_gui.find(ui.button).elements):
                if btn.text == label:
                    for listener in list(btn._event_listeners.values()):
                        listener.handler(None)
                    break
        await asyncio.sleep(0.25)

    # Toggle, remove and detail buttons of the managed bundle row.
    await _click("Disable")
    await _click("Remove")
    await _click("Details")
    # An uninstalled managed row installs through the host manager.
    await _click("Install")

    # Add-plugin dialog installs by spec through the host manager.
    await _click("Add plugin")
    with plugins_gui:
        for inp in list(plugins_gui.find(ui.input).elements):
            if inp.props.get("placeholder") == "Component ID, git URL, or local path":
                inp.value = "git+https://example.com/bundle"
        for btn in list(plugins_gui.find(ui.button).elements):
            if btn.text == "Add":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
    await asyncio.sleep(0.3)

    # The Refresh button re-reads the host manager.
    await _click("Refresh")
    await asyncio.sleep(0.25)

    assert _calls(transport, "plugins/list")
    # Only mcp-tools and kilo render a Disable button; find order is a
    # probe artifact, but the target is always one of the enabled bundles.
    toggles = _calls(transport, "plugins/disable")
    assert len(toggles) == 1
    assert toggles[0]["name"] in {"mcp-tools", "kilo"}
    # Remove only renders for the removable bundle, so the target is exact.
    assert _calls(transport, "plugins/remove") == [{"name": "mcp-tools"}]
    # The Details row action drives the host with its bundle name.
    details = _calls(transport, "plugins/detail")
    assert len(details) == 1
    assert details[0]["name"] in {"mcp-tools", "kilo"}
    assert _calls(transport, "plugins/install") == [
        {"spec": "planner"},
        {"spec": "git+https://example.com/bundle"},
    ]


async def test_plugins_page_demo_fallback(plugins_gui: User) -> None:
    """Without a mounted manager and without an injected marketplace the
    page renders no rows; an explicitly injected demo seam still installs."""
    await plugins_gui.open("/plugins-host-probe")
    transport = _PluginTransport(has_manager=False)
    with plugins_gui:
        controller = ShellController(
            _contract(transport),
            Principal("owner", "web"),
            session_id="s-1",
            projector=EventProjector(),
        )
        assert controller.plugins_host is None
        controller.navigate("plugins")
        await asyncio.sleep(0.15)
        # No marketplace injected: no rows, so no Install button exists.
        assert not any(
            btn.text == "Install" for btn in plugins_gui.find(ui.button).elements
        )

        # The demo seam is available when explicitly injected (tests and
        # standalone UIs); installing flips the injected model, not the host.
        from magiplace.marketplace import PluginsPageModel
        from tests.fakes import InMemoryMarketplace

        demo = PluginsPageModel(InMemoryMarketplace())
        controller.marketplace = demo.marketplace
        controller.navigate("plugins")
        await asyncio.sleep(0.15)
        for btn in list(plugins_gui.find(ui.button).elements):
            if btn.text == "Install":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
    await asyncio.sleep(0.15)
    assert _calls(transport, "plugins/install") == []
    assert demo.marketplace is not None
    records = demo.marketplace.discover()
    assert any(record.installed for record in records)


async def test_catalog_finds_descriptions_and_opens_service_settings(
    plugins_gui: User,
) -> None:
    await plugins_gui.open("/plugins-host-probe")
    with plugins_gui:
        controller = ShellController(
            _contract(_PluginTransport()),
            Principal("owner", "web"),
            session_id="s-1",
            projector=EventProjector(),
        )
        controller.navigate("plugins")
    await plugins_gui.should_see("Extra MCP tools")
    with plugins_gui:
        search = next(
            el
            for el in plugins_gui.find(ui.input).elements
            if el.props.get("placeholder") == "Search plugins..."
        )

        def filter_by(query: str) -> None:
            search.set_value(query)
            next(
                event
                for event in search._event_listeners.values()
                if event.type == "input"
            ).handler(None)

        filter_by("OFFICIAL")
    await plugins_gui.should_see("Kilo Provider 1.0.0")
    await plugins_gui.should_not_see("MCP Tools 0.3.0")
    await plugins_gui.should_not_see("Built-in plugin settings")
    with plugins_gui:
        filter_by("timeout")
        button = next(
            el
            for el in plugins_gui.find(ui.button).elements
            if el.props.get("aria-label") == "Configure Shell"
        )
        for listener in button._event_listeners.values():
            listener.handler(None)
    await plugins_gui.should_see("Output cap per stream")
