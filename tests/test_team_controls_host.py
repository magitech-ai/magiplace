"""Host-backed teamwork toggle, subagent and shared-task panels (PARITY row 163)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.shell_controller import ShellController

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
async def team_gui() -> AsyncIterator[User]:
    @ui.page("/team-probe")
    def _probe_page() -> None:
        ui.label("team-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


class _TeamTransport:
    def __init__(
        self,
        *,
        subs: Any = None,
        tasks: Any = None,
        toggle: Any = None,
        fail: bool = False,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.subs = subs
        self.tasks = tasks
        self.toggle = toggle
        self.fail = fail

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if self.fail:
            raise RuntimeError("boom:team")
        if method == "subagent/list":
            return self.subs
        if method == "team/task/list":
            return self.tasks
        if method == "team/setEnabled":
            return self.toggle
        return {"ok": True}


def _controller(transport: _TeamTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


async def test_host_snapshots_populate_the_panels(team_gui: User) -> None:
    await team_gui.open("/team-probe")
    transport = _TeamTransport(
        subs={
            "available": True,
            "subagents": [{"id": "sub-1", "name": "Researcher", "status": "running"}],
        },
        tasks={
            "available": True,
            "tasks": [{"id": "t-1", "subject": "Audit UI", "status": "pending"}],
        },
    )
    with team_gui:
        controller = _controller(transport)
        controller.refresh_agents()
    await asyncio.sleep(0.8)
    assert [row.session_id for row in controller.app.state.subagents] == ["sub-1"]
    assert [row.task_id for row in controller.app.state.shared_tasks] == ["t-1"]
    assert any(method == "subagent/list" for method, _ in transport.calls)
    assert any(method == "team/task/list" for method, _ in transport.calls)


async def test_unavailable_and_malformed_snapshots_are_ignored(team_gui: User) -> None:
    await team_gui.open("/team-probe")
    unavailable = _TeamTransport(
        subs={"available": False}, tasks={"available": False, "tasks": "bad"}
    )
    malformed = _TeamTransport(subs="bad", tasks=None)
    failing = _TeamTransport(fail=True)
    controllers = []
    with team_gui:
        for transport in (unavailable, malformed, failing):
            controller = _controller(transport)
            controllers.append(controller)
            # Prime stale panels so an unguarded "replace" would be observable.
            controller.app.update_subagents([{"id": "stale-sub", "name": "Stale sub"}])
            controller.app.update_shared_tasks(
                [{"id": "stale-task", "subject": "Stale task"}]
            )
            controller.refresh_agents()
    await asyncio.sleep(0.8)
    # Unavailable/malformed host answers must not replace the primed rows.
    assert all(
        [row.session_id for row in c.app.state.subagents] == ["stale-sub"]
        for c in controllers
    )
    assert all(
        [row.task_id for row in c.app.state.shared_tasks] == ["stale-task"]
        for c in controllers
    )
    assert any(method == "subagent/list" for method, _ in failing.calls)


async def test_teamwork_toggle_is_host_settled_and_reverts_on_failure(
    team_gui: User,
) -> None:
    await team_gui.open("/team-probe")
    ok = _TeamTransport(
        subs={"available": True, "subagents": []},
        tasks={"available": True, "tasks": []},
        toggle={"available": True, "enabled": True},
    )
    unavailable = _TeamTransport(toggle={"available": False})
    failing = _TeamTransport(fail=True)
    with team_gui:
        controllers = []
        for transport in (ok, unavailable, failing):
            controller = _controller(transport)
            controllers.append(controller)
            # Start optimistic so a missing revert assignment cannot be silent.
            controller.app.composer.teamwork_enabled = True
            controller.set_teamwork(True)
    await asyncio.sleep(0.8)
    assert controllers[0].app.composer.teamwork_enabled is True
    assert controllers[1].app.composer.teamwork_enabled is False
    assert controllers[2].app.composer.teamwork_enabled is False
    assert ("team/setEnabled", {"sessionId": "s-1", "enabled": True}) in ok.calls
