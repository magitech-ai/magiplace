"""Comprehensive tests for DSH UI/UX parity: Settings, Shortcuts, ShellController, Contract, and Pages."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Any

import httpx
import pytest
from animas import Context
from nicegui import app, ui
from nicegui.testing import User
from nicegui_ai.mth.composer import DEFAULT_PLACEHOLDER

from magiplace.contract import HostContract, InProcessTransport, Principal
from magiplace.events import EventProjector
from magiplace.pages import BASE_UI_BUNDLE, register_pages
from magiplace.settings_modal import SettingsModal, UiSettingsState
from magiplace.shell_controller import ShellController
from magiplace.shortcuts_modal import (
    ShortcutsModal,
    ShortcutsRegistry,
    default_shortcuts,
)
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


class _ParityTransport:
    """In-memory host transport exercising all shell controller methods."""

    def __init__(
        self, *, fail_on: set[str] | None = None, terminal_id: str | None = "term-1"
    ) -> None:
        self.calls: list[tuple[str, Mapping[str, Any]]] = []
        self.fail_on = fail_on or set()
        self.terminal_id = terminal_id
        self.jobs_response: Any = {
            "jobs": [
                {
                    "jobId": "job-1",
                    "command": "pytest",
                    "status": "running",
                    "elapsedSeconds": 1.5,
                    "output": "running...",
                },
                "ignore-non-dict",
            ]
        }

    async def call(self, method: str, params: Mapping[str, Any]) -> Any:
        self.calls.append((method, params))
        if method in self.fail_on:
            raise RuntimeError(f"boom:{method}")
        if method == "terminal/open":
            return {"terminalId": self.terminal_id} if self.terminal_id else {}
        if method == "terminal/read":
            return {"output": "hello world"}
        if method == "job/list":
            return self.jobs_response
        return {"ok": True}


PARITY_MARKET = InMemoryMarketplace()
PARITY_MARKET.install("ollama")
PARITY_CONTRACT = HostContract(_ParityTransport())
register_pages(
    PARITY_CONTRACT,
    principal=Principal("owner", "parity"),
    marketplace=PARITY_MARKET,
    prefix="/parity-ui",
    session_id="parity-session",
)


@pytest.fixture
async def gui() -> AsyncIterator[User]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


async def test_in_process_transport_slash_resolution() -> None:
    """InProcessTransport passes slash wire names through to the dispatch.

    Underscore normalization lives in RemoteDispatch.call; the contract
    map now carries slash wire names directly.
    """

    class _SlashDispatch:
        def __init__(self) -> None:
            self.seen: list[str] = []

        async def call(self, method: str, params: dict[str, Any]) -> Any:
            self.seen.append(method)
            return {"method": method, "params": params}

    dispatch = _SlashDispatch()
    contract = HostContract(InProcessTransport(dispatch))
    res1 = await contract.invoke(Principal("owner", "u"), "session.list")
    assert res1["method"] == "session/list"
    res2 = await contract.invoke(
        Principal("owner", "u"), "terminal.read", {"terminalId": "t1"}
    )
    assert res2["method"] == "terminal/read"
    res3 = await contract.invoke(Principal("owner", "u"), "job.list")
    assert res3["method"] == "job/list"


def test_base_ui_bundle_id_follows_d_043() -> None:
    """The host enables the renamed base bundle; no mth-* alias remains."""
    assert BASE_UI_BUNDLE == "magimoire-base-ui"


async def test_shell_controller_mounts_profile_ui_bundles(
    gui: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Controllers:
        def __init__(self, ctx: Context) -> None:
            self.ctx = ctx
            self.handlers: dict[str, object] = {}

        async def call(self, method: str, params: object) -> object:
            del method, params
            return {}

    await gui.open("/parity-ui")
    ctx = Context()
    with gui:
        controller = ShellController(
            HostContract(InProcessTransport(_Controllers(ctx), ctx)),
            Principal("owner", "bundle-probe"),
            session_id="bundle-session",
            projector=EventProjector(),
        )
        service = controller.app.ui_bundle_service
        assert service is not None
        await ctx.flush()
        assert set(service.mounted_ids()) == {
            "magimoire-base-ui",
            "magiplace-host",
        }
        assert controller.app.ui_plugins.get("plugins") is not None
        assert controller.app.ui_plugins.get("automations") is not None
        navigated: list[str] = []
        monkeypatch.setattr(controller, "navigate", navigated.append)
        with ui.column() as container:
            for plugin_id in ("plugins", "automations", "liveshare"):
                plugin = controller.app.ui_plugins.get(plugin_id)
                assert plugin is not None
                plugin.render(controller.app, container)
        assert navigated == ["plugins", "automations", "liveshare"]
        await service.unmount("magiplace-host")
        await service.unmount("magimoire-base-ui")
        await ctx.flush()


async def test_shortcuts_registry_and_modal(gui: User) -> None:
    """Exercise ShortcutsRegistry search/override/restore and ShortcutsModal UI."""
    registry = ShortcutsRegistry()
    assert len(registry.search("")) == len(default_shortcuts())
    assert any(e.action_id == "toggle-sidebar" for e in registry.search("sidebar"))
    assert registry.search("zzz-nonexistent") == []

    assert registry.set_binding("toggle-sidebar", "   ") is False
    assert (
        registry.set_binding("open-shortcuts", "Ctrl+Shift+/") is False
    )  # non-editable
    assert registry.set_binding("unknown-action", "Ctrl+X") is False
    assert registry.set_binding("toggle-sidebar", "Alt+B") is True
    assert registry.override_count() == 1

    assert registry.restore_default("unknown-action") is False
    assert registry.restore_default("toggle-sidebar") is True
    assert registry.override_count() == 0

    registry.set_binding("toggle-sidebar", "Alt+B")
    assert registry.restore_all() == 1
    assert registry.restore_all() == 0

    await gui.open("/parity-ui")
    with gui:
        registry.set_binding("toggle-sidebar", "Alt+B")
        modal = ShortcutsModal(registry)
        modal.open()
        modal.search_input.set_value("zzz-nothing")
        modal._on_search(None)
        modal.search_input.set_value("sidebar")
        modal._on_search(None)
        modal._restore_one("toggle-sidebar")
        assert registry.override_count() == 0
        registry.set_binding("new-session", "Alt+N")
        modal._render_list()
        modal._restore_all()
        assert registry.override_count() == 0
        # Exercise inline edit shortcut dialog
        edit_dlg = modal._open_edit_dialog(registry.entries[0])
        for el in edit_dlg.descendants():
            if el.__class__.__name__ == "Input":
                el.set_value("Alt+Shift+B")
        gui.find("Save").click()
        assert registry.entries[0].combo == "Alt+Shift+B"
        modal.close()


def test_shortcut_reload_preserves_reassigned_defaults() -> None:
    registry = ShortcutsRegistry()
    # A user can free up a later command's default, then assign it to an
    # earlier command. Even a complete swap must survive a restart.
    assert (
        registry.apply_bindings(
            {
                "toggle-sidebar": "Ctrl+Shift+B",
                "toggle-inspector": "Ctrl+B",
            }
        )
        == 2
    )
    assert registry.resolve_action("b", ctrl=True) == "toggle-inspector"
    assert registry.resolve_action("b", ctrl=True, shift=True) == "toggle-sidebar"
    assert registry.apply_bindings({"toggle-sidebar": "Ctrl+N"}) == 0
    for invalid in (
        "Ctrl+Enter",
        "Alt+Enter",
        "Ctrl+Shift+Enter",
        "Meta+Enter",
        "Alt+Shift+Enter",
        "Shift+X",
        "j",
        "Ctrl",
        "Alt+Shift",
        "Ctrl++",
        "Ctrl+a+b",
    ):
        assert not registry.set_binding("toggle-sidebar", invalid)
        assert registry.apply_bindings({"toggle-sidebar": invalid}) == 0


async def test_shortcuts_conflicts_fixed_rows_and_capture(gui: User) -> None:
    """Rebinding rejects owned/fixed combos; capture builds combo strings."""
    from types import SimpleNamespace

    from magiplace.shortcuts_modal import (
        FIXED_RESERVATIONS,
        ShortcutsRegistry,
        combo_from_key,
        normalize_combo,
    )

    registry = ShortcutsRegistry()
    # Owned by new-session (Ctrl+N): rejected, combo unchanged.
    assert registry.set_binding("toggle-sidebar", "ctrl+n") is False
    sidebar = next(e for e in registry.entries if e.action_id == "toggle-sidebar")
    assert sidebar.combo == "Ctrl+B"
    # Rebinding to its own combo (any case) is accepted.
    assert registry.set_binding("toggle-sidebar", "CTRL+b") is True
    # Fixed menu reservations reject bare arrows.
    assert registry.set_binding("toggle-sidebar", "ArrowDown") is False
    # Non-editable entries keep their combos.
    assert registry.set_binding("send-prompt", "Ctrl+Enter") is False
    # Persisted conflicts apply first-writer-wins.
    fresh = ShortcutsRegistry()
    applied = fresh.apply_bindings(
        {
            "toggle-sidebar": "Alt+X",
            "toggle-inspector": "alt+x",
            "new-session": "ArrowUp",
        }
    )
    assert applied == 1
    assert fresh.resolve_action("x", alt=True) == "toggle-sidebar"
    # Capture builder: modifiers, lone-modifier rejection, esc naming.
    assert combo_from_key("b", alt=True) == "alt+b"
    assert combo_from_key("B", ctrl=True, shift=True) == "ctrl+shift+b"
    assert combo_from_key("Control", ctrl=True) is None
    assert combo_from_key("Escape") == "esc"
    assert normalize_combo("Ctrl + Shift + B") == "ctrl+shift+b"
    assert registry.find_conflict("ArrowDown") is None
    assert registry.find_conflict("") is None
    assert registry.resolve_action("Control", ctrl=True) is None
    # Modifier order and aliases canonicalize: Shift+Ctrl+B is the
    # inspector's Ctrl+Shift+B; Meta+N folds to Ctrl+N; Escape to esc.
    assert registry.set_binding("toggle-sidebar", "Shift+Ctrl+B") is False
    assert registry.set_binding("toggle-sidebar", "Meta+N") is False
    assert registry.set_binding("toggle-sidebar", "Escape") is False
    assert normalize_combo("Shift+Ctrl+B") == "ctrl+shift+b"
    assert normalize_combo("Meta+N") == "ctrl+n"
    # Restoring a default another entry now owns is refused (no shadowing).
    assert registry.set_binding("toggle-sidebar", "Alt+B") is True
    inspector = next(e for e in registry.entries if e.action_id == "toggle-inspector")
    assert registry.set_binding("toggle-inspector", "Ctrl+B") is True
    assert registry.restore_default("toggle-sidebar") is False
    assert sidebar.combo == "Alt+B"
    assert registry.restore_default("toggle-inspector") is True
    assert registry.restore_default("toggle-sidebar") is True
    assert inspector.combo == "Ctrl+Shift+B"
    assert sidebar.combo != "Ctrl+Shift+B"

    await gui.open("/parity-ui")
    with gui:
        modal = ShortcutsModal(ShortcutsRegistry())
        modal.open()
        labels = [
            el.text for el in modal.list_container.descendants() if hasattr(el, "text")
        ]
        for fixed_label, _keys in FIXED_RESERVATIONS:
            assert fixed_label in labels
        # Fixed rows still render when no registry entry matches the query.
        modal.search_query = "Menu dismiss"
        modal._render_list()
        labels = [
            el.text for el in modal.list_container.descendants() if hasattr(el, "text")
        ]
        assert "No matching shortcuts" not in labels
        assert "Menu dismiss" in labels
        modal.close()
        registry2 = ShortcutsRegistry()
        modal2 = ShortcutsModal(registry2)
        edit_dlg = modal2._open_edit_dialog(registry2.entries[0])
        inp = next(el for el in edit_dlg.descendants() if isinstance(el, ui.input))
        capture = next(
            listener.handler
            for listener in inp._event_listeners.values()
            if listener.type == "keydown"
        )
        assert registry2.capture_active
        for key, modifiers, expected in [
            ("n", {"ctrl": True}, "ctrl+n"),
            ("ArrowUp", {}, "arrowup"),
            ("Enter", {"ctrl": True}, "ctrl+enter"),
            ("j", {}, "j"),
        ]:
            capture(SimpleNamespace(args={"key_name": key, **modifiers}))
            assert inp.value == expected
            gui.find("Save").click()
            assert registry2.entries[0].combo == "Ctrl+B"
        capture(SimpleNamespace(args={"key_name": "b", "alt": True}))
        capture(SimpleNamespace(args={"key_name": "Control", "ctrl": True}))
        assert inp.value == "alt+b"
        ctrl = ShellController(
            HostContract(_ParityTransport()),
            Principal("owner", "cap"),
            session_id="s-cap",
            projector=EventProjector(),
        )
        ctrl.shortcuts = registry2
        assert registry2.capture_active is True
        assert ctrl.handle_key("b", ctrl=True) is False
        # The simulator has no Quasar transition, so deliver its hide event.
        hide = next(
            listener.handler
            for listener in edit_dlg._event_listeners.values()
            if listener.type == "hide"
        )
        hide()
        assert not registry2.capture_active and edit_dlg.is_deleted
        assert ctrl.handle_key("b", ctrl=True) is True
        assert registry2.set_binding("toggle-sidebar", "Alt+B")
        assert registry2.set_binding("toggle-inspector", "Ctrl+B")
        modal2._restore_one("toggle-sidebar")
        assert registry2.entries[0].combo == "Alt+B"


async def test_settings_modal_all_sections(gui: User) -> None:
    """Exercise SettingsModal General, Models, and Agent Presets sections."""
    applied: list[dict[str, Any]] = []
    opened_shortcuts: list[bool] = []
    state = UiSettingsState()

    await gui.open("/parity-ui")
    with gui:
        modal = SettingsModal(
            state,
            on_apply=lambda s: applied.append(s.as_dict()),
            on_open_shortcuts=lambda: opened_shortcuts.append(True),
        )
        modal.open()
        modal._set_theme("light")
        assert state.theme_mode == "light"
        modal._adjust_font("text_font_size", 2, 10, 22)
        assert state.text_font_size == 16
        modal._adjust_font("code_font_size", -10, 10, 16)
        assert state.code_font_size == 10
        modal._adjust_font("terminal_font_size", 50, 10, 20)
        assert state.terminal_font_size == 20
        modal._set_field("coding_tools", False)
        assert state.coding_tools is False

        modal.set_section("models")
        modal._set_field("default_model", "gpt-4o")
        assert state.default_model == "gpt-4o"

        modal.set_section("presets")
        modal._set_preset("code")
        assert state.active_preset == "code"

        modal.set_section("plugins")
        modal._adjust_font("subagent_max_concurrent", 2, 1, 16)
        assert state.subagent_max_concurrent == 6
        modal._adjust_shell_timeout(30000)
        assert state.shell_timeout_ms == 150000

        modal._open_shortcuts()
        assert opened_shortcuts == [True]
        assert applied

        # Also exercise optional callbacks = None branches
        bare = SettingsModal(UiSettingsState())
        bare._emit_apply()
        bare._open_shortcuts()


async def test_shell_controller_full_lifecycle(gui: User) -> None:
    """Exercise ShellController across prompts, sessions, terminal, jobs, settings, shortcuts, and navigation."""
    transport = _ParityTransport()
    contract = HostContract(transport)
    principal = Principal("owner", "ctrl")
    projector = EventProjector()
    projector.feed(
        type(
            "Ev",
            (),
            {
                "type": "assistant/message",
                "payload": {
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "hi"}],
                    }
                },
                "seq": 1,
            },
        )()
    )

    await gui.open("/parity-ui")
    with gui:
        ctrl = ShellController(
            contract,
            principal,
            session_id="s-main",
            projector=projector,
            root="/parity-ui",
        )
        assert len(ctrl.ingest_new_events()) == 1
        assert ctrl.ingest_new_events() == []

        ctrl.send_prompt("hello harness")
        ctrl.abort_turn()
        ctrl.select_session("s-other")
        assert ctrl.session_id == "s-other"
        ctrl.new_session("default")
        ctrl.fork_session("s-main")
        ctrl.close_session("s-other")
        ctrl.run_terminal_command("echo hi")
        ctrl.refresh_jobs()
        ctrl.kill_job("job-1")
        ctrl.set_model("gpt-4o", "high")
        ctrl.set_permission("workspace-write")
        ctrl.apply_settings(UiSettingsState(theme_mode="light", coding_tools=False))
        s_modal = ctrl.open_settings()
        s_modal.close()
        k_modal = ctrl.open_shortcuts()
        k_modal.close()
        ctrl.navigate("plugins")
        ctrl.navigate("chat")

        assert ctrl.handle_key("b", ctrl=True, shift=True) is True
        assert ctrl.handle_key("b", ctrl=True) is True
        assert ctrl.handle_key("n", ctrl=True) is True
        assert ctrl.handle_key(",", ctrl=True) is True
        assert ctrl.handle_key("/", ctrl=True) is True
        assert ctrl.handle_key("x", ctrl=False) is False

    await asyncio.sleep(0.15)
    # Run a second terminal command reusing existing terminal_id
    with gui:
        ctrl.run_terminal_command("pwd")
    await asyncio.sleep(0.1)

    called_methods = [m for m, _ in transport.calls]
    assert "session/prompt" in called_methods
    assert "session/cancel" in called_methods
    # Sessions materialize on first prompt; selection replays the log.
    assert "session/history" in called_methods
    assert "session/create" not in called_methods
    assert "session/fork" in called_methods
    assert "session/close" in called_methods
    assert "terminal/open" in called_methods
    assert "terminal/write" in called_methods
    assert "terminal/read" in called_methods
    assert "job/list" in called_methods
    assert "job/kill" in called_methods
    assert "settings/set" in called_methods


async def test_shell_controller_error_and_fallback_branches(gui: User) -> None:
    """Exercise ShellController error handling and fallback branches."""
    # 1. No terminalId returned + non-dict jobs response
    no_term = _ParityTransport(terminal_id=None)
    no_term.jobs_response = []
    await gui.open("/parity-ui")
    with gui:
        ctrl_ok = ShellController(
            HostContract(no_term),
            Principal("owner", "fb"),
            session_id="s1",
            projector=EventProjector(),
        )
        ctrl_ok.run_terminal_command("ls")
        ctrl_ok.refresh_jobs()
    await asyncio.sleep(0.1)

    # 2. Failing transport for every host method
    failing = _ParityTransport(
        fail_on={
            "session/prompt",
            "session/cancel",
            "session/create",
            "session/fork",
            "session/close",
            "terminal/open",
            "job/list",
            "job/kill",
            "settings/set",
        }
    )
    with gui:
        ctrl_err = ShellController(
            HostContract(failing),
            Principal("owner", "err"),
            session_id="s2",
            projector=EventProjector(),
        )
        ctrl_err.send_prompt("fail")
        ctrl_err.abort_turn()
        ctrl_err.new_session()
        ctrl_err.fork_session("s2")
        ctrl_err.close_session("s2")
        ctrl_err.run_terminal_command("fail")
        ctrl_err.refresh_jobs()
        ctrl_err.kill_job("j1")
        ctrl_err.apply_settings(UiSettingsState())
    await asyncio.sleep(0.15)


async def test_new_session_stays_on_empty_hero_until_first_prompt(
    gui: User,
) -> None:
    """A fresh session has no turns, so the timeline keeps the empty hero."""
    await gui.open("/parity-ui")
    transport = _ParityTransport()
    with gui:
        ctrl = ShellController(
            HostContract(transport),
            Principal("owner", "welcome"),
            session_id="s-welcome",
            projector=EventProjector(),
        )
        before = len(ctrl.state.sessions)
        ctrl.new_session("default")
        assert len(ctrl.state.sessions) == before + 1
        session = ctrl.state.get_active_session()
        assert session is not None
        assert session.turns == []
        assert ctrl.app.timeline.rendered_turns == {}
        assert ctrl.app.timeline.hero_stage.visible is True
        assert ctrl.app.composer.input._props.get("placeholder") == DEFAULT_PLACEHOLDER
        assert ctrl.session_id in ctrl._fresh_sessions


async def test_plugins_page_filtering_and_refresh(gui: User) -> None:
    """Exercise Plugins page All/Installed/Discover tabs, search filter, and Refresh."""
    page = await gui.open("/parity-ui/plugins")
    await asyncio.sleep(0.6)
    buttons = {
        el.text: el
        for el in page.elements.values()
        if el.__class__.__name__ == "Button"
    }
    assert "Installed" in buttons
    assert "Discover" in buttons
    assert "Refresh" in buttons

    # Click Installed tab, Discover tab, All tab, Refresh
    gui.find("Installed").click()
    gui.find("Discover").click()
    gui.find("All").click()
    gui.find("Refresh").click()

    # Exercise search input filter
    inputs = [el for el in page.elements.values() if el.__class__.__name__ == "Input"]
    assert inputs
    inputs[0].set_value("ollama")
    gui.find("All").click()
    # Also trigger input event directly
    with gui:
        inputs[0].set_value("ollama")
        for listener in inputs[0]._event_listeners.values():
            if listener.type == "input":
                listener.handler(None)
        # Click Back button to exercise _page_header navigation
        gui.find("Back").click()


async def test_shell_keyboard_listener_wired(gui: User) -> None:
    """Global ui.keyboard listener on / dispatches keydown shortcuts to ShellController."""
    from types import SimpleNamespace

    page = await gui.open("/parity-ui")
    keyboards = [
        el for el in page.elements.values() if el.__class__.__name__ == "Keyboard"
    ]
    assert keyboards
    kb = keyboards[0]
    with gui:
        for handler in kb._key_handlers:
            handler(
                SimpleNamespace(
                    action=SimpleNamespace(keydown=True),
                    key=SimpleNamespace(name="b"),
                    modifiers=SimpleNamespace(ctrl=True, meta=False, shift=False),
                )
            )
            handler(
                SimpleNamespace(
                    action=SimpleNamespace(keydown=False),
                    key=SimpleNamespace(name="b"),
                    modifiers=SimpleNamespace(ctrl=True, meta=False, shift=False),
                )
            )


async def test_shell_controller_workspace_change(gui: User) -> None:
    """Header workspace chooser updates workspace root and refreshes autocomplete."""
    transport = _ParityTransport()
    contract = HostContract(transport)
    await gui.open("/parity-ui")
    with gui:
        ctrl = ShellController(
            contract,
            Principal("owner", "ws"),
            session_id="s-ws",
            projector=EventProjector(),
        )
        ctrl._handle_workspace_change("/tmp/new-ws")
        assert ctrl.state.workspace_root == "/tmp/new-ws"


async def test_shell_controller_mode_change(gui: User) -> None:
    """Header mode chooser applies the work-details mode to state."""
    transport = _ParityTransport()
    contract = HostContract(transport)
    await gui.open("/parity-ui")
    with gui:
        ctrl = ShellController(
            contract,
            Principal("owner", "md"),
            session_id="s-md",
            projector=EventProjector(),
        )
        ctrl._handle_mode_change("detailed")
        assert ctrl.state.work_details_mode == "detailed"


WEB_AUTH = None


def _setup_gated_routes() -> Any:
    from magiplace.auth import WebAuth

    auth = WebAuth(token="test-web-token-1234567890")
    register_pages(
        PARITY_CONTRACT,
        principal=Principal("owner", "gated"),
        marketplace=PARITY_MARKET,
        prefix="/web-gated",
        session_id="gated-session",
        web_auth=auth,
    )
    return auth


GATED_AUTH = _setup_gated_routes()


async def test_web_auth_startup_and_gated_routes() -> None:
    """Exercise WebAuth, --no-auth startup, and HTTP 401/303/200 route protection."""
    from magiplace import cli
    from magiplace.auth import WEB_COOKIE_NAME, WebAuth
    from magiplace.startup import parse_web_args

    auth = WebAuth(token="secret-tok")
    assert auth.is_valid_token(None) is False
    assert auth.is_valid_token("wrong") is False
    assert auth.is_valid_token("secret-tok") is True
    assert auth.is_authorized({}) is False
    assert auth.is_authorized({WEB_COOKIE_NAME: "bad"}) is False
    assert auth.is_authorized({WEB_COOKIE_NAME: auth.cookie_value()}) is True
    assert (
        auth.entry_url("http://127.0.0.1:8080/")
        == "http://127.0.0.1:8080/?token=secret-tok"
    )
    assert (
        auth.entry_url("http://127.0.0.1:8080/?foo=1")
        == "http://127.0.0.1:8080/?foo=1&token=secret-tok"
    )

    parsed = parse_web_args(["--no-auth", "--port", "9001"])
    assert parsed.no_auth is True

    seen: dict[str, Any] = {}
    cli.serve_web(
        ["--no-open", "--no-auth"],
        contract=HostContract(_ParityTransport()),
        run=lambda **kw: seen.update(kw),
        out=None,
    )
    assert seen["port"] == 8080
    assert seen["show"] is False

    seen_auth: dict[str, Any] = {}
    opened: list[str] = []
    cli.serve_web(
        [],
        contract=HostContract(_ParityTransport()),
        run=lambda **kw: seen_auth.update(kw),
        out=None,
        browser_opener=lambda url, host, port: opened.append(url),
    )
    assert seen_auth["show"] is False
    assert len(opened) == 1
    assert "?token=" in opened[0]

    async with app.router.lifespan_context(app):
        for route in ("/web-gated", "/web-gated/plugins", "/web-gated/liveshare"):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                follow_redirects=False,
            ) as client:
                blocked = await client.get(route)
                assert blocked.status_code == 401

                exchanged = await client.get(f"{route}?token={GATED_AUTH.token}")
                assert exchanged.status_code == 303
                assert WEB_COOKIE_NAME in exchanged.cookies

                allowed = await client.get(route)
                assert allowed.status_code == 200


async def test_settings_extensions_and_inline_views(
    gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise custom presets, plugin search, config viewer, inline Plugins/Automations/Liveshare."""
    from pathlib import Path

    from nicegui import ui

    from magiplace.inline_views import (
        liveshare_create_action,
        liveshare_remove_action,
        render_host_automations_view,
        render_liveshare_cards,
        render_plugins_view,
        render_schedule_unavailable,
    )
    from magiplace.liveshare import OwnerSharesModel
    from magiplace.marketplace import PluginsPageModel
    from tests.fakes import InMemoryMcpAccounts

    opened_cfg: list[bool] = []
    state = UiSettingsState()
    await gui.open("/parity-ui")
    with gui:
        m_custom = SettingsModal(state, on_open_config=lambda: opened_cfg.append(True))
        m_custom._open_config_viewer()
        assert opened_cfg == [True]

        m_default = SettingsModal(state)
        m_default._open_config_viewer()
        m_default.set_section("presets")
        m_default._add_custom_preset("   ", "")
        m_default._add_custom_preset("Fast Sprint", "Custom speed preset")
        assert state.active_preset == "fast-sprint"

        m_default.set_section("plugins")
        m_default._set_plugin_query("mcp")
        assert m_default.plugin_query == "mcp"
        # Exercise search input listener
        for el in list(m_default.descendants()):
            if el.__class__.__name__ == "Input":
                el.set_value("web")
                for listener in list(el._event_listeners.values()):
                    if listener.type == "input":
                        listener.handler(None)

        # Inline Plugins view: experimental, builtin detail, add plugin, non-matching search
        accounts = InMemoryMcpAccounts(("mcp-demo",))
        p_model = PluginsPageModel(PARITY_MARKET, accounts=accounts)
        p_box = ui.column()
        applied_exp: list[UiSettingsState] = []
        p_ops = render_plugins_view(
            p_box,
            p_model,
            settings=state,
            on_apply_settings=lambda s: applied_exp.append(s),
        )
        p_ops["open_detail"]("Coding Tools", "Detail description")
        p_ops["set_tab"]("experimental")
        p_ops["toggle_experimental"]("coding_tools", False)
        p_ops["toggle_experimental"]("worktree_isolation", False)
        assert applied_exp
        # Switch toggle inside experimental DOM
        for el in p_box.descendants():
            if el.__class__.__name__ == "Switch":
                el.set_value(True)
        p_ops["set_tab"]("all")
        # Open add plugin dialog & test blank + valid input
        p_ops["open_add_plugin"]()
        for btn in list(gui.find(ui.button).elements):
            if btn.text == "Add":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
        p_ops["open_add_plugin"]()
        for dlg_el in list(gui.find(ui.input).elements):
            if dlg_el.props.get("placeholder", "").startswith("Component ID"):
                dlg_el.set_value("ollama")
        for btn in list(gui.find(ui.button).elements):
            if btn.text == "Add":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
        # Non-matching builtin filter + click card
        for el in list(p_box.descendants()):
            if el.__class__.__name__ == "Input":
                el.set_value("Coding")
                for listener in list(el._event_listeners.values()):
                    if listener.type == "input":
                        listener.handler(None)
                el.set_value("zzz-none")
                for listener in list(el._event_listeners.values()):
                    if listener.type == "input":
                        listener.handler(None)

        # Inline host-backed Automations view: refresh failure + empty render
        a_box = ui.column()
        render_schedule_unavailable(a_box)
        from magiplace.automations import AutomationsHost

        failing_schedule = HostContract(_ParityTransport(fail_on={"schedule/list"}))
        a_model = AutomationsHost(failing_schedule, Principal("owner", "p"))
        await render_host_automations_view(a_box, a_model).get("refresh")()
        assert a_model.tasks is None

        # Inline Liveshare unavailable error branch & Remove action
        failing_ls = HostContract(_ParityTransport(fail_on={"liveshare/shares/list"}))
        ls_box = ui.column()
        await render_liveshare_cards(
            ls_box,
            OwnerSharesModel(failing_ls.transport),
            Principal("owner", "p"),
            on_remove=liveshare_remove_action,
        )

        # ShellController navigate("automations"), navigate("liveshare"), OSError workspace
        ctrl = ShellController(
            HostContract(_ParityTransport()),
            Principal("owner", "inline"),
            session_id="s-inline",
            projector=EventProjector(),
        )
        ctrl.navigate("automations")
        ctrl.navigate("liveshare")
        ctrl.navigate("unknown-tab")
        ctrl.navigate("chat")
        liveshare_create_action(
            OwnerSharesModel(HostContract(_ParityTransport()).transport),
            Principal("owner", "p"),
        )
        liveshare_remove_action(
            OwnerSharesModel(HostContract(_ParityTransport()).transport),
            Principal("owner", "p"),
            "s1",
        )

        def _boom_iterdir(_self: Path) -> Any:
            raise OSError("unreadable")

        with monkeypatch.context() as mp:
            mp.setattr(Path, "iterdir", _boom_iterdir)
            ctrl._sync_autocomplete_sources()

        # Exercise account_rows() error path inside render_plugins_view timer
        class _FailAccounts(InMemoryMcpAccounts):
            async def list(self) -> list[Any]:
                raise RuntimeError("managed MCP accounts are unavailable")

        p_fail_model = PluginsPageModel(
            PARITY_MARKET, accounts=_FailAccounts(("mcp-demo",))
        )
        render_plugins_view(ui.column(), p_fail_model)

        # Exercise SessionEventFeed ValueError branch inside _poll timer
        class _MissingSessionContract:
            async def call(self, method: str, params: object) -> Any:
                raise ValueError("session not found")

        register_pages(
            HostContract(_MissingSessionContract()),  # type: ignore[arg-type]
            principal=Principal("owner", "p"),
            marketplace=PARITY_MARKET,
            prefix="/poll-missing",
            session_id="missing-sess",
            live_feed=True,
        )

    await asyncio.sleep(0.55)
    page_missing = await gui.open("/poll-missing")
    for el in list(page_missing.elements.values()):
        if el.__class__.__name__ == "Timer":
            await el.callback()
