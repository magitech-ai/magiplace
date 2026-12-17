"""Visual-parity probes for the DSH Web shell-chrome audit (host layer).

Pins the magiplace-side verdicts: Workflow is not a top-level sidebar entry,
the automations nav uses the DSH label, a persisted active preset buffers
silently when no live agent exists yet (no error toast on load), the shell
carries the magiplace build version, and plugin empty states say what is
actually missing.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

import magiplace
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.inline_views import render_plugins_view
from magiplace.marketplace import PluginsPageModel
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


class _Transport:
    """Records calls; agentPreset/select fails with a configurable message."""

    def __init__(self, *, select_error: str | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.select_error = select_error

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        clean = {k: v for k, v in params.items() if k != "principal"}
        self.calls.append((method, clean))
        if method == "agentPreset/select" and self.select_error is not None:
            raise RuntimeError(self.select_error)
        if method == "agentPreset/select":
            return {"sessionId": clean["sessionId"], "preset": clean["presetId"]}
        return {"ok": True}


@pytest.fixture
async def gui() -> AsyncIterator[User]:
    @ui.page("/visual-parity-probe")
    def _probe_page() -> None:
        ui.label("visual-parity-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _Transport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


def _label_texts(element: Any) -> list[str]:
    return [
        str(descendant.text)
        for descendant in element.descendants()
        if isinstance(descendant, ui.label)
    ]


async def test_host_nav_sections_and_labels(gui: User) -> None:
    await gui.open("/visual-parity-probe")
    with gui:
        controller = _controller(_Transport())
    plugins = {p.id: p for p in controller.app.ui_plugins.navigation()}
    assert plugins["workflow"].section == "more"
    assert plugins["automations"].title == "Automation tasks"
    assert plugins["plugins"].section == "primary"


async def test_shell_carries_magiplace_build_version(gui: User) -> None:
    await gui.open("/visual-parity-probe")
    with gui:
        controller = _controller(_Transport())
    assert controller.app.session_drawer.build_version == magiplace.__version__
    assert controller.state.sessions[0].draft is True
    assert controller.state.sessions[0].title == "New Session"
    assert controller.state.sessions[0].id == "s-1"
    assert controller.state.theme_mode == "system"


async def test_apply_active_preset_buffers_when_no_live_agent(gui: User) -> None:
    await gui.open("/visual-parity-probe")
    transport = _Transport(select_error="no live agent for session: s-1")
    with gui:
        controller = _controller(transport)
        controller.state.agent_preset = "standard"
        updated = replace(controller.settings, active_preset="minimal")
        controller.apply_settings(updated)
    await asyncio.sleep(0.8)
    # Buffered for the first prompt instead of reverting with an error toast.
    assert controller.state.agent_preset == "minimal"
    assert controller._pending_options["s-1"]["preset"] == "minimal"
    assert "s-1" in controller._fresh_sessions


async def test_apply_active_preset_buffers_without_rpc_when_fresh(gui: User) -> None:
    """A fresh (no live agent) session buffers without any preset RPC."""
    await gui.open("/visual-parity-probe")
    transport = _Transport()
    with gui:
        controller = _controller(transport)
        controller.state.agent_preset = "standard"
        controller._fresh_sessions.add("s-1")
        controller.apply_settings(replace(controller.settings, active_preset="minimal"))
    await asyncio.sleep(0.3)
    assert [call for call in transport.calls if call[0] == "agentPreset/select"] == []
    assert controller._pending_options["s-1"]["preset"] == "minimal"
    assert controller.state.agent_preset == "minimal"


async def test_apply_active_preset_still_reverts_on_real_failure(gui: User) -> None:
    await gui.open("/visual-parity-probe")
    transport = _Transport(select_error="boom")
    with gui:
        controller = _controller(transport)
        controller.state.agent_preset = "standard"
        updated = replace(controller.settings, active_preset="minimal")
        controller.apply_settings(updated)
    await asyncio.sleep(0.8)
    assert controller.state.agent_preset == "standard"
    assert "s-1" not in controller._pending_options


async def test_plugins_empty_states_say_what_is_missing(gui: User) -> None:
    await gui.open("/visual-parity-probe")
    with gui:
        # No host and no marketplace: honest not-mounted state.
        bare_box = ui.column()
        render_plugins_view(bare_box, PluginsPageModel())
        assert "Plugin manager is not mounted on this host." in _label_texts(bare_box)

        # Marketplace mounted, nothing installed yet.
        box = ui.column()
        marketplace = InMemoryMarketplace()
        model = PluginsPageModel(marketplace)
        ops = render_plugins_view(box, model)
        ops["set_tab"]("installed")
        assert any("No plugins installed yet" in text for text in _label_texts(box))

        # Search with no matches keeps the matching copy.
        ops["set_tab"]("all")
        for element in box.descendants():
            if element.__class__.__name__ == "Input":
                element.set_value("zzz-none-matching")
                for listener in list(element._event_listeners.values()):
                    if listener.type == "input":
                        listener.handler(None)
        assert "No matching plugins." in _label_texts(box)

        # Everything discoverable installed: nothing left to discover.
        for record in marketplace.discover():
            if record.kind != "connector":
                model.install(record.id)
        for element in box.descendants():
            if element.__class__.__name__ == "Input":
                element.set_value("")
                for listener in list(element._event_listeners.values()):
                    if listener.type == "input":
                        listener.handler(None)
        ops["set_tab"]("discover")
        assert "No plugins available to discover." in _label_texts(box)

        # Empty catalog on the All tab.
        empty_box = ui.column()
        empty_ops = render_plugins_view(
            empty_box, PluginsPageModel(InMemoryMarketplace(records=()))
        )
        empty_ops["set_tab"]("all")
        assert any(
            "No plugins available yet" in text for text in _label_texts(empty_box)
        )


async def test_host_capabilities_helper_branches() -> None:
    from magiplace.pages import _host_capabilities

    class _Stub:
        def __init__(self, result: Any = None, *, raises: bool = False) -> None:
            self.result = result
            self.raises = raises

        async def invoke(self, principal: Any, method: str, params: Any = None) -> Any:
            del principal, method, params
            if self.raises:
                raise RuntimeError("down")
            return self.result

    principal = Principal("owner", "probe")
    assert await _host_capabilities(_Stub({"plugins": True}), principal) == {  # type: ignore[arg-type]
        "plugins": True
    }
    assert await _host_capabilities(_Stub("nope"), principal) == {}  # type: ignore[arg-type]
    assert await _host_capabilities(_Stub(raises=True), principal) == {}  # type: ignore[arg-type]


async def test_drawers_preserve_wide_choice_and_dismiss_overlays(gui: User) -> None:
    from types import SimpleNamespace

    await gui.open("/visual-parity-probe")
    with gui:
        controller = _controller(_Transport())
        shell = controller.app

        def resize(width: int) -> None:
            observer = next(el for el in shell if el.tag == "q-resize-observer")
            handler = next(iter(observer._event_listeners.values())).handler
            handler(SimpleNamespace(args={"width": width}))

        resize(1280)
        assert not shell.session_drawer.collapsed
        resize(768)
        assert shell.session_drawer.collapsed
        resize(390)
        assert controller.handle_key("k", ctrl=True)
        assert shell.session_drawer.show_search_input
        assert not shell.state.sidebar_collapsed
        resize(380)
        assert not shell.session_drawer.collapsed
        assert controller.handle_key("Escape")
        assert shell.session_drawer.collapsed
        shell.toggle_sidebar()
        controller.navigate("plugins")
        assert shell.session_drawer.collapsed
        shell.toggle_sidebar()
        shell.session_drawer.create_new()
        assert shell.session_drawer.collapsed
        assert shell.shell_view == "conversation"
        shell.toggle_sidebar()
        controller.select_session("s-1")
        assert shell.session_drawer.collapsed
        assert controller.handle_key("p", ctrl=True)
        assert shell.inspector_drawer.visible and shell.state.inspector_open
        assert shell.inspector_drawer.active_tab == "files"
        assert controller.handle_key("`", ctrl=True)
        assert shell.state.inspector_open
        assert controller.handle_key("Escape")
        assert not shell.inspector_drawer.visible
        assert not controller.handle_key("Escape")
        resize(1280)
        assert not shell.state.sidebar_collapsed
        assert controller.handle_key("k", ctrl=True)
        shell.toggle_sidebar()
        resize(390)
        resize(1280)
        assert shell.state.sidebar_collapsed


async def test_frameless_window_actions(
    gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    import magiplace.shell_layout as shell_layout

    await gui.open("/visual-parity-probe")
    actions = []
    handlers = {}
    registered = []

    def record_on(_native, event_type, handler) -> None:
        registered.append(event_type)
        handlers[event_type] = handler

    window = SimpleNamespace(
        minimize=lambda: actions.append("minimize"),
        maximize=lambda: actions.append("maximize"),
        restore=lambda: actions.append("restore"),
        destroy=lambda: actions.append("destroy"),
    )
    with gui, monkeypatch.context() as patch:
        patch.setattr(shell_layout, "_window_maximized", False)
        patch.setattr(shell_layout, "_window_events_installed", False)
        patch.setattr(shell_layout, "_window_updaters", {})
        patch.setattr(type(app.native), "on", record_on)
        patch.setattr(app.native, "main_window", None)
        shell_layout.render_window_controls()
        assert not any(
            "mp-titlebar" in el.classes for el in gui.client.elements.values()
        )
        patch.setattr(app.native, "main_window", window)
        shell_layout.render_window_controls()
        assert registered == ["maximized", "restored"]
        shell_layout._install_window_state_events()
        assert registered == ["maximized", "restored"]
        controls = [
            el for el in gui.client.elements.values() if "mp-titlebar" in el.classes
        ]
        assert len(controls) == 1
        buttons = [el for el in controls[0] if isinstance(el, ui.button)]
        minimize, resize, close = buttons
        assert minimize.props["aria-label"] == "Minimize"
        assert resize.props["aria-label"] == "Maximize"
        assert close.props["aria-label"] == "Close window"
        gui.find(kind=ui.button, content=minimize.text).click()
        gui.find(kind=ui.button, content=resize.text).click()
        assert actions == ["minimize", "maximize"]
        assert resize.props["aria-label"] == "Restore"
        assert resize.text == "❐"
        handlers["restored"]()
        assert resize.props["aria-label"] == "Maximize"
        assert resize.text == "□"
        handlers["maximized"]()
        assert resize.props["aria-label"] == "Restore"
        assert resize.text == "❐"
        gui.find(kind=ui.button, content=resize.text).click()
        assert actions == ["minimize", "maximize", "restore"]
        assert resize.props["aria-label"] == "Maximize"
        assert resize.text == "□"
        gui.find(kind=ui.button, content=close.text).click()
        for handler in list(gui.client.delete_handlers):
            handler()
        assert shell_layout._window_updaters == {}
    assert actions == ["minimize", "maximize", "restore", "destroy"]


async def test_new_session_reuses_only_an_untouched_draft(gui: User) -> None:
    await gui.open("/visual-parity-probe")
    with gui:
        controller = _controller(_Transport())
        drawer = controller.app.session_drawer
        controller.navigate("plugins")
        drawer.create_new()
        drawer.create_new()
        assert controller.app.shell_view == "conversation"
        assert len(controller.state.sessions) == 1
        assert controller.session_id == "s-1"
        assert controller.state.sessions[0].workspace == drawer.active_workspace
        controller._on_draft_change("s-1", "Do not lose this")
        drawer.create_new()
        assert len(controller.state.sessions) == 2
        assert controller.composer_drafts["s-1"] == "Do not lose this"
        assert len({s.workspace for s in controller.state.sessions}) == 1
        drawer.create_new("/other-workspace")
        assert len(controller.state.sessions) == 3
        assert controller.state.sessions[0].workspace == "/other-workspace"
        controller.state.add_turn("First prompt")
        drawer.create_new()
        assert len(controller.state.sessions) == 4


async def test_host_titles_update_the_header_and_drawer_without_creating_turns(
    gui: User,
) -> None:
    from types import SimpleNamespace

    await gui.open("/visual-parity-probe")
    with gui:
        controller = _controller(_Transport())
        for seq, title in enumerate(("First title", "Renamed project", None)):
            controller.projector.feed(
                SimpleNamespace(type="session/title", payload={"title": title}, seq=seq)
            )
            controller.ingest_new_events()
        assert controller.app.title_label.text == "Renamed project"
        assert "Renamed project" in _label_texts(controller.app.session_drawer)
        assert not controller.state.sessions[0].turns
        controller.state.active_session_id = "gone"
        controller.projector.feed(
            SimpleNamespace(type="session/title", payload={"title": "Late"}, seq=4)
        )
        controller.ingest_new_events()
        assert controller.state.sessions[0].title == "Renamed project"


async def test_ordered_work_rows_and_independent_results(gui: User) -> None:
    from types import SimpleNamespace

    await gui.open("/visual-parity-probe")
    with gui:
        ctrl = _controller(_Transport())

        def emit(kind: str, **payload: Any) -> None:
            seq = len(ctrl.projector.events) + 1
            ctrl.projector.feed(
                SimpleNamespace(type=kind, payload=payload, seq=seq, time=100 + seq)
            )
            ctrl.ingest_new_events()

        emit("turn/start", turn=1)
        emit("user/message", content=[{"type": "text", "text": "Review"}])
        emit(
            "assistant/message",
            message={
                "content": [
                    {
                        "type": "reasoning",
                        "text": "<signature>opaque</signature>\n**Check**\n\nFirst",
                    },
                    {"type": "text", "text": "Checking."},
                    {"type": "text", "text": ""},
                    {"type": "tool-call"},
                ]
            },
        )
        emit("tool/call", callId="a", name="read", arguments='{"path":"notes.md"}')
        emit(
            "tool/call",
            callId="b",
            name="bash",
            arguments='{"command":"pwd"}',
            toolUseReason="  Locate the workspace.  ",
        )
        turn = ctrl.state.get_active_turn()
        assert turn and turn.tool_calls[0].args == {"path": "notes.md"}
        assert turn.reasoning == ["**Check**\n\nFirst"]
        assert turn.assistant_text == ""
        group = ctrl.app.timeline._work_accordions[turn.turn_id]
        assert group.value
        emit(
            "tool/result",
            message={"toolCallId": "b", "isError": True, "content": "denied"},
        )
        emit("tool/result", message={"toolCallId": "a", "content": "notes"})
        emit(
            "assistant/message",
            message={
                "content": [
                    {"type": "reasoning", "text": "Review"},
                    {"type": "text", "text": "Done."},
                ]
            },
        )
        emit("turn/end", reason={"kind": "completed"})
        assert turn.assistant_text == "Done."
        assert not group.value and group.text.startswith("Worked for ")
        rows = [r for r in group.descendants() if isinstance(r, ui.expansion)]
        assert [r.text for r in rows] == ["Thinking", "read", "Run command", "Thinking"]
        # The empty text block in the tool-call message creates no progress row.
        progress = [
            el
            for el in group.descendants()
            if isinstance(el, ui.markdown) and "mp-progress" in el.classes
        ]
        assert len(progress) == 1
        assert "notes" in _label_texts(rows[1]) and "denied" in _label_texts(rows[2])
        assert "Failed" in _label_texts(rows[2])
        assert "Locate the workspace." in _label_texts(rows[2])
        assert "Locate the workspace." not in _label_texts(rows[1])
        assert "pwd · Locate the workspace." in _label_texts(rows[2])
        assert turn.tool_calls[1].name == "bash"
        assert "Check" in _label_texts(rows[0])
        assert not any(row.value for row in rows)


@pytest.mark.parametrize(
    ("outcome", "label", "opened"),
    [
        ("aborted", "Stopped", True),
        ("error", "Failed", True),
        ("completed", "Worked", False),
    ],
)
async def test_work_without_timestamps_and_unfinished_tools(
    gui: User, outcome: str, label: str, opened: bool
) -> None:
    from types import SimpleNamespace

    await gui.open("/visual-parity-probe")
    with gui:
        ctrl = _controller(_Transport())
        for seq, (kind, payload) in enumerate(
            [
                ("turn/start", {"turn": 1}),
                (
                    "assistant/message",
                    {
                        "message": {
                            "content": [
                                {"type": "reasoning", "text": "<signature>opaque"}
                            ]
                        }
                    },
                ),
                (
                    "tool/call",
                    {"callId": "unfinished", "name": "custom", "arguments": "broken {"},
                ),
                (
                    "tool/result",
                    {"message": {"toolCallId": "unmatched", "content": []}},
                ),
                ("turn/end", {"reason": {"kind": outcome}}),
            ]
        ):
            ctrl.projector.feed(SimpleNamespace(type=kind, payload=payload, seq=seq))
        ctrl.ingest_new_events()
        turn = ctrl.state.get_active_turn()
        assert turn and not turn.reasoning
        group = ctrl.app.timeline._work_accordions[turn.turn_id]
        assert group.text == label and group.value is opened
        assert "Stopped" in _label_texts(group)
        assert turn.tool_calls[0].args == {"input": "broken {"}


async def test_cancelling_a_live_tool_is_not_a_failure(gui: User) -> None:
    from types import SimpleNamespace

    await gui.open("/visual-parity-probe")
    with gui:
        ctrl = _controller(_Transport())
        for seq, (kind, payload) in enumerate(
            [
                ("turn/start", {"turn": 1}),
                ("user/message", {"content": [{"type": "text", "text": "Check"}]}),
                ("tool/call", {"name": "read", "callId": "r", "arguments": "{}"}),
                (
                    "tool/result",
                    {
                        "error": {"name": "AbortError", "code": "ABORTED"},
                        "message": {
                            "toolCallId": "r",
                            "isError": True,
                            "content": "cancelled",
                        },
                    },
                ),
            ]
        ):
            ctrl.projector.feed(SimpleNamespace(type=kind, payload=payload, seq=seq))
        ctrl.ingest_new_events()
        turn = ctrl.state.get_active_turn()
        assert turn
        group = ctrl.app.timeline._work_accordions[turn.turn_id]
        assert "Stopped" in _label_texts(group)
        assert "Failed" not in _label_texts(group)
        assert ctrl.app.status_badge.text == "Active"
        assert not ctrl.app.timeline._assistant_bubbles[turn.turn_id].visible
        ctrl.projector.feed(
            SimpleNamespace(
                type="turn/end", payload={"reason": {"kind": "aborted"}}, seq=5
            )
        )
        ctrl.ingest_new_events()
        assert ctrl.app.status_badge.text == "Idle"


async def test_duplicate_tool_call_stops_the_replaced_row(gui: User) -> None:
    from types import SimpleNamespace

    await gui.open("/visual-parity-probe")
    with gui:
        ctrl = _controller(_Transport())
        for seq, (kind, payload) in enumerate(
            [
                ("turn/start", {"turn": 1}),
                ("user/message", {"content": [{"type": "text", "text": "Check"}]}),
                ("tool/call", {"name": "read", "callId": "dup", "arguments": "{}"}),
                ("tool/call", {"name": "read", "callId": "dup", "arguments": "{}"}),
                (
                    "tool/result",
                    {"message": {"toolCallId": "dup", "content": "done"}},
                ),
            ]
        ):
            ctrl.projector.feed(SimpleNamespace(type=kind, payload=payload, seq=seq))
        ctrl.ingest_new_events()
        turn = ctrl.state.get_active_turn()
        assert turn
        group = ctrl.app.timeline._work_accordions[turn.turn_id]
        rows = [r for r in group.descendants() if isinstance(r, ui.expansion)]
        assert [r.text for r in rows] == ["read", "read"]
        assert "Stopped" in _label_texts(rows[0])
        assert "Completed" in _label_texts(rows[1])


async def test_center_width_handles_mount_in_the_conversation_body(
    gui: User,
) -> None:
    """Both width handles ride the conversation body with stable side hooks."""
    await gui.open("/visual-parity-probe")
    with gui:
        controller = _controller(_Transport())
        handles = [
            el
            for el in controller.app.conversation_body.descendants()
            if "mp-width-handle" in el.classes
        ]
        assert [h.props.get("data-side") for h in handles] == ["left", "right"]
        assert all(h.props.get("aria-hidden") == "true" for h in handles)


async def test_sidebar_handle_and_phone_dialog_semantics(gui: User) -> None:
    """The sidebar drag handle mounts once; phone mode turns the drawer modal."""
    from types import SimpleNamespace

    await gui.open("/visual-parity-probe")
    with gui:
        controller = _controller(_Transport())
        shell = controller.app
        handles = [
            el for el in shell.descendants() if "mp-sidebar-handle" in el.classes
        ]
        assert len(handles) == 1
        assert handles[0].props.get("aria-hidden") == "true"
        drawer = shell.session_drawer
        assert drawer.props.get("role") == "navigation"

        observer = next(el for el in shell if el.tag == "q-resize-observer")
        handler = next(iter(observer._event_listeners.values())).handler
        handler(SimpleNamespace(args={"width": 390}))
        assert drawer.collapsed
        shell.toggle_sidebar()
        assert drawer.props.get("role") == "dialog"
        assert drawer.props.get("aria-modal") == "true"
        shell.toggle_sidebar()
        assert drawer.props.get("role") == "navigation"
        assert drawer.props.get("aria-modal") is None


async def test_inspector_handle_and_per_session_tab_memory(
    gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tools handle mounts once; inspector tab memory follows the session."""
    await gui.open("/visual-parity-probe")
    with gui:
        controller = _controller(_Transport())
        handles = [
            el for el in controller.app.descendants() if "mp-tools-handle" in el.classes
        ]
        assert len(handles) == 1
        drawer = controller.app.inspector_drawer
        # Host-stable hooks for the inspector header controls, independent of
        # how many tab buttons the component version renders.
        assert (
            drawer.expand_btn.props.get("aria-label") == "Toggle fullscreen inspector"
        )
        close_buttons = [
            el
            for el in drawer.descendants()
            if el.__class__.__name__ == "Button" and el._props.get("icon") == "close"  # noqa: SLF001
        ]
        assert close_buttons
        assert close_buttons[0].props.get("aria-label") == "Close inspector"
        drawer.set_tab("files")
        assert controller._inspector_tabs["s-1"] == "files"
        # Guide-card jumps go through the same recording wrapper.
        drawer.diff_view.on_open_tab("changes")  # type: ignore[misc]
        assert controller._inspector_tabs["s-1"] == "changes"
        controller.select_session("s-2")
        await asyncio.sleep(0.6)
        assert drawer.active_tab == "changes"
        drawer.set_tab("jobs")
        controller.select_session("s-1")
        await asyncio.sleep(0.6)
        assert drawer.active_tab == "changes"
        assert controller._inspector_tabs == {"s-1": "changes", "s-2": "jobs"}
        # A capability-disabled saved tab does not restore (no blank body);
        # enabling the capability restores it again.
        controller._inspector_tabs["s-1"] = "browser"
        controller._restore_inspector_tab()
        assert drawer.active_tab == "changes"
        drawer.capabilities.browser = True
        controller._restore_inspector_tab()
        assert drawer.active_tab == "browser"
        drawer.capabilities.browser = False
        controller._inspector_tabs["s-1"] = "changes"
        # Fetch failure / first-page failure still restore the session tab.
        controller.session_id = "s-2"
        controller._inspector_tabs["s-2"] = "files"

        async def _boom(_session_id: str) -> None:
            raise RuntimeError("host down")

        monkeypatch.setattr(controller, "_fetch_history_rows", _boom)
        await controller._replay_history()
        assert drawer.active_tab == "files"

        async def _none(_session_id: str) -> None:
            return None

        monkeypatch.setattr(controller, "_fetch_history_rows", _none)
        drawer.set_tab("jobs")
        controller.session_id = "s-1"
        await controller._replay_history()
        assert drawer.active_tab == "changes"


