"""NiceGUI page-tree probes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Any

import httpx
import pytest
from nicegui import app
from nicegui.testing import User
from nicegui_ai.mth.app import MthApp

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector, SessionEventFeed
from magiplace.liveshare import LiveshareError, OwnerSharesModel, OwnerSharesTransport
from magiplace.marketplace import (
    MarketplaceError,
    PluginsPageModel,
)
from magiplace.mcp_accounts import AccountView
from magiplace.pages import (
    _account_action,
    _install,
    _liveshare_create,
    _liveshare_remove,
    _resolve_theme_mode,
    register_pages,
)
from tests.fakes import InMemoryMarketplace, InMemoryMcpAccounts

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


class RecordingTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Mapping[str, Any]]] = []

    async def call(self, method: str, params: Mapping[str, Any]) -> object:
        self.calls.append((method, params))
        return {"sessionId": "probe-session", "messageId": "m1"}


CONTRACT = HostContract(RecordingTransport())
MARKET = InMemoryMarketplace()
INSTALLED_MARKET = InMemoryMarketplace()
INSTALLED_MARKET.install("ollama")


class LiveshareTransport:
    def __init__(self) -> None:
        self.shares: dict[str, dict[str, Any]] = {
            "s1": {
                "shareId": "s1",
                "sessionIds": ["session-1"],
                "sessionTitle": "Test Share",
                "accessMode": "open",
                "sessionMode": "view",
                "allowsFork": False,
                "expiresAt": None,
                "revision": 1,
                "online": False,
            }
        }
        self.calls: list[tuple[str, Mapping[str, Any]]] = []

    async def call(self, method: str, params: Mapping[str, Any]) -> object:
        self.calls.append((method, params))
        if method == "liveshare/shares/list":
            return {"shares": list(self.shares.values())}
        if method == "liveshare/shares/create":
            share_id = f"s{len(self.shares) + 1}"
            share = {
                "shareId": share_id,
                "gatewayToken": f"token-{share_id}",
                "link": f"https://relay.example/s/{share_id}",
            }
            self.shares[share_id] = {
                "shareId": share_id,
                "sessionIds": params.get("session_ids", ["session-1"]),
                "sessionTitle": params.get("session_title", "New Share"),
                "accessMode": params.get("access_mode", "open"),
                "sessionMode": params.get("session_mode", "view"),
                "allowsFork": params.get("allows_fork", False),
                "expiresAt": params.get("expires_at"),
                "revision": 1,
                "online": False,
            }
            return share
        if method == "liveshare/shares/update":
            share_id = params.get("shareId")
            if share_id in self.shares:
                self.shares[share_id].update(
                    {
                        "sessionMode": params.get("session_mode"),
                        "allowsFork": params.get("allows_fork"),
                    }
                )
                return {"revision": self.shares[share_id].get("revision", 1) + 1}
            return {"revision": 2}
        if method == "liveshare/shares/remove":
            share_id = params.get("shareId")
            removed = share_id in self.shares
            if removed:
                self.shares.pop(share_id, None)
            return {"removed": removed}
        if method == "liveshare/shares/access":
            return {"version": 3, "accessMode": "open"}
        return {}


LIVESHARE_TRANSPORT = LiveshareTransport()
LIVESHARE_CONTRACT = HostContract(LIVESHARE_TRANSPORT)
LIVESHARE_MODEL = OwnerSharesModel(LIVESHARE_CONTRACT.transport)
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    prefix="/probe",
    session_id="probe-session",
)
register_pages(
    CONTRACT,
    principal=Principal("owner", "desktop"),
    prefix="/probe-frameless",
    frameless=True,
)
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=INSTALLED_MARKET,
    prefix="/probe-installed",
)
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    prefix="/probe-failed-boot",
)


class _EventContract:
    def __init__(self) -> None:
        self.calls = 0

    async def call(self, method: str, params: object) -> object:
        self.calls += 1
        if self.calls > 1:
            return {"events": []}
        return {
            "events": [
                {
                    "type": "tool/call",
                    "payload": {"callId": "c1", "name": "bash"},
                    "seq": 2,
                }
            ]
        }


ACCOUNTS = InMemoryMcpAccounts(
    ("mcp-demo", "mcp-connecting", "mcp-error", "mcp-connected")
)
ACCOUNTS.set_view(
    AccountView(
        "mcp-connecting",
        "connecting",
        "mcp-client/mcp-connecting",
        "https://auth.test/2",
    )
)
ACCOUNTS.set_view(
    AccountView("mcp-error", "error", "mcp-client/mcp-error", message="failed")
)
ACCOUNTS.set_view(AccountView("mcp-connected", "connected", "mcp-client/mcp-connected"))
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    mcp_accounts=ACCOUNTS,
    prefix="/probe-accounts",
)
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    prefix="/probe-events",
    session_id="probe-events",
    live_feed=True,
)
register_pages(
    LIVESHARE_CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    prefix="/probe-liveshare",
    session_id="probe-liveshare",
)
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    prefix="/probe-trusted",
    trusted_hosts=("test",),
)


@pytest.fixture
async def gui() -> AsyncIterator[User]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


@pytest.fixture
async def evil_gui() -> AsyncIterator[User]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://evil.example"
        ) as client:
            yield User(client)


async def test_pages_render(gui: User) -> None:
    client = await gui.open("/probe")
    assert any(isinstance(element, MthApp) for element in client.elements.values())

    plugins = await gui.open("/probe/plugins")
    labels = [
        element.text
        for element in plugins.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "Plugins" in labels
    assert any("Ollama" in str(text) for text in labels)

    installed = await gui.open("/probe-installed/plugins")
    install_buttons = [
        element.text
        for element in installed.elements.values()
        if element.__class__.__name__ == "Button"
    ]
    # The connector row is gone and one provider is already installed.
    assert install_buttons.count("Install") == 1


async def test_standalone_plugins_service_links_open_shell_settings(
    gui: User,
) -> None:
    page = await gui.open("/probe/plugins")
    search = next(
        element
        for element in page.elements.values()
        if element.__class__.__name__ == "Input"
        and element.props.get("placeholder") == "Search plugins..."
    )
    with gui:
        search.set_value("timeout")
        for listener in list(search._event_listeners.values()):
            if listener.type == "input":
                listener.handler(None)
    configure = next(
        element
        for element in page.elements.values()
        if element.__class__.__name__ == "Button"
        and element.props.get("aria-label") == "Configure Shell"
    )
    with gui:
        for listener in list(configure._event_listeners.values()):
            listener.handler(None)
    await gui.should_see("Output cap per stream", retries=10)
    assert gui.back_history[-1] == "/probe?settings=shell"


async def test_trusted_hosts_enforced_on_all_page_routes(
    gui: User, evil_gui: User
) -> None:
    """Every page route enforces trusted_hosts when configured.

    The trusted client (Host: test) opens each route; the evil client
    (Host: evil.example) is rejected with 400 on every route — including
    /plugins, /pages/{slug}, /share/{id}, which previously
    omitted the trusted-host check entirely.
    """
    paths = (
        "/probe-trusted",
        "/probe-trusted/plugins",
        "/probe-trusted/liveshare",
        "/probe-trusted/share/some-share",
        "/probe-trusted/pages/anything",
    )
    for path in paths:
        allowed = await gui.open(path)
        assert allowed.elements, f"trusted host should open {path}"

    for path in paths:
        with pytest.raises(AssertionError, match="400"):
            await evil_gui.open(path)


async def test_account_callback_enforces_trusted_hosts() -> None:
    """The OIDC callback enforces trusted_hosts even though it skips token auth.

    A bare callback URL returns 400 regardless, so this pins the behaviour
    with valid state+code params: the evil Host is rejected (400) and
    ``account.complete`` is never invoked; the trusted Host completes (303)
    and invokes it exactly once.
    """

    class _CallbackTransport:
        def __init__(self) -> None:
            self.calls: list[tuple[str, Mapping[str, Any]]] = []

        async def call(self, method: str, params: Mapping[str, Any]) -> object:
            self.calls.append(
                (
                    method.replace("_", "/"),
                    {k: v for k, v in params.items() if k != "principal"},
                )
            )
            return {"account": {}}

    transport = _CallbackTransport()
    register_pages(
        HostContract(transport),
        principal=Principal("owner", "probe"),
        marketplace=MARKET,
        prefix="/probe-trusted-callback",
        trusted_hosts=("test",),
    )
    url = "/probe-trusted-callback/account/callback?state=s&code=c"

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://evil.example"
        ) as evil:
            evil_response = await evil.get(url, follow_redirects=False)
    assert evil_response.status_code == 400
    assert transport.calls == []

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as good:
            good_response = await good.get(url, follow_redirects=False)
    assert good_response.status_code == 303
    assert transport.calls == [("account/complete", {"state": "s", "code": "c"})]


async def test_prompt_sender_and_install(gui: User) -> None:
    await gui.open("/probe/plugins")
    model = PluginsPageModel(InMemoryMarketplace())
    with gui:
        _install(model, "ollama")
    assert model.notices == ["installed ollama 1.0.1"]
    with pytest.raises(MarketplaceError, match="CONNECTOR_NOT_PORTED"):
        model.install("linear")
    with gui:
        _install(model, "linear")


async def test_shell_consumes_projection(gui: User) -> None:
    """Per-client feed: only this session's events are consumed, with no hidden raw stream."""
    page = await gui.open("/probe-events")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert not any("tool-call#" in str(text) for text in labels)

    feed = SessionEventFeed(
        HostContract(_EventContract()),  # type: ignore[arg-type]
        Principal("owner", "probe"),
        "probe-events",
    )
    await feed.poll()
    assert [e.kind for e in feed.projector.events] == ["tool-call"]
    await feed.poll()
    assert [e.kind for e in feed.projector.events] == ["tool-call"]


