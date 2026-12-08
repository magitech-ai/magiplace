"""Tests for shell_controller.refresh_changes consuming the workspace.diff host RPC.

The magimoire host (PR #209) registers ``workspace/diff`` returning real git diffs:
{sessionId, root, reason?, truncated?, changes:[{path, added, removed, diff, binary?, untracked?}]}.

These tests exercise the client -> host path with a fake transport and assert the
Inspector diff items carry real diff text + counts, not watcher frames.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

import magiplace.shell_controller as _sc_mod
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.shell_controller import ShellController


class _DiffTransport:
    """Fake transport returning programmable workspace.diff payloads."""

    def __init__(self, payload: Any) -> None:
        self.payload = payload
        self.calls: list[tuple[str, Any]] = []

    async def call(self, method: str, params: object) -> Any:
        self.calls.append((method, params))
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.fixture
async def diff_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean test route."""

    @ui.page("/diff-probe")
    def _probe_page() -> None:
        ui.label("diff-probe")

    # NiceGUI requires ui.run() to have been called before UI elements can be
    # created. Set the run config directly so _startup() does not raise.
    if not app.config.has_run_config:
        app.config.add_run_config(
            reload=False,
            title="Magitech",
            viewport="width=device-width, initial-scale=1",
            favicon=None,
            dark=True,
            language=None,
            binding_refresh_interval=3.0,
            reconnect_timeout=30.0,
            message_history_length=100,
            tailwind=True,
            unocss=None,
            prod_js=False,
            show_welcome_message=False,
            markdown=True,
        )
    async with httpx.ASGITransport(app=app) as transport:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            yield User(client)


@pytest.fixture
def run_schedule(monkeypatch: pytest.MonkeyPatch) -> None:
    """Monkeypatch shell_controller._schedule to run coroutines via asyncio.create_task."""

    def _schedule_direct(coro_fn: Any) -> None:
        asyncio.create_task(coro_fn())

    monkeypatch.setattr(_sc_mod, "_schedule", _schedule_direct)


async def _make_and_capture(
    transport: _DiffTransport,
    diff_gui: User,
    run_schedule: None,
    session_id: str = "s-1",
) -> tuple[ShellController, list[Any]]:
    """Create a ShellController inside the NiceGUI slot context, call refresh_changes,
    and return (controller, captured MthDiffItem list)."""
    captured: list[Any] = []

    await diff_gui.open("/diff-probe")
    with diff_gui:
        contract = HostContract(transport)
        principal = Principal("owner", "pb")
        ctrl = ShellController(
            contract,
            principal,
            session_id=session_id,
            projector=EventProjector(),
        )
        ctrl.state.workspace_root = "/ws"
        ctrl.app.inspector_drawer.update_changes = (
            lambda items: captured.extend(items)  # type: ignore[method-assign]
        )
        ctrl.refresh_changes()
        # _schedule now runs via asyncio.create_task; yield one iteration.
        await asyncio.sleep(0)

    return ctrl, captured


@pytest.mark.asyncio
async def test_refresh_changes_uses_workspace_diff_method(
    diff_gui: User, run_schedule: None
) -> None:
    """refresh_changes invokes workspace.diff (not workspace.changes)."""
    transport = _DiffTransport({"changes": [], "reason": None, "truncated": False})
    _ctrl, _captured = await _make_and_capture(transport, diff_gui, run_schedule)
    # __init__ makes several contract calls; find workspace/diff among them.
    diff_calls = [(m, p) for m, p in transport.calls if m == "workspace/diff"]
    assert len(diff_calls) == 1
    method, params = diff_calls[0]
    assert params["sessionId"] == "s-1"
    assert params["path"] == "/ws"


@pytest.mark.asyncio
async def test_refresh_changes_tracked_diff_with_counts(
    diff_gui: User, run_schedule: None
) -> None:
    """Real tracked-file diff text + added/removed counts flow into items."""
    transport = _DiffTransport(
        {
            "sessionId": "s-1",
            "root": "/ws",
            "reason": None,
            "truncated": False,
            "changes": [
                {
                    "path": "hello.txt",
                    "added": 2,
                    "removed": 1,
                    "diff": (
                        "diff --git a/hello.txt b/hello.txt\n"
                        "--- a/hello.txt\n"
                        "+++ b/hello.txt\n"
                        "@@ -1,3 +1,4 @@\n"
                        " line1\n"
                        "-line2\n"
                        "+line2 MODIFIED\n"
                        " line3\n"
                        "+line4\n"
                    ),
                    "binary": False,
                    "untracked": False,
                }
            ],
        }
    )
    _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)

    assert len(items) == 1
    item = items[0]
    assert item.file_path == "hello.txt"
    assert item.added_lines == 2
    assert item.removed_lines == 1
    assert "line2 MODIFIED" in item.diff_text
    assert "@@" in item.diff_text


