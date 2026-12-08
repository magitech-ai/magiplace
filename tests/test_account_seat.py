"""Probes for the live Magitech identity account seat (issue #168)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace import providers
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.pages import register_pages
from magiplace.shell_controller import ShellController

app.config.add_run_config(
    reload=False,
    title="account-probe",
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

VIEW = {"sub": "user_123", "email": "jev@intelligence.ai", "name": "Jev"}


class _Transport:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = fail

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (
                method,
                {key: value for key, value in params.items() if key != "principal"},
            )
        )
        if self.fail:
            raise RuntimeError("account boom")
        if method == "account/status":
            return {"configured": True, "signedIn": True, "account": dict(VIEW)}
        if method == "account/authorizeUrl":
            return {"url": "https://issuer.example/authorize?state=s1"}
        if method in ("account/complete", "account/refresh"):
            return {"account": dict(VIEW)}
        if method == "account/signOut":
            return {"signedIn": False}
        return {"ok": True}


@pytest.fixture
async def account_user() -> AsyncIterator[User]:
    @ui.page("/account-user-probe")
    def _user_probe_page() -> None:
        ui.label("account-user-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


@pytest.fixture
async def account_gui() -> AsyncIterator[httpx.AsyncClient]:
    @ui.page("/account-probe")
    def _probe_page() -> None:
        ui.label("account-probe")

    register_pages(
        HostContract(_Transport()),
        principal=Principal("owner", "account-probe"),
        marketplace=None,  # type: ignore[arg-type]
        prefix="/account-probe",
        session_id="account-session",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client


def _controller(transport: _Transport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


def test_contract_maps_account_methods() -> None:
    contract = HostContract(_Transport())
    assert "account.status" in contract.methods
    assert "account.authorizeUrl" in contract.methods
    assert "account.complete" in contract.methods
    assert "account.refresh" in contract.methods
    assert "account.signOut" in contract.methods


@pytest.mark.asyncio
async def test_account_hydrates_from_host() -> None:
    transport = _Transport()
    controller = _controller(transport)
    await controller._hydrate_startup()
    assert controller.account == VIEW
    assert ("account/status", {}) in transport.calls


@pytest.mark.asyncio
async def test_sign_in_binds_state_and_navigates(
    account_user: User, monkeypatch: Any
) -> None:
    await account_user.open("/account-user-probe")
    with account_user:
        transport = _Transport()
        controller = _controller(transport)
        urls: list[str] = []
        monkeypatch.setattr(ui.navigate, "to", urls.append)
        await controller.account_sign_in()
        assert len(controller.account_state or "") >= 16
        assert urls == ["https://issuer.example/authorize?state=s1"]
        assert [name for name, _ in transport.calls] == ["account/authorizeUrl"]


@pytest.mark.asyncio
async def test_refresh_and_sign_out_update_seat(
    account_user: User,
) -> None:
    await account_user.open("/account-user-probe")
    with account_user:
        transport = _Transport()
        controller = _controller(transport)
        controller.account = dict(VIEW)
        await controller.account_refresh()
        assert controller.account == VIEW
        await controller.account_sign_out()
        assert controller.account is None
        assert [name for name, _ in transport.calls] == [
            "account/refresh",
            "account/signOut",
        ]


@pytest.mark.asyncio
async def test_refresh_and_sign_out_rerender_account_view(
    account_user: User, monkeypatch: Any
) -> None:
    """Refreshing or signing out re-renders the account view to match ``self.account``."""
    captured: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        __import__("nicegui_ai.mth.app", fromlist=["MthApp"]).MthApp,
        "set_shell_view",
        lambda self, name, renderer=None: captured.append((name, renderer)),
    )
    await account_user.open("/account-user-probe")
    with account_user:
        transport = _Transport()
        controller = _controller(transport)
        controller.navigate("account")
        assert captured == [("account", controller._render_account)]
        # Refresh: signed-out seat -> signed-in, view re-renders.
        await controller.account_refresh()
        assert controller.account == VIEW
        assert [name for name, _ in captured] == ["account", "account"]
        with account_user, ui.column() as box:
            captured[-1][1](box)
        labels = [c for c in account_user.find(ui.label).elements]
        assert any("jev@intelligence.ai" in str(getattr(c, "text", "")) for c in labels)
        # Sign out: signed-in seat -> None, view re-renders signed-out UI.
        await controller.account_sign_out()
        assert controller.account is None
        assert [name for name, _ in captured] == ["account", "account", "account"]
        with account_user, ui.column() as box:
            captured[-1][1](box)
        checks = [c for c in account_user.find(ui.checkbox).elements]
        assert any(
            "Remember this device" in str(getattr(c, "text", "")) for c in checks
        )


@pytest.mark.asyncio
async def test_account_failures_revert_local_state(
    account_user: User,
) -> None:
    await account_user.open("/account-user-probe")
    with account_user:
        controller = _controller(_Transport(fail=True))
        controller.account = dict(VIEW)
        await controller.account_refresh()
        assert controller.account == VIEW
        await controller.account_sign_out()
        assert controller.account == VIEW


@pytest.mark.asyncio
async def test_callback_route_completes_sign_in(account_gui: httpx.AsyncClient) -> None:
    transport = _Transport()
    register_pages(
        HostContract(transport),
        principal=Principal("owner", "account-complete"),
        marketplace=None,  # type: ignore[arg-type]
        prefix="/account-complete",
        session_id="account-complete-session",
    )
    response = await account_gui.get(
        "/account-complete/account/callback?state=s1&code=c1", follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/account-complete"
    assert ("account/complete", {"state": "s1", "code": "c1"}) in transport.calls


@pytest.mark.asyncio
async def test_callback_route_rejects_bad_and_failed_exchanges(
    account_gui: httpx.AsyncClient,
) -> None:
    response = await account_gui.get(
        "/account-probe/account/callback?state=s1", follow_redirects=False
    )
    assert response.status_code == 400
    register_pages(
        HostContract(_Transport(fail=True)),
        principal=Principal("owner", "account-fail"),
        marketplace=None,  # type: ignore[arg-type]
        prefix="/account-fail",
        session_id="account-fail-session",
    )
    response = await account_gui.get(
        "/account-fail/account/callback?state=s1&code=c1", follow_redirects=False
    )
    assert response.status_code == 400


def test_provider_mounts_only_when_configured(monkeypatch: Any) -> None:
    class _Ctx:
        def __init__(self) -> None:
            self.uses: list[tuple[Any, Any]] = []

        def get(self, *args: Any, **kwargs: Any) -> None:
            return None

        def use(self, fn: Any, config: Any = None) -> None:
            self.uses.append((fn, config))

    for key in (
        "MAGI_OIDC_ISSUER",
        "MAGI_OIDC_CLIENT_ID",
        "MAGI_OIDC_CLIENT_SECRET",
        "MAGI_OIDC_REDIRECT_URI",
    ):
        monkeypatch.delenv(key, raising=False)
    ctx = _Ctx()
    assert "oidc-account" not in providers.mount_configured_providers(ctx)
    monkeypatch.setenv("MAGI_OIDC_ISSUER", "https://issuer.example")
    ctx = _Ctx()
    assert "oidc-account" not in providers.mount_configured_providers(ctx)
    for key, value in (
        ("MAGI_OIDC_CLIENT_ID", "client"),
        ("MAGI_OIDC_CLIENT_SECRET", "secret"),
        ("MAGI_OIDC_REDIRECT_URI", "http://localhost:8080/account/callback"),
    ):
        monkeypatch.setenv(key, value)
    ctx = _Ctx()
    assert "oidc-account" in providers.mount_configured_providers(ctx)
    config = dict(ctx.uses[-1][1])
    assert config["issuer"] == "https://issuer.example"
    assert config["client_secret"] == "secret"


@pytest.mark.asyncio
async def test_account_view_renders_signed_in_state(account_user: User) -> None:
    from magiplace.inline_views import render_account_view

    await account_user.open("/account-user-probe")
    with account_user, ui.column() as box:
        render_account_view(
            box,
            VIEW,
            on_sign_in=lambda remember: None,
            on_refresh=lambda: None,
            on_sign_out=lambda: None,
        )


@pytest.mark.asyncio
async def test_navigate_account_renders_inline_view(
    account_user: User, monkeypatch: Any
) -> None:
    captured: list[tuple[Any, Any]] = []
    monkeypatch.setattr(
        __import__("nicegui_ai.mth.app", fromlist=["MthApp"]).MthApp,
        "set_shell_view",
        lambda self, name, renderer=None: captured.append((name, renderer)),
    )
    await account_user.open("/account-user-probe")
    with account_user, ui.column():
        controller = _controller(_Transport())
        controller.navigate("account")
    assert [name for name, _ in captured] == ["account"]
    renderer = captured[0][1]
    with account_user, ui.column() as box:
        renderer(box)


@pytest.mark.asyncio
async def test_shell_account_plugin_navigates(
    account_user: User, monkeypatch: Any
) -> None:
    from animas import Context

    from magiplace.contract import InProcessTransport

    class _Controllers:
        def __init__(self, ctx: Context) -> None:
            self.ctx = ctx
            self.handlers: dict[str, object] = {}

        async def call(self, method: str, params: object) -> object:
            del method, params
            return {}

    ctx = Context()
    await account_user.open("/account-user-probe")
    with account_user:
        controller = ShellController(
            HostContract(InProcessTransport(_Controllers(ctx))),
            Principal("owner", "account-bundle"),
            session_id="bundle-session",
            projector=EventProjector(),
        )
    await ctx.flush()
    plugin = controller.app.ui_plugins.get("account")
    assert plugin is not None
    # The sidebar snapshots its plugin list at build time; the host bundle is
    # mounted afterwards, so it must be refreshed for Account to be visible.
    drawer_plugins = [p.id for p in controller.app.session_drawer.ui_plugins]
    assert "account" in drawer_plugins
    seen: list[str] = []
    monkeypatch.setattr(controller, "navigate", seen.append)
    with account_user, ui.column() as box:
        plugin.render(controller.app, box)
    assert seen == ["account"]


@pytest.mark.asyncio
async def test_sign_in_rejects_missing_url(account_user: User) -> None:
    class _NoUrl(_Transport):
        async def call(self, method: str, params: Any) -> Any:
            await super().call(method, params)
            return {"url": ""}

    await account_user.open("/account-user-probe")
    with account_user:
        controller = _controller(_NoUrl())
        await controller.account_sign_in()
    assert controller.account_state is None


@pytest.mark.asyncio
async def test_callback_works_without_host_cookie(
    account_gui: httpx.AsyncClient,
) -> None:
    """The OAuth callback is bound by PKCE state, not the host web cookie.

    The browser returns to the redirect URI host (localhost) while the host
    token cookie may be scoped to a different host (127.0.0.1).
    """
    from magiplace.auth import WebAuth

    transport = _Transport()
    register_pages(
        HostContract(transport),
        principal=Principal("owner", "gated-account"),
        marketplace=None,  # type: ignore[arg-type]
        prefix="/gated-account",
        session_id="gated-account-session",
        web_auth=WebAuth(token="test-web-token-1234567890"),
    )
    response = await account_gui.get(
        "/gated-account/account/callback?state=s&code=c", follow_redirects=False
    )
    assert response.status_code == 303
    assert ("account/complete", {"state": "s", "code": "c"}) in transport.calls


@pytest.mark.asyncio
async def test_session_actions_with_non_dict_results(account_user: User) -> None:
    class _Odd(_Transport):
        async def call(self, method: str, params: Any) -> Any:
            await super().call(method, params)
            return "not-a-dict"

    await account_user.open("/account-user-probe")
    with account_user:
        controller = _controller(_Odd())
        controller.pin_session("s-1")
        controller.rename_session("s-1", "new")
        controller.archive_session("s-1")
        await asyncio.sleep(0.1)


@pytest.mark.asyncio
async def test_session_actions_with_unrelated_results(account_user: User) -> None:
    class _Unrelated(_Transport):
        async def call(self, method: str, params: Any) -> Any:
            await super().call(method, params)
            return {
                "pinnedSessionIds": ["other"],
                "title": "new",
                "archivedSessionIds": ["other"],
            }

    await account_user.open("/account-user-probe")
    with account_user:
        controller = _controller(_Unrelated())
        controller.rename_session("s-1", "new")
        await asyncio.sleep(0.1)


@pytest.mark.asyncio
async def test_account_view_renders_signed_out_state(account_user: User) -> None:
    from magiplace.inline_views import render_account_view

    await account_user.open("/account-user-probe")
    with account_user, ui.column() as box:
        render_account_view(box, None)
        render_account_view(box, None, on_sign_in=lambda remember: None)
        checks = [c for c in account_user.find(ui.checkbox).elements]
        assert any(
            "Remember this device" in str(getattr(c, "text", "")) for c in checks
        )
        buttons = [b for b in account_user.find(ui.button).elements]
        sign_in = next(
            b for b in buttons if "Sign in with Magitech" in getattr(b, "text", "")
        )
        assert "mth-btn-accent" in sign_in._classes
        assert "mth-ink-primary" not in sign_in._classes


@pytest.mark.asyncio
async def test_account_view_without_callbacks(account_user: User) -> None:
    from magiplace.inline_views import render_account_view

    await account_user.open("/account-user-probe")
    with account_user, ui.column() as box:
        render_account_view(box, VIEW)


@pytest.mark.asyncio
async def test_account_menu_item_is_rendered(account_user: User) -> None:
    from animas import Context

    from magiplace.contract import InProcessTransport

    class _Controllers:
        def __init__(self, ctx: Context) -> None:
            self.ctx = ctx
            self.handlers: dict[str, object] = {}

        async def call(self, method: str, params: object) -> object:
            del method, params
            return {}

    ctx = Context()
    await account_user.open("/account-user-probe")
    with account_user:
        ShellController(
            HostContract(InProcessTransport(_Controllers(ctx))),
            Principal("owner", "menu-render"),
            session_id="menu-session",
            projector=EventProjector(),
        )
        await ctx.flush()
    items = [
        str(getattr(child, "_text", ""))
        for item in account_user.find(ui.menu_item).elements
        for child in item.default_slot.children
    ]
    assert "Account" in items


@pytest.mark.asyncio
async def test_host_plugins_survive_a_second_controller(account_user: User) -> None:
    """The post-callback page creates a second controller on the same ctx."""
    from animas import Context

    from magiplace.contract import InProcessTransport

    class _Controllers:
        def __init__(self, ctx: Context) -> None:
            self.ctx = ctx
            self.handlers: dict[str, object] = {}

        async def call(self, method: str, params: object) -> object:
            del method, params
            return {}

    ctx = Context()
    await account_user.open("/account-user-probe")
    with account_user:
        controllers = [
            ShellController(
                HostContract(InProcessTransport(_Controllers(ctx))),
                Principal("owner", f"stable-{i}"),
                session_id=f"stable-{i}",
                projector=EventProjector(),
            )
            for i in range(2)
        ]
    assert all(
        "account" in [p.id for p in c.app.ui_plugins.navigation()] for c in controllers
    )


@pytest.mark.asyncio
async def test_sign_in_passes_remember_choice(account_user: User) -> None:
    transport = _Transport()
    urls: list[str] = []
    monkeypatch = __import__("pytest").MonkeyPatch()
    monkeypatch.setattr(ui.navigate, "to", urls.append)
    await account_user.open("/account-user-probe")
    with account_user:
        controller = _controller(transport)
        await controller.account_sign_in(False)
        monkeypatch.undo()
    assert (
        "account/authorizeUrl",
        {"state": controller.account_state, "remember": False},
    ) in transport.calls


def test_credentials_path_is_configurable(monkeypatch: Any) -> None:
    from pathlib import Path

    monkeypatch.delenv("MAGI_CREDENTIALS_FILE", raising=False)
    default = providers.credentials_path()
    assert default.name == ".credentials.yaml"
    monkeypatch.setenv("MAGI_CREDENTIALS_FILE", "/tmp/opencode/custom-creds.yaml")
    assert providers.credentials_path() == Path("/tmp/opencode/custom-creds.yaml")


def test_credentials_local_mounted(monkeypatch: Any) -> None:
    class _Ctx:
        def __init__(self) -> None:
            self.uses: list[Any] = []

        def get(self, *args: Any, **kwargs: Any) -> None:
            return None

        def use(self, fn: Any, config: Any = None) -> None:
            self.uses.append(config)

    ctx = _Ctx()
    mounted = providers.mount_configured_providers(ctx)
    assert "credentials-local" in mounted
    assert any(isinstance(c, dict) and c.get("watch") is False for c in ctx.uses)


@pytest.mark.asyncio
async def test_denied_consent_returns_to_shell(account_gui: httpx.AsyncClient) -> None:
    register_pages(
        HostContract(_Transport()),
        principal=Principal("owner", "deny-probe"),
        marketplace=None,  # type: ignore[arg-type]
        prefix="/deny-probe",
        session_id="deny-session",
    )
    response = await account_gui.get(
        "/deny-probe/account/callback?error=access_denied&error_description=nope",
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/deny-probe"