async def test_mcp_account_card(gui: User) -> None:
    page = await gui.open("/probe-accounts/plugins")
    await asyncio.sleep(1)
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert any("mcp-demo: not-connected" in str(text) for text in labels)
    for label in (
        "mcp-connecting: connecting",
        "mcp-error: error",
        "mcp-connected: connected",
    ):
        assert any(label in str(text) for text in labels)
    for button in ("Connect", "Cancel", "Retry", "Sign out"):
        gui.find(button).click()

    model = PluginsPageModel(InMemoryMarketplace(), accounts=ACCOUNTS)
    with gui:
        _account_action(model, "connect", "mcp-demo")
        _account_action(model, "sign-out", "mcp-demo")
        _account_action(model, "nope", "mcp-demo")
    await asyncio.sleep(0.2)
    assert model.notices[-2:] == ["connect mcp-demo", "sign-out mcp-demo"]


async def test_liveshare_page(gui: User) -> None:
    page = await gui.open("/probe-liveshare/liveshare")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "Liveshare Shares" in labels
    assert any("Test Share (s1)" in str(text) for text in labels)
    assert any("Mode: open | Tier: view" in str(text) for text in labels)
    assert any("Fork: off" in str(text) for text in labels)
    # The Create Share button exists.
    buttons = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Button"
    ]
    assert "Create Share" in buttons