@pytest.mark.asyncio
async def test_refresh_changes_binary_file_shows_notice(
    diff_gui: User, run_schedule: None
) -> None:
    """Binary files show a binary notice instead of fake diff text."""
    transport = _DiffTransport(
        {
            "changes": [
                {
                    "path": "image.png",
                    "added": 0,
                    "removed": 0,
                    "diff": "",
                    "binary": True,
                    "untracked": False,
                }
            ],
            "reason": None,
            "truncated": False,
        }
    )
    _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)

    assert len(items) == 1
    item = items[0]
    assert item.file_path == "image.png"
    assert item.added_lines == 0
    assert item.removed_lines == 0
    assert "binary" in item.diff_text.lower()


@pytest.mark.asyncio
async def test_refresh_changes_untracked_file_labelled_new(
    diff_gui: User, run_schedule: None
) -> None:
    """Untracked files are labelled as new-file additions."""
    transport = _DiffTransport(
        {
            "changes": [
                {
                    "path": "newfile.txt",
                    "added": 3,
                    "removed": 0,
                    "diff": "hello content\n",
                    "binary": False,
                    "untracked": True,
                }
            ],
            "reason": None,
            "truncated": False,
        }
    )
    _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)

    assert len(items) == 1
    item = items[0]
    assert item.file_path == "newfile.txt"
    assert item.added_lines == 3
    assert item.removed_lines == 0
    assert "new file mode" in item.diff_text


@pytest.mark.asyncio
async def test_refresh_changes_reason_surfaced(
    diff_gui: User, run_schedule: None
) -> None:
    """A non-None reason (e.g. no git repo) is surfaced, changes empty."""
    transport = _DiffTransport(
        {
            "changes": [],
            "reason": "git unavailable or not a git repository",
            "truncated": False,
        }
    )
    _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)

    assert items == []


@pytest.mark.asyncio
async def test_refresh_changes_truncated_flag(
    diff_gui: User, run_schedule: None
) -> None:
    """truncated=True is surfaced as a warning notice."""
    notified: list[str] = []
    orig_notify = ui.notify

    def capture_notify(msg: str, **kwargs: Any) -> None:
        notified.append(str(msg))

    ui.notify = capture_notify  # type: ignore[method-assign]
    try:
        transport = _DiffTransport({"changes": [], "reason": None, "truncated": True})
        _ctrl, _items = await _make_and_capture(transport, diff_gui, run_schedule)
    finally:
        ui.notify = orig_notify  # type: ignore[method-assign]

    assert any("truncated" in n.lower() for n in notified)


@pytest.mark.asyncio
async def test_refresh_changes_rpc_failure_notifies_no_items(
    diff_gui: User, run_schedule: None
) -> None:
    """RPC failure -> notify error, no fabricated diff items."""
    notified: list[str] = []
    orig_notify = ui.notify

    def capture_notify(msg: str, **kwargs: Any) -> None:
        notified.append(str(msg))

    ui.notify = capture_notify  # type: ignore[method-assign]
    try:
        transport = _DiffTransport(RuntimeError("host down"))
        _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)
    finally:
        ui.notify = orig_notify  # type: ignore[method-assign]

    assert items == []
    assert any("host down" in n for n in notified)


@pytest.mark.asyncio
async def test_refresh_changes_non_dict_result_notifies(
    diff_gui: User, run_schedule: None
) -> None:
    """A non-dict result is treated as an error with no items fabricated."""
    notified: list[str] = []
    orig_notify = ui.notify

    def capture_notify(msg: str, **kwargs: Any) -> None:
        notified.append(str(msg))

    ui.notify = capture_notify  # type: ignore[method-assign]
    try:
        transport = _DiffTransport("not-a-dict")
        _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)
    finally:
        ui.notify = orig_notify  # type: ignore[method-assign]

    assert items == []
    assert any("unexpected response" in n for n in notified)


@pytest.mark.asyncio
async def test_refresh_changes_non_list_rows_skipped(
    diff_gui: User, run_schedule: None
) -> None:
    """A non-list changes value yields no items (line 1167 guard)."""
    transport = _DiffTransport(
        {"changes": "not-a-list", "reason": None, "truncated": False}
    )
    _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)
    assert items == []


@pytest.mark.asyncio
async def test_refresh_changes_non_dict_row_skipped(
    diff_gui: User, run_schedule: None
) -> None:
    """Non-dict rows in changes are skipped (line 1171 guard)."""
    transport = _DiffTransport(
        {
            "changes": [
                "not-a-dict",
                {
                    "path": "ok.txt",
                    "added": 1,
                    "removed": 0,
                    "diff": "+ok\n",
                    "binary": False,
                    "untracked": False,
                },
            ],
            "reason": None,
            "truncated": False,
        }
    )
    _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)
    assert len(items) == 1
    assert items[0].file_path == "ok.txt"


