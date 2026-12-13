"""Host-backed workspace browsing probes (PARITY row 163)."""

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


class _WorkspaceTransport:
    def __init__(self, *, fail: bool = False, malformed: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = fail
        self.malformed = malformed

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if self.fail:
            raise RuntimeError("boom:workspace")
        if self.malformed:
            return "not-a-dict"
        if method == "workspace/list":
            return {
                "path": params["path"],
                "entries": [
                    {"name": "a.py", "type": "file"},
                    "not-a-dict",
                ],
            }
        if method == "workspace/read":
            return {"path": params["path"], "text": "print('hi')\n", "eof": True}
        return {"ok": True}


@pytest.fixture
async def files_gui() -> AsyncIterator[User]:
    @ui.page("/files-probe")
    def _probe_page() -> None:
        ui.label("files-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


async def _wait_until(predicate: Any, timeout: float = 5.0) -> None:
    """Poll *predicate* until true or *timeout* (scheduled tasks are async)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)


def _controller(transport: _WorkspaceTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


async def test_host_file_tree_and_preview(files_gui: User) -> None:
    await files_gui.open("/files-probe")
    transport = _WorkspaceTransport()
    with files_gui:
        controller = _controller(transport)
        tree = controller.app.inspector_drawer.file_tree
        assert tree.host_backed is True
        controller.list_workspace_dir("/ws")
    await _wait_until(lambda: "/ws" in tree.entries)
    assert [row["name"] for row in tree.entries["/ws"]] == ["a.py"]
    assert ("workspace/list", {"path": "/ws"}) in transport.calls

    with files_gui:
        controller.read_workspace_file("/ws/a.py")
    await _wait_until(
        lambda: controller.app.inspector_drawer.diff_view.diff_item is not None
    )
    preview = controller.app.inspector_drawer.diff_view
    assert preview.diff_item is not None
    assert preview.diff_item.new_content == "print('hi')\n"
    assert any(method == "workspace/read" for method, _ in transport.calls)


async def test_host_file_errors_and_malformed_payloads(files_gui: User) -> None:
    await files_gui.open("/files-probe")
    failing = _WorkspaceTransport(fail=True)
    malformed = _WorkspaceTransport(malformed=True)
    with files_gui:
        for transport in (failing, malformed):
            controller = _controller(transport)
            controller.list_workspace_dir("/ws")
            controller.read_workspace_file("/ws/a.py")

    def _all_calls_landed() -> bool:
        return all(
            [name for name, _ in t.calls].count("workspace/list") >= 1
            and [name for name, _ in t.calls].count("workspace/read") >= 1
            for t in (failing, malformed)
        )

    await _wait_until(_all_calls_landed)
    assert [name for name, _ in failing.calls].count("workspace/list") >= 1
    assert [name for name, _ in failing.calls].count("workspace/read") >= 1
    assert [name for name, _ in malformed.calls].count("workspace/list") >= 1
    assert [name for name, _ in malformed.calls].count("workspace/read") >= 1
    with files_gui:
        controller_ok = _controller(_WorkspaceTransport())
        controller_ok.list_workspace_dir("/ws/deep")
        controller_ok.read_workspace_file("/ws/deep/a.py")
    await _wait_until(
        lambda: "/ws/deep" in controller_ok.app.inspector_drawer.file_tree.entries
    )
    assert "/ws/deep" in controller_ok.app.inspector_drawer.file_tree.entries