async def test_liveshare_transport_roundtrip() -> None:
    """Exercise all OwnerSharesTransport methods against a fresh mock."""
    fresh = LiveshareTransport()
    transport = OwnerSharesTransport(fresh)
    principal = {"kind": "owner", "id": "probe"}

    shares = await transport.list(principal)
    assert len(shares) == 1
    assert shares[0].share_id == "s1"
    assert shares[0].session_title == "Test Share"

    created = await transport.create(
        principal, {"session_title": "New", "session_ids": ["s2"]}
    )
    assert created["shareId"] == "s2"
    assert created["gatewayToken"] == "token-s2"

    updated = await transport.update(
        principal, "s2", {"session_mode": "write", "allows_fork": True}
    )
    assert updated["revision"] == 2

    access = await transport.access(principal, "s1")
    assert access["version"] == 3
    assert access["accessMode"] == "open"

    removed = await transport.remove(principal, "s1")
    assert removed["removed"] is True


async def test_liveshare_model_roundtrip() -> None:
    """Exercise all OwnerSharesModel methods against a fresh mock."""
    fresh = LiveshareTransport()
    model = OwnerSharesModel(fresh)
    principal = {"kind": "owner", "id": "probe"}

    shares = await model.list(principal)
    assert len(shares) == 1
    assert shares[0].share_id == "s1"

    created = await model.create(
        principal, {"session_title": "New", "session_ids": ["s2"]}
    )
    assert created["shareId"] == "s2"
    assert "created share s2" in model.notices

    updated = await model.update(
        principal, "s2", {"session_mode": "write", "allows_fork": True}
    )
    assert updated["revision"] == 2
    assert "updated share s2" in model.notices

    access = await model.access(principal, "s1")
    assert access["version"] == 3

    removed = await model.remove(principal, "s1")
    assert removed["removed"] is True
    assert "removed share s1" in model.notices