async def test_transient_frames_are_session_scoped_and_never_replayed(
    gui: User,
) -> None:
    from types import SimpleNamespace

    from magiplace.contract import InProcessTransport
    from magiplace.events import SessionEventFeed

    class Dispatch:
        rows: list[dict[str, Any]] = []

        async def call(self, method: str, params: dict[str, Any]) -> Any:
            assert method == "session/events"
            return {"events": self.rows}

    dispatch = Dispatch()
    transport = InProcessTransport(dispatch)
    contract = HostContract(transport)
    owner = Principal("owner")
    feed = SessionEventFeed(contract, owner, "s-1")
    agent = SimpleNamespace(session=SimpleNamespace(id="s-1"))

    def frame(kind: str, attempt: str = "a", **chunk: Any) -> None:
        transport.observe_stream(
            {
                "agent": agent,
                "frame": {"type": kind, "attemptId": attempt, "chunk": chunk},
            }
        )

    frame("chunk", type="text-delta", index=1, text="before start")
    frame("start")
    frame("chunk", type="reasoning-delta", index=0, text="<signature>opaque")
    await feed.poll()
    assert not feed.preview
    frame("chunk", type="reasoning-delta", index=0, text="</signature>Check")
    frame("chunk", type="text-delta", index=1, text="**Draft")
    frame("chunk", type="tool-call-delta", id="test", index=2, argumentsDelta="private")
    frame("end", "stale")
    for principal, sid in [(Principal("guest"), "s-1"), (owner, "s-2")]:
        assert "preview" not in await contract.invoke(
            principal, "session.events", {"sessionId": sid}
        )
    await feed.poll()
    assert [e.payload["delta"] for e in feed.preview] == ["Check", "**Draft"]
    assert not feed.projector.events and not feed.seen

    await gui.open("/visual-parity-probe")
    with gui:
        ctrl = _controller(_Transport())
        ctrl.event_feed = feed
        ctrl.projector = feed.projector
        dispatch.rows = [
            {"type": "turn/start", "seq": 1, "payload": {"turn": 1}},
            {
                "type": "user/message",
                "seq": 2,
                "payload": {"content": [{"type": "text", "text": "Review"}]},
            },
        ]
        await ctrl.poll_live()
        thought = ctrl.activity.thought
        answer = ctrl.activity.answer
        assert thought and thought.body.content == "Check"
        assert answer and answer.content == "**Draft**"
        thought.row.open()
        frame("chunk", type="reasoning-delta", index=0, text=" file")
        frame("chunk", type="text-delta", index=1, text=" reply")
        await ctrl.poll_live()
        assert thought.row.value and thought.body.content == "Check file"
        assert answer.content == "**Draft reply**"
        turn = ctrl.state.get_active_turn()
        assert turn and turn.assistant_text == "" and turn.reasoning == []
        frame("end")
        turn.is_deliberating = True
        dispatch.rows.append({"seq": 3, "type": "assistant/attempt", "payload": {}})
        await ctrl.poll_live()
        assert thought.row.is_deleted and answer.is_deleted
        assert ctrl.activity.group and not ctrl.activity.group.visible
        # Abandoning the preview answer restores the running tail.
        assert ctrl.app.timeline.running_tail is not None

        frame("start", "text-only")
        frame("chunk", "text-only", type="text-delta", index=0, text="**Ready** now")
        await ctrl.poll_live()
        assert ctrl.activity.answer and ctrl.activity.answer.content == "**Ready** now"
        frame("end", "text-only")
        turn.is_deliberating = False
        await ctrl.poll_live()
        assert ctrl.activity.answer is None
        assert not turn.assistant_text

        frame("start", "b")
        frame("chunk", "b", type="reasoning-delta", index=0, text="Second")
        await ctrl.poll_live()
        second = ctrl.activity.thought
        assert second
        second.row.open()
        frame("end", "b")
        dispatch.rows.append(
            {
                "seq": 4,
                "type": "assistant/message",
                "payload": {
                    "message": {
                        "content": [
                            {"type": "reasoning", "text": "Second check"},
                            {"type": "text", "text": "Final"},
                        ]
                    }
                },
            }
        )
        await ctrl.poll_live()
        assert second.row.value and not second.row.is_deleted
        assert second.body.content == "Second check"
        assert turn.assistant_text == "Final" and turn.reasoning == ["Second check"]
        assert not feed.preview

        frame("start", "c")
        frame("chunk", "c", type="reasoning-delta", index=0, text="Pending")
        await ctrl.poll_live()
        feed.switch_session("s-2")
        ctrl.activity.reset()
        assert not feed.preview and ctrl.activity.thought is None
        assert not second.row.is_deleted