@pytest.mark.asyncio
async def test_refresh_changes_untracked_plain_diff(
    diff_gui: User, run_schedule: None
) -> None:
    """Untracked file whose diff lacks 'diff --git' header gets prefixed (lines 1177-1184)."""
    transport = _DiffTransport(
        {
            "changes": [
                {
                    "path": "plain.txt",
                    "added": 2,
                    "removed": 0,
                    "diff": "line one\nline two\n",
                    "binary": False,
                    "untracked": True,
                }
            ],
            "reason": None,
            "truncated": False,
        }
    )
    _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)
    assert len(items) == 1
    item = items[0]
    assert item.file_path == "plain.txt"
    assert item.added_lines == 2
    assert item.diff_text.startswith("diff --git /dev/null b/plain.txt")
    assert "new file mode 100644" in item.diff_text
    assert "line one" in item.diff_text
    assert "line two" in item.diff_text


@pytest.mark.asyncio
async def test_refresh_changes_untracked_preformatted_diff(
    diff_gui: User, run_schedule: None
) -> None:
    """Untracked file whose diff already starts with 'diff --git' is used as-is (else branch)."""
    transport = _DiffTransport(
        {
            "changes": [
                {
                    "path": "pre.txt",
                    "added": 1,
                    "removed": 0,
                    "diff": (
                        "diff --git /dev/null b/pre.txt\n"
                        "new file mode 100644\n"
                        "+pre content\n"
                    ),
                    "binary": False,
                    "untracked": True,
                }
            ],
            "reason": None,
            "truncated": False,
        }
    )
    _ctrl, items = await _make_and_capture(transport, diff_gui, run_schedule)
    assert len(items) == 1
    item = items[0]
    assert item.file_path == "pre.txt"
    assert item.diff_text.startswith("diff --git /dev/null b/pre.txt")
    assert "+pre content" in item.diff_text


@pytest.mark.asyncio
async def test_fork_session_placeholder_adopts_child(
    diff_gui: User, run_schedule: None
) -> None:
    """fork_session with an active placeholder adopts the child id and clears turns/trajectory.

    Precondition: ``active_session_id != session_id`` so ``placeholder`` is the
    active session (not None). On a successful fork, the placeholder row is
    reused: its id becomes the child id and its turns/trajectory are cleared.
    """
    transport = _DiffTransport({"sessionId": "child-id"})

    await diff_gui.open("/diff-probe")
    with diff_gui:
        contract = HostContract(transport)
        principal = Principal("owner", "pb")
        ctrl = ShellController(
            contract,
            principal,
            session_id="s-controller",
            projector=EventProjector(),
        )
        ctrl.app.inspector_drawer.update_changes = (
            lambda items: None  # type: ignore[method-assign]
        )

        # Create a separate active session so active_session_id != controller
        # session_id, making placeholder non-None.
        placeholder = ctrl.state.create_session(
            title="placeholder", workspace="default"
        )
        assert ctrl.state.active_session_id != ctrl.session_id
        # Seed the placeholder so we can verify it gets cleared.
        ctrl.state.add_turn("hello")
        placeholder.trajectory.append("some-entry")
        assert placeholder.turns
        assert placeholder.trajectory

        ctrl.fork_session("some-id")
        await asyncio.sleep(0)

    # The placeholder session adopted the child id; turns/trajectory cleared.
    assert placeholder.id == "child-id"
    assert placeholder.turns == []
    assert placeholder.trajectory == []
    # Controller switched to the child session.
    assert ctrl.session_id == "child-id"
    assert ctrl.state.active_session_id == "child-id"
    # session.fork was invoked over the transport (mapped to "session/fork").
    assert any(m == "session/fork" for m, _ in transport.calls)


@pytest.mark.asyncio
async def test_refresh_changes_no_workspace_root(
    diff_gui: User, run_schedule: None
) -> None:
    """refresh_changes with empty workspace_root omits the path param (falsy branch)."""
    transport = _DiffTransport({"changes": [], "reason": None, "truncated": False})

    await diff_gui.open("/diff-probe")
    with diff_gui:
        contract = HostContract(transport)
        principal = Principal("owner", "pb")
        ctrl = ShellController(
            contract,
            principal,
            session_id="s-1",
            projector=EventProjector(),
        )
        ctrl.state.workspace_root = ""  # falsy -> no path param sent
        ctrl.app.inspector_drawer.update_changes = (
            lambda items: None  # type: ignore[method-assign]
        )
        ctrl.refresh_changes()
        await asyncio.sleep(0)

    # workspace.diff was invoked without a path param
    diff_calls = [(m, p) for m, p in transport.calls if m == "workspace/diff"]
    assert len(diff_calls) == 1
    assert "path" not in diff_calls[0][1]


def test_contract_method_map_includes_workspace_diff() -> None:
    """counterfactual: workspace.diff is mapped in the host contract."""
    from magiplace.contract import _METHOD_MAP

    assert "workspace.diff" in _METHOD_MAP
    assert _METHOD_MAP["workspace.diff"] == "workspace/diff"
