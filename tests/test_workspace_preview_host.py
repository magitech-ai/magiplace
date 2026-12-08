"""Host-backed binary previews and verified directory picking (PARITY row 163)."""

from __future__ import annotations

import asyncio
import time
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
async def preview_gui() -> AsyncIterator[User]:
    @ui.page("/preview-probe")
    def _probe_page() -> None:
        ui.label("preview-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


async def wait_for(
    condition,
    *,
    deadline: float = 5.0,
    poll: float = 0.05,
    msg: str = "",
) -> None:
    """Bounded poll for *condition*; assert showing last state on timeout.

    Replaces fixed ``asyncio.sleep`` waits that gate scheduled controller
    coroutines so they complete deterministically under CI load instead of
    hoping a fixed 50-400 ms is enough. Assertion strength is unchanged; if
    the condition never becomes truthy the test fails with *msg* and the last
    observed value.
    """
    end = time.monotonic() + deadline
    last = None
    while time.monotonic() < end:
        last = condition()
        if last:
            return
        await asyncio.sleep(poll)
    assert last, msg or f"condition not met within {deadline}s; last={last!r}"


class _PreviewTransport:
    def __init__(
        self,
        *,
        binary: Any = None,
        stat: Any = None,
        fail_binary: bool = False,
        fail_stat: bool = False,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.binary = binary
        self.stat = stat
        self.fail_binary = fail_binary
        self.fail_stat = fail_stat

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method == "workspace/readBinary":
            if self.fail_binary:
                raise RuntimeError("boom:binary")
            return self.binary
        if method == "workspace/stat":
            if self.fail_stat:
                raise RuntimeError("boom:stat")
            return self.stat
        return {"ok": True}


def _controller(transport: _PreviewTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


async def test_binary_file_preview_uses_host_read(preview_gui: User) -> None:
    await preview_gui.open("/preview-probe")
    transport = _PreviewTransport(
        binary={"mimeType": "application/pdf", "base64": "JVBERi0=", "bytes": 8}
    )
    with preview_gui:
        controller = _controller(transport)
        controller.read_workspace_file("/ws/report.pdf")
    await asyncio.sleep(0.25)
    assert ("workspace/readBinary", {"path": "/ws/report.pdf"}) in transport.calls
    preview = controller.app.inspector_drawer.diff_view
    assert preview.binary_preview == (
        "/ws/report.pdf",
        "application/pdf",
        "data:application/pdf;base64,JVBERi0=",
    )


async def test_binary_preview_failure_paths_do_not_crash(preview_gui: User) -> None:
    await preview_gui.open("/preview-probe")
    failing = _PreviewTransport(fail_binary=True)
    malformed = _PreviewTransport(binary="not-a-dict")
    wrong_field = _PreviewTransport(binary={"mimeType": "image/png", "base64": 5})
    with preview_gui:
        for transport in (failing, malformed, wrong_field):
            controller = _controller(transport)
            controller.read_workspace_file("/ws/shot.png")
    await asyncio.sleep(0.35)
    assert [name for name, _ in failing.calls].count("workspace/readBinary") >= 1
    assert [name for name, _ in malformed.calls].count("workspace/readBinary") >= 1
    assert [name for name, _ in wrong_field.calls].count("workspace/readBinary") >= 1


async def test_directory_pick_is_verified_then_persisted(preview_gui: User) -> None:
    await preview_gui.open("/preview-probe")
    transport = _PreviewTransport(stat={"exists": True, "type": "directory"})
    with preview_gui:
        controller = _controller(transport)
        controller._handle_workspace_change("/ws/verified")
    await asyncio.sleep(0.3)
    assert ("workspace/stat", {"path": "/ws/verified"}) in transport.calls
    assert any(
        method == "settings/set"
        and params.get("key") == "ui.workspaceRoot"
        and params.get("value") == "/ws/verified"
        for method, params in transport.calls
    )
    assert controller.state.workspace_root == "/ws/verified"


async def test_directory_pick_rejects_unusable_host_answers(preview_gui: User) -> None:
    """Unusable stat answers never persist; every branch executes (no CI timing flake).

    Polls until every scheduled _verify coroutine has reached workspace/stat (and
    therefore executed its exception / not-available branch), instead of hoping a
    fixed sleep is long enough under CI load.
    """
    await preview_gui.open("/preview-probe")
    missing = _PreviewTransport(stat={"exists": False, "type": None})
    wrong_type = _PreviewTransport(stat={"exists": True, "type": "file"})
    malformed = _PreviewTransport(stat="not-a-dict")
    failing = _PreviewTransport(fail_stat=True)
    transports = (missing, wrong_type, malformed, failing)
    with preview_gui:
        for transport in transports:
            controller = _controller(transport)
            controller._handle_workspace_change("/ws/bad")
        await wait_for(
            lambda: all(
                any(name == "workspace/stat" for name, _ in transport.calls)
                for transport in transports
            ),
            msg="all workspace/stat verifications did not run",
        )
    for transport in transports:
        assert not any(
            method == "settings/set" and params.get("key") == "ui.workspaceRoot"
            for method, params in transport.calls
        )
