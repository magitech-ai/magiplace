"""Host-backed session pin/rename/archive probes (PARITY row 163)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector
from magitech_ui.shell_controller import ShellController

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


class _SessionActionsTransport:
    def __init__(self, *, fail: bool = False, empty: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = fail
        self.empty = empty

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if self.fail:
            raise RuntimeError(f"boom:{method}")
        if self.empty:
            return {}
        if method == "workspace/pinSession":
            return {"pinnedSessionIds": [params["sessionId"]]}
        if method == "session/rename":
            return {
                "sessionId": params["sessionId"],
                "title": params["title"],
                "seq": 4,
            }
        if method == "workspace/archiveSession":
            return {"archivedSessionIds": [params["sessionId"]], "pinnedSessionIds": []}
        return {"ok": True}


class _MalformedActionsTransport:
    """Dict payloads with wrong field types exercise the defensive branches."""

    async def call(self, method: str, params: Any) -> Any:
        if method.endswith("/rename"):
            return {"title": 7}
        return {
            "pinnedSessionIds": "not-a-list",
            "archivedSessionIds": "not-a-list",
        }


class _OtherTypesTransport:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def call(self, method: str, params: Any) -> Any:
        self.calls.append(method)
        if method.endswith("/rename"):
            return {"title": "Renamed"}
        return "not-a-dict"


@pytest.fixture
async def actions_gui() -> AsyncIterator[User]:
    @ui.page("/actions-probe")
    def _probe_page() -> None:
        ui.label("actions-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _calls(transport: _SessionActionsTransport, method: str) -> list[dict[str, Any]]:
    return [params for name, params in transport.calls if name == method]


async def test_contract_maps_session_actions() -> None:
    contract = HostContract(_SessionActionsTransport())
    assert {
        "session.rename",
        "workspace.pinSession",
        "workspace.unpinSession",
        "workspace.archiveSession",
        "workspace.unarchiveSession",
    } <= set(contract.methods)


async def test_pin_rename_archive_round_trip(actions_gui: User) -> None:
    await actions_gui.open("/actions-probe")
    transport = _SessionActionsTransport()
    with actions_gui:
        controller = ShellController(
            HostContract(transport),
            Principal("owner", "probe"),
            session_id="s-1",
            projector=EventProjector(),
        )
        session = controller.state.sessions[0]
        controller.pin_session("s-1")
        controller.rename_session("s-1", "Nightly sweep")
        controller.archive_session("s-1")
        assert session.pinned is False  # optimistic state set by MthApp callbacks
    await asyncio.sleep(0.25)
    assert session.pinned is True
    assert session.title == "Nightly sweep"
    assert session.archived is True
    assert _calls(transport, "workspace/pinSession") == [{"sessionId": "s-1"}]
    assert _calls(transport, "session/rename") == [
        {"sessionId": "s-1", "title": "Nightly sweep"}
    ]
    assert _calls(transport, "workspace/archiveSession") == [{"sessionId": "s-1"}]


async def test_session_actions_failure_paths(actions_gui: User) -> None:
    await actions_gui.open("/actions-probe")
    failing = _SessionActionsTransport(fail=True)
    empty = _SessionActionsTransport(empty=True)
    malformed = _MalformedActionsTransport()
    with actions_gui:
        for transport in (failing, empty, malformed):
            controller = ShellController(
                HostContract(transport),
                Principal("owner", "probe"),
                session_id="s-2",
                projector=EventProjector(),
            )
            controller.pin_session("s-2")
            controller.rename_session("s-2", "Renamed")
            controller.archive_session("s-2")
    await asyncio.sleep(0.25)
    assert len(_calls(failing, "session/rename")) == 1
    assert len(_calls(empty, "workspace/archiveSession")) == 1

    other = _OtherTypesTransport()
    with actions_gui:
        controller = ShellController(
            HostContract(other),
            Principal("owner", "probe"),
            session_id="s-4",
            projector=EventProjector(),
        )
        controller.pin_session("s-4")
        controller.rename_session("foreign-session", "Renamed")
        controller.archive_session("s-4")
    await asyncio.sleep(0.25)
    assert other.calls.count("workspace/pinSession") == 1
    assert other.calls.count("session/rename") == 1
    assert other.calls.count("workspace/archiveSession") == 1


async def test_app_callbacks_delegate_to_host(actions_gui: User) -> None:
    """MthApp's local mutation handlers invoke the host-delegating callbacks."""
    await actions_gui.open("/actions-probe")
    seen: list[str] = []
    with actions_gui:
        app = ShellController(
            HostContract(_SessionActionsTransport()),
            Principal("owner", "probe"),
            session_id="s-3",
            projector=EventProjector(),
        ).app
        app.on_pin_session = lambda sid: seen.append(f"pin:{sid}")
        app.on_rename_session = lambda sid, title: seen.append(f"rename:{sid}:{title}")
        app.on_archive_session = lambda sid: seen.append(f"archive:{sid}")
        app._handle_pin_session("s-3")
        app._handle_rename_session("s-3", "Renamed")
        app._handle_archive_session("s-3")
        # Handlers with callbacks unset are still safe (no-op path).
        app.on_pin_session = None
        app.on_rename_session = None
        app.on_archive_session = None
        app._handle_pin_session("s-3")
        app._handle_rename_session("s-3", "Again")
        app._handle_archive_session("s-3")
    await asyncio.sleep(0.1)
    assert seen == [
        "pin:s-3",
        "rename:s-3:Renamed",
        "archive:s-3",
    ]
