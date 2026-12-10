"""Host seam probes: Copy-as-Markdown, Open-in wiring, preset revert re-sync."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

import magiplace.shell_controller as shell_controller_module
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.shell_controller import ShellController, build_session_markdown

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

HISTORY_ROWS = [
    {
        "seq": 1,
        "type": "user/message",
        # Real wire shape: the payload IS the message (magimoire surface).
        "payload": {
            "role": "user",
            "content": [{"type": "text", "text": "hello there"}],
            "source": {"kind": "user"},
        },
    },
    {
        "seq": 15,
        "type": "user/message",
        "payload": {
            "role": "user",
            "content": [{"type": "text", "text": "injected runtime context"}],
            "source": {"kind": "runtime-context"},
        },
    },
    {
        "seq": 2,
        "type": "assistant/message",
        "payload": {
            "message": {
                "content": [
                    {"type": "reasoning", "text": "thinking aloud"},
                    {"type": "text", "text": "Hi! All good."},
                ]
            }
        },
    },
    {
        "seq": 3,
        "type": "tool/call",
        "payload": {"callId": "c1", "name": "bash", "arguments": {"command": "ls"}},
    },
    {"seq": 4, "type": "turn/end", "payload": {}},
]

PRESETS = [
    {"id": "standard", "name": "Standard mode", "description": "Balanced"},
    {"id": "minimal", "name": "Minimal mode", "description": "Lightweight"},
]


class _Transport:
    def __init__(
        self,
        *,
        select_error: str | None = None,
        history_error: bool = False,
        history_result: dict[str, Any] | None = None,
        open_in_error: bool = False,
        open_in_apps_result: dict[str, Any] | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.select_error = select_error
        self.history_error = history_error
        self.history_result = history_result
        self.open_in_error = open_in_error
        self.open_in_apps_result = open_in_apps_result

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        clean = {k: v for k, v in params.items() if k != "principal"}
        self.calls.append((method, clean))
        if method == "agentPreset/select" and self.select_error is not None:
            raise RuntimeError(self.select_error)
        if method == "agentPreset/catalog":
            return {"presets": PRESETS, "default": "standard"}
        if method == "agentPreset/select":
            return {"sessionId": clean["sessionId"], "preset": clean["presetId"]}
        if method == "session/history":
            if self.history_error:
                raise RuntimeError("history unavailable")
            if self.history_result is not None:
                return self.history_result
            return {"sessionId": clean["sessionId"], "events": HISTORY_ROWS}
        if method == "openIn/apps":
            if self.open_in_error:
                raise RuntimeError("openIn unavailable")
            if self.open_in_apps_result is not None:
                return self.open_in_apps_result
            return {
                "sessionId": clean["sessionId"],
                "directory": "/tmp/ws",
                "apps": [{"id": "vscode", "label": "VS Code"}],
            }
        if method == "openIn/launch":
            if self.open_in_error:
                raise RuntimeError("launch failed")
            return {
                "sessionId": clean["sessionId"],
                "appId": clean["appId"],
                "directory": "/tmp/ws",
                "pid": 4242,
            }
        return {"ok": True}


@pytest.fixture
async def gui() -> AsyncIterator[User]:
    @ui.page("/host-seams-probe")
    def _probe_page() -> None:
        ui.label("host-seams-probe")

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


def test_build_session_markdown_shape() -> None:
    markdown = build_session_markdown(HISTORY_ROWS, "My Session")
    assert markdown.startswith("# My Session")
    assert "> hello there" in markdown
    assert "injected runtime context" not in markdown
    assert "Hi! All good." in markdown
    assert "thinking aloud" not in markdown
    assert "bash" in markdown


def test_build_session_markdown_malformed_rows() -> None:
    rows: list[Any] = [
        None,
        "junk",
        {"type": "user/message"},
        {"type": "user/message", "payload": {"text": "plain fallback"}},
        {"type": "user/message", "payload": {"text": 5}},
        {
            "type": "user/message",
            "payload": {
                "message": {
                    "content": [{"type": "text", "text": "line one\n\nline three"}]
                }
            },
        },
        {"type": "user/message", "payload": {"message": {"content": "nope"}}},
        {
            "type": "assistant/message",
            "payload": {
                "message": {
                    "content": [
                        123,
                        {"type": "text", "text": ""},
                        {"type": "text", "text": 5},
                        {"type": "text", "text": "real answer"},
                    ]
                }
            },
        },
        {
            "type": "assistant/message",
            "payload": {
                "message": {"content": [{"type": "reasoning", "text": "only thinking"}]}
            },
        },
        {"type": "tool/call", "payload": None},
        {"type": "tool/call", "payload": {}},
        {"type": "mystery/event", "payload": {"text": "ignored"}},
    ]
    markdown = build_session_markdown(rows, "T")
    assert markdown.startswith("# T")
    assert "> plain fallback" in markdown
    assert "> line one\n>\n> line three" in markdown
    assert "real answer" in markdown
    assert "only thinking" not in markdown
    assert "- Tool: unknown" in markdown
    assert "ignored" not in markdown
    assert build_session_markdown(None, "T") == "# T\n"


async def test_copy_session_markdown_writes_clipboard(
    gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    await gui.open("/host-seams-probe")
    captured: list[str] = []
    monkeypatch.setattr(shell_controller_module.ui, "run_javascript", captured.append)
    transport = _Transport()
    with gui:
        controller = _controller(transport)
        active = controller.state.get_active_session()
        assert active is not None
        active.title = "My Session"
        controller.copy_session_markdown()
    await asyncio.sleep(0.8)
    assert ("session/history", {"sessionId": "s-1", "limit": 1000}) in transport.calls
    assert captured
    assert "# My Session" in captured[-1]
    assert "> hello there" in captured[-1]


async def test_open_in_apps_load_and_launch(gui: User) -> None:
    await gui.open("/host-seams-probe")
    transport = _Transport()
    with gui:
        controller = _controller(transport)
        await controller._load_open_in_apps()
        assert controller.app.open_in_apps == [{"id": "vscode", "label": "VS Code"}]
        controller.open_in_app("vscode")
    await asyncio.sleep(0.8)
    assert (
        "openIn/launch",
        {"sessionId": "s-1", "appId": "vscode"},
    ) in transport.calls


async def test_copy_failure_and_open_in_failure_paths(
    gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    await gui.open("/host-seams-probe")
    captured: list[str] = []
    monkeypatch.setattr(shell_controller_module.ui, "run_javascript", captured.append)
    transport = _Transport(history_error=True, open_in_error=True)
    with gui:
        controller = _controller(transport)
        controller.copy_session_markdown()
        await controller._load_open_in_apps()
        assert controller.app.open_in_apps == []
        controller.open_in_app("vscode")
    await asyncio.sleep(0.8)
    # History failure: no clipboard write (other JS, e.g. theming, may run).
    assert not any("clipboard" in js for js in captured)


async def test_open_in_apps_missing_key_clears(gui: User) -> None:
    await gui.open("/host-seams-probe")
    transport = _Transport(open_in_apps_result={"sessionId": "s-1", "directory": None})
    with gui:
        controller = _controller(transport)
        controller.app.open_in_apps = [{"id": "stale", "label": "Stale"}]
        await controller._load_open_in_apps()
        assert controller.app.open_in_apps == []


async def test_open_in_apps_filters_non_dict_entries(gui: User) -> None:
    await gui.open("/host-seams-probe")
    transport = _Transport(
        open_in_apps_result={
            "sessionId": "s-1",
            "directory": "/tmp/ws",
            "apps": [{"id": "vscode", "label": "VS Code"}, "junk", 42],
        }
    )
    with gui:
        controller = _controller(transport)
        await controller._load_open_in_apps()
        assert controller.app.open_in_apps == [{"id": "vscode", "label": "VS Code"}]


async def test_copy_malformed_history_writes_nothing(
    gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    await gui.open("/host-seams-probe")
    captured: list[str] = []
    monkeypatch.setattr(shell_controller_module.ui, "run_javascript", captured.append)
    transport = _Transport(history_result={"sessionId": "s-1"})
    with gui:
        controller = _controller(transport)
        controller.copy_session_markdown()
    await asyncio.sleep(0.8)
    assert not any("clipboard" in js for js in captured)


async def test_preset_revert_resyncs_seat(gui: User) -> None:
    """Host failure reverts state/composer AND the hero seat together."""
    await gui.open("/host-seams-probe")
    transport = _Transport(select_error="boom")
    with gui:
        controller = _controller(transport)
        controller.agent_presets = PRESETS
        controller.app.set_agent_presets(PRESETS, current="standard")
        controller.select_preset("minimal")
        # Optimistic seat staging happened synchronously.
        assert controller.app.timeline.agent_preset == "minimal"
    await asyncio.sleep(2.0)
    assert controller.state.agent_preset == "standard"
    assert controller.app.composer.agent_preset == "standard"
    assert controller.app.timeline.agent_preset == "standard"