def test_liveshare_error() -> None:
    """The error wrapper carries its code and message."""
    err = LiveshareError("CODE", "message")
    assert err.code == "CODE"
    assert str(err) == "CODE: message"


async def test_liveshare_page_empty() -> None:
    """The empty-shares case and expires_at rendering."""
    empty = HostContract(LiveshareTransport())
    empty.transport.shares = {}
    model = OwnerSharesModel(empty.transport)
    principal = {"kind": "owner", "id": "probe"}

    shares = await model.list(principal)
    assert shares == ()
    # Create a share with expires_at to exercise that branch
    expired = HostContract(LiveshareTransport())
    expired.transport.shares.clear()
    expired.transport.shares["s-expired"] = {
        "shareId": "s-expired",
        "sessionIds": ["s"],
        "sessionTitle": "Expired Share",
        "accessMode": "open",
        "sessionMode": "view",
        "allowsFork": False,
        "expiresAt": "2030-01-01T00:00:00Z",
        "revision": 1,
        "online": False,
    }
    model2 = OwnerSharesModel(expired.transport)
    shares2 = await model2.list(principal)
    assert len(shares2) == 1
    assert shares2[0].expires_at == "2030-01-01T00:00:00Z"


async def test_liveshare_page_exceptions() -> None:
    """The model methods don't add notices on failure."""
    failing = LiveshareTransport()

    async def fail_call(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("down")

    failing.call = fail_call
    contract = HostContract(failing)
    model = OwnerSharesModel(contract.transport)
    principal = Principal("owner", "probe")

    # Model methods should raise, not add notices
    with pytest.raises(RuntimeError):
        await model.remove(principal.as_dict(), "s1")
    assert model.notices == []

    with pytest.raises(RuntimeError):
        await model.create(
            principal.as_dict(), {"session_title": "X", "session_ids": ["s"]}
        )
    assert model.notices == []


async def test_liveshare_page_empty_and_expiry(gui: User) -> None:
    """Empty-list and expires_at branches render through the page."""
    empty = LiveshareTransport()
    empty.shares.clear()
    empty_contract = HostContract(empty)
    register_pages(
        empty_contract,
        principal=Principal("owner", "probe"),
        marketplace=MARKET,
        prefix="/probe-liveshare-empty",
    )
    page = await gui.open("/probe-liveshare-empty/liveshare")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "No shares published." in labels

    expiring = LiveshareTransport()
    expiring.shares.clear()
    expiring.shares["s-exp"] = {
        "shareId": "s-exp",
        "sessionIds": ["s"],
        "sessionTitle": "Expiring",
        "accessMode": "open",
        "sessionMode": "view",
        "allowsFork": False,
        "expiresAt": "2030-01-01T00:00:00Z",
        "revision": 1,
        "online": False,
    }
    exp_contract = HostContract(expiring)
    register_pages(
        exp_contract,
        principal=Principal("owner", "probe"),
        marketplace=MARKET,
        prefix="/probe-liveshare-exp",
    )
    page = await gui.open("/probe-liveshare-exp/liveshare")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert any("Expires: 2030-01-01T00:00:00Z" in str(text) for text in labels)


async def test_liveshare_helpers(gui: User) -> None:
    """The module-level create/remove helpers fire their timers and notify."""
    ok = LiveshareTransport()
    model = OwnerSharesModel(HostContract(ok).transport)
    principal = Principal("owner", "probe")
    await gui.open("/probe-liveshare/liveshare")
    with gui:
        _liveshare_create(model, principal)
    await asyncio.sleep(0.2)
    assert model.notices == ["created share s2"]
    model.notices.clear()
    with gui:
        _liveshare_remove(model, principal, "s1")
    await asyncio.sleep(0.2)
    assert model.notices == ["removed share s1"]

    failing = LiveshareTransport()

    async def fail_call(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("down")

    failing.call = fail_call
    bad_model = OwnerSharesModel(HostContract(failing).transport)
    with gui:
        _liveshare_create(bad_model, principal)
        _liveshare_remove(bad_model, principal, "s1")
    await asyncio.sleep(0.2)
    assert bad_model.notices == []


class _ThemeStubContract:
    """Duck-typed contract returning a fixed settings.get payload."""

    def __init__(self, payload: Any) -> None:
        self.payload = payload

    async def invoke(self, _principal: Any, method: str, _params: Any = None) -> Any:
        assert method == "settings.get"
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


async def test_resolve_theme_mode_from_persisted_preferences() -> None:
    """Standalone pages must honor the persisted theme_mode, not hardcode dark."""
    principal = Principal("owner", "probe")
    light = await _resolve_theme_mode(
        _ThemeStubContract({"value": {"theme_mode": "light"}}),
        principal,  # type: ignore[arg-type]
    )
    assert light == "light"
    system = await _resolve_theme_mode(
        _ThemeStubContract({"value": {"theme_mode": "system"}}),
        principal,  # type: ignore[arg-type]
    )
    assert system == "system"


async def test_resolve_theme_mode_uses_system_without_a_valid_preference() -> None:
    """Follow the system on first run and if preferences are unavailable."""
    principal = Principal("owner", "probe")
    for payload in (
        {"value": {"theme_mode": "neon"}},
        {"value": {"theme_mode": 7}},
        {"value": None},
        {},
        None,
        RuntimeError("down"),
    ):
        mode = await _resolve_theme_mode(
            _ThemeStubContract(payload),
            principal,  # type: ignore[arg-type]
        )
        assert mode == "system", payload


async def test_shell_controller_seeded_theme_mode(gui: User) -> None:
    """Root shell seeds MthApp with the resolved mode so first paint matches
    every other page (no dark->light flip after hydration)."""
    from magiplace.shell_controller import ShellController

    await gui.open("/probe-liveshare/liveshare")
    with gui:
        controller = ShellController(
            HostContract(RecordingTransport()),
            Principal("owner", "probe"),
            session_id="theme-probe",
            projector=EventProjector(),
            theme_mode="light",
        )
    assert controller.state.theme_mode == "light"
    assert controller.settings.theme_mode == "light"


async def test_only_frameless_route_has_window_controls(
    gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    monkeypatch.setattr(app.native, "main_window", Mock())
    for route, expected in (("/probe-frameless", True), ("/probe", False)):
        client = await gui.open(route)
        assert (
            any("mp-titlebar" in el.classes for el in client.elements.values())
            is expected
        )


async def test_unknown_settings_link_opens_general(gui: User) -> None:
    page = await gui.open("/probe?settings=removed")
    await gui.should_see("Default permission preset")
    assert [
        element.props.get("data-settings-section")
        for element in page.elements.values()
        if element.props.get("aria-current") == "page"
    ] == ["general"]
