"""Permission preset wiring probes (PARITY row 163).

The composer's permission dropdown renders the host catalog
(`permission/catalog`) and selections settle through `permission/set`
with the verified owner principal; failures revert the local selection.
"""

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

HOST_OPTIONS = [
    {
        "value": "workspace-write",
        "name": "workspace-write",
        "description": "Write inside the workspace.",
    },
    {
        "value": "danger-full-access",
        "name": "danger-full-access",
        "description": "Full file access.",
    },
]


class _PermissionTransport:
    """Serves the permission/* contract surface."""

    def __init__(self, *, fail_on: set[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_on = fail_on or set()
        self.fail_preset: str | None = None
        self.current: str | None = "workspace-write"
        self.options: list[dict[str, Any]] | None = HOST_OPTIONS
        self.omit_current = False

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method in self.fail_on:
            raise RuntimeError(f"boom:{method}")
        if method == "permission/set" and params.get("preset") == self.fail_preset:
            raise RuntimeError(f"boom:preset:{params.get('preset')}")
        if method == "permission/catalog":
            body: dict[str, Any] = {
                "options": self.options,
                "defaultOptions": self.options,
                "defaultPreset": "workspace-write",
            }
            if not self.omit_current:
                body["current"] = self.current
            return body
        if method == "permission/set":
            self.current = str(params["preset"])
            return {"currentValue": self.current}
        if method == "interactions/list":
            return {"approvals": [], "questions": []}
        return {"ok": True}


@pytest.fixture
async def permission_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean probe route."""

    @ui.page("/permission-probe")
    def _probe_page() -> None:
        ui.label("permission-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _calls(transport: _PermissionTransport, method: str) -> list[dict[str, Any]]:
    return [params for name, params in transport.calls if name == method]


async def test_permission_catalog_loads_on_startup(permission_gui: User) -> None:
    """The composer dropdown renders host options and the session's current."""
    await permission_gui.open("/permission-probe")
    transport = _PermissionTransport()
    with permission_gui:
        controller = ShellController(
            HostContract(transport),
            Principal("owner", "probe"),
            session_id="s-1",
            projector=EventProjector(),
        )
        await controller._hydrate_startup()
        assert controller.permission_options == HOST_OPTIONS
        assert controller.state.permission_preset == "workspace-write"
        composer = controller.app.composer
        assert composer._permission_options == HOST_OPTIONS
        # The button label follows the host vocabulary, rendered as its
        # display name rather than the raw wire value.
        assert composer.perm_btn.text == "Workspace Write"

        # A failing catalog leaves the composer's built-in defaults alone.
        failing = _PermissionTransport(fail_on={"permission/catalog"})
        controller_fail = ShellController(
            HostContract(failing),
            Principal("owner", "probe"),
            session_id="s-2",
            projector=EventProjector(),
        )
        await controller_fail._hydrate_startup()
        assert controller_fail.permission_options is None
        assert controller_fail.app.composer._permission_options[0]["value"] == "auto"

        # An empty catalog and a missing current selection are both no-ops.
        empty = _PermissionTransport()
        empty.options: list[dict[str, Any]] | None = []
        controller_empty = ShellController(
            HostContract(empty),
            Principal("owner", "probe"),
            session_id="s-3",
            projector=EventProjector(),
        )
        await controller_empty._hydrate_startup()
        assert controller_empty.permission_options is None

        no_current = _PermissionTransport()
        controller_nc = ShellController(
            HostContract(no_current),
            Principal("owner", "probe"),
            session_id="s-4",
            projector=EventProjector(),
        )
        no_current.omit_current = True
        preset_before = controller_nc.state.permission_preset
        await controller_nc._hydrate_startup()
        assert controller_nc.permission_options == HOST_OPTIONS
        # Without a host current selection the state default stays untouched.
        assert controller_nc.state.permission_preset == preset_before


async def test_permission_set_round_trip(permission_gui: User) -> None:
    """Selections settle through permission/set; failures revert locally."""
    await permission_gui.open("/permission-probe")
    transport = _PermissionTransport()
    with permission_gui:
        controller = ShellController(
            HostContract(transport),
            Principal("owner", "probe"),
            session_id="s-1",
            projector=EventProjector(),
        )
        controller.set_permission("danger-full-access")
        assert controller.state.permission_preset == "danger-full-access"
    await asyncio.sleep(0.2)
    # The host confirmed the first selection.
    assert controller.state.permission_preset == "danger-full-access"

    transport.fail_on.add("permission/set")
    with permission_gui:
        controller.set_permission("workspace-write")
        # Optimistic local update before the host round-trip.
        assert controller.state.permission_preset == "workspace-write"
    await asyncio.sleep(0.2)
    # A failed settlement reverts the local selection to the last confirmed.
    assert controller.state.permission_preset == "danger-full-access"
    sets = _calls(transport, "permission/set")
    assert sets[0] == {
        "sessionId": "s-1",
        "preset": "danger-full-access",
    }
    assert sets[1] == {"sessionId": "s-1", "preset": "workspace-write"}
    assert len(sets) == 2


async def test_permission_rapid_selection_skips_stale_revert(
    permission_gui: User,
) -> None:
    """A failure for an already-superseded selection does not revert."""
    await permission_gui.open("/permission-probe")
    transport = _PermissionTransport()
    transport.fail_preset = "read-only"
    with permission_gui:
        controller = ShellController(
            HostContract(transport),
            Principal("owner", "probe"),
            session_id="s-1",
            projector=EventProjector(),
        )
        controller.set_permission("read-only")
        controller.set_permission("danger-full-access")
    await asyncio.sleep(0.3)
    # read-only failed while danger-full-access was already selected: the
    # stale revert is skipped and the newer selection stands confirmed.
    assert controller.state.permission_preset == "danger-full-access"
    sets = _calls(transport, "permission/set")
    assert [s["preset"] for s in sets] == ["read-only", "danger-full-access"]
