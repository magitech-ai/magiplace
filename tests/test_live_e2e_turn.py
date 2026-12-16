"""Live E2E turn projection, default persistence/profile boot, and controller probes for P0-2."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from pathlib import Path
from shutil import rmtree
from subprocess import run as subprocess_run
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from magimoire.llm.service import MockLlmAdapter
from nicegui import app, ui
from nicegui.testing import User
from nicegui_ai.mth.state import MthGoalState, MthModelOption

from magiplace import cli
from magiplace.automations import automations_host_from_transport
from magiplace.contract import HostContract, InProcessTransport, Principal
from magiplace.events import EventProjector, SessionEventFeed, project_event
from magiplace.marketplace import host_marketplace_from_transport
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
async def live_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean test route."""

    @ui.page("/live-e2e-probe")
    def _probe_page() -> None:
        ui.label("live-e2e-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


async def wait_for(
    condition,
    *,
    deadline: float = 5.0,
    poll: float = 0.1,
    msg: str = "",
) -> None:
    """Bounded poll for *condition*; assert (showing last state) on timeout.

    Replaces fixed `asyncio.sleep(...); assert <state>` pairs so scheduled
    controller coroutines (host echo / drawer refresh / session switch) are
    waited on deterministically instead of hoping 50 ms is enough under CI load.
    Assertion strength is unchanged; if the condition never becomes truthy the
    test fails with *msg* and the last observed value.
    """
    end = time.monotonic() + deadline
    last = None
    while time.monotonic() < end:
        await asyncio.sleep(poll)
        last = condition()
        if last:
            return
    assert last, msg or f"condition not met within {deadline}s; last={last!r}"


def test_launcher_services_reach_both_navigation_models(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Boot outside the event loop, just like the two entry points."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    contract = cli.default_contract()
    principal = Principal("owner", "web")
    tasks = automations_host_from_transport(contract, principal)
    plugins = host_marketplace_from_transport(contract, principal)
    assert tasks is not None
    assert plugins is not None
    assert asyncio.run(tasks.refresh()) == []
    assert any(row["kind"] == "provider" for row in asyncio.run(plugins.refresh()))


def test_default_contract_boots_persistent_storage_and_profile_services(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """default_contract mounts persistent sessions and schedule/plugin/mcp/credentials services."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "magimoire"))
    contract = cli.default_contract()
    assert isinstance(contract.transport, InProcessTransport)
    ctx = contract.transport.context
    assert ctx is not None

    sessions = ctx.get("sessions", None, strict=False)
    assert sessions is not None
    assert sessions.base_storage_dir == tmp_path / "magimoire" / "sessions"
    assert ctx.get("schedule", None, strict=False) is not None
    assert ctx.get("pluginManager", None, strict=False) is not None
    assert ctx.get("mcpManager", None, strict=False) is not None
    assert ctx.get("credentials", None, strict=False) is not None
    assert {"plan.status", "plan.set"} <= set(contract.methods)

    # Exercise branches when profile already provides schedule/plugin/mcp or omits all three.
    monkeypatch.setattr(
        "magimoire.profiles.launcher.compose_rows",
        lambda _p: [
            {"id": "schedule"},
            {"id": "plugin-manager"},
            {"id": "mcp-manager"},
        ],
    )
    contract3 = cli.default_contract(storage_dir=tmp_path / "all-present-sessions")
    assert contract3.transport.context.get("sessions", None, strict=False) is not None  # type: ignore[union-attr]

    # Exercise branch when a custom profile omits schedule, plugin-manager, and mcp-manager.
    monkeypatch.setattr(
        "magimoire.profiles.launcher.compose_rows", lambda _p: [123, {"id": "other"}]
    )
    contract2 = cli.default_contract(storage_dir=tmp_path / "custom-sessions")
    ctx2 = contract2.transport.context  # type: ignore[union-attr]
    assert ctx2.get("schedule", None, strict=False) is not None
    assert ctx2.get("pluginManager", None, strict=False) is not None
    assert ctx2.get("mcpManager", None, strict=False) is not None


def test_serve_desktop_defaults_persistent_profile_and_desktop_flag(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """serve_desktop boots real default_contract with desktop=True when no contract override is passed."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "desktop-home"))
    monkeypatch.setattr(cli, "load_host_env", lambda: None)
    desktop_app = cli.serve_desktop(["--no-update-check"], run=lambda **_kwargs: None)
    assert isinstance(desktop_app.contract.transport, InProcessTransport)
    ctx = desktop_app.contract.transport.context
    assert ctx is not None
    profile_ctx = ctx.get("profileContext", None, strict=False)
    assert isinstance(profile_ctx, dict)
    assert profile_ctx.get("desktop") is True
    assert ctx.get("schedule", None, strict=False) is not None
    assert ctx.get("pluginManager", None, strict=False) is not None
    assert ctx.get("mcpManager", None, strict=False) is not None

    class _DummyTransport:
        context = None

    monkeypatch.setattr(
        cli,
        "default_contract",
        lambda *_args: HostContract(InProcessTransport(_DummyTransport())),
    )
    cli.serve_desktop(["--no-update-check"], run=lambda **_kwargs: None)

    class _DummyTransport:
        context = None

    monkeypatch.setattr(
        cli,
        "default_contract",
        lambda *_args: HostContract(InProcessTransport(_DummyTransport())),
    )
    cli.serve_desktop(["--no-update-check"], run=lambda **_kwargs: None)


async def test_live_e2e_turn_with_magimoire_buffers_options_and_projects_events(
    live_gui: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Live magimoire turn renders assistant reply + usage, flushes buffered options, and handles sign-in errors cleanly."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "e2e-home"))
    monkeypatch.setenv("MAGI_CREDENTIALS_FILE", str(tmp_path / "creds.yaml"))
    contract = await asyncio.to_thread(cli.default_contract, "web")
    assert isinstance(contract.transport, InProcessTransport)
    ctx = contract.transport.context
    assert ctx is not None

    class _UsageMockAdapter(MockLlmAdapter):
        async def stream(self, options: Any) -> AsyncIterator[Any]:
            async for chunk in super().stream(options):
                if chunk.get("type") == "finish":
                    yield {
                        "type": "usage",
                        "usage": {
                            "inputTokens": 11,
                            "outputTokens": 7,
                            "totalTokens": 18,
                        },
                    }
                yield chunk

    ctx.llm.register_adapter(["mock"], _UsageMockAdapter())

    principal = Principal("owner", "e2e-user")
    projector = EventProjector()
    feed = SessionEventFeed(contract, principal, "web-session", projector)

    await live_gui.open("/live-e2e-probe")
    with live_gui:
        ctrl = ShellController(
            contract,
            principal,
            session_id="web-session",
            projector=projector,
            event_feed=feed,
        )
        ctrl.state.workspace_root = ""
        ctrl.state.available_models = [
            MthModelOption(provider="mock", id="mock", name="Mock")
        ]
        await ctrl._hydrate_startup()
        ctrl.set_model("mock", "")

        # Unhandled OIDC sign-in error now notifies cleanly instead of raising.
        await ctrl.account_sign_in()
        assert ctrl.account_state is None

        # Pre-prompt toggles on initial unmaterialized web-session hit "no live agent" /
        # team available:False, buffer cleanly, and stay active in UI.
        ctrl.update_goal(MthGoalState(objective="Ship live E2E", active=True))
        ctrl.select_preset("minimal")
        ctrl.toggle_plan_mode(True)
        ctrl.set_teamwork(True)
        await wait_for(
            lambda: (
                ctrl.state.agent_preset == "minimal"
                and ctrl.state.plan_mode is True
                and ctrl.app.composer.plan_mode is True
                and ctrl.app.composer.teamwork_enabled is True
                and "web-session" in ctrl._fresh_sessions
            ),
            msg="buffered goal/preset/plan/teamwork not applied to fresh session",
        )

        # Second toggle hits the fast fresh-session buffer directly without error RPCs.
        ctrl.update_goal(MthGoalState(objective="Ship live E2E v2", active=True))
        ctrl.select_preset("minimal")
        ctrl.toggle_plan_mode(True)
        ctrl.set_teamwork(True)

        # Clicking "+ New Session" via MthApp creates only ONE session, not two.
        before_sessions = len(ctrl.state.sessions)
        ctrl.app.session_drawer.create_new("default")
        assert len(ctrl.state.sessions) == before_sessions + 1
        new_sid = ctrl.session_id
        assert ctrl.state.active_session_id == new_sid
        assert feed.session_id == new_sid
        assert ctrl.state.plan_mode is False

        # Buffer goal, preset, teamwork, and plan mode on the brand new session, then send prompt.
        ctrl.update_goal(MthGoalState(objective="Verify buffering", active=True))
        ctrl.select_preset("minimal")
        ctrl.toggle_plan_mode(True)
        ctrl.set_teamwork(True)
        ctrl.send_prompt("Hello live harness")

        for _ in range(40):
            await asyncio.sleep(0.05)
            try:
                events = await feed.poll()
                if events:
                    ctrl.ingest_new_events()
            except ValueError:
                pass
            if any(ev.kind == "turn-end" for ev in projector.events):
                break

        kinds = [ev.kind for ev in projector.events]
        assert "text-delta" in kinds
        assert "usage" in kinds
        assert "turn-end" in kinds
        assert new_sid not in ctrl._fresh_sessions
        assert ctrl.state.agent_preset == "minimal"

        # Plan status, goal, and workspace.changes against the live session work without error.
        plan_state = await contract.invoke(
            principal, "plan.status", {"sessionId": new_sid}
        )
        assert plan_state["active"] is True
        goal_state = await contract.invoke(
            principal, "goal.get", {"sessionId": new_sid}
        )
        assert goal_state["goal"]["objective"] == "Verify buffering"

        probe_name = f"e2e-diff-probe-{uuid4().hex[:8]}.txt"
        probe_path = Path.cwd() / probe_name
        try:
            # workspace.diff requires a git repo; init one in the temp cwd
            subprocess_run(
                ["git", "init"], cwd=str(Path.cwd()), check=True, capture_output=True
            )
            subprocess_run(
                ["git", "config", "user.email", "test@test"],
                cwd=str(Path.cwd()),
                check=True,
                capture_output=True,
            )
            subprocess_run(
                ["git", "config", "user.name", "Test"],
                cwd=str(Path.cwd()),
                check=True,
                capture_output=True,
            )
            probe_path.write_text("e2e diff probe content\n", encoding="utf-8")
            ctrl.state.workspace_root = str(Path.cwd())
            ctrl.refresh_changes()
            await wait_for(
                lambda: len(ctrl.app.inspector_drawer.changes_panel.changes) == 1,
                msg="workspace.refresh_changes did not surface the probe file",
            )
            changes = ctrl.app.inspector_drawer.changes_panel.changes
            assert len(changes) == 1
            assert changes[0].file_path == probe_name
            assert "e2e diff probe content" in changes[0].diff_text
        finally:
            probe_path.unlink(missing_ok=True)
            git_dir = Path.cwd() / ".git"
            if git_dir.exists():
                rmtree(git_dir, ignore_errors=True)

        # Fork via MthApp adopts the host child session ID rather than keeping local placeholder.
        ctrl.app._handle_fork_session(new_sid)
        await wait_for(
            lambda: ctrl.session_id != new_sid,
            msg="fork did not adopt host child session id",
        )
        assert ctrl.session_id != new_sid
        assert feed.session_id == ctrl.session_id
        forked_id = ctrl.session_id

        # Pin / unpin / rename / archive / unarchive / close refresh drawer cleanly.
        ctrl.app._handle_pin_session(forked_id)
        await wait_for(
            lambda: ctrl.state.get_session(forked_id).pinned is True,  # type: ignore[union-attr]
            msg="pin session did not apply",
        )
        assert ctrl.state.get_session(forked_id).pinned is True  # type: ignore[union-attr]
        ctrl.app._handle_pin_session(forked_id)
        await wait_for(
            lambda: ctrl.state.get_session(forked_id).pinned is False,  # type: ignore[union-attr]
            msg="unpin session did not apply",
        )
        assert ctrl.state.get_session(forked_id).pinned is False  # type: ignore[union-attr]

        ctrl.app._handle_rename_session(forked_id, "Renamed Fork")
        await wait_for(
            lambda: ctrl.state.get_session(forked_id).title == "Renamed Fork",  # type: ignore[union-attr]
            msg="rename session did not apply",
        )
        assert ctrl.state.get_session(forked_id).title == "Renamed Fork"  # type: ignore[union-attr]

        ctrl.app._handle_archive_session(forked_id)
        await wait_for(
            lambda: ctrl.state.get_session(forked_id).archived is True,  # type: ignore[union-attr]
            msg="archive session did not apply",
        )
        assert ctrl.state.get_session(forked_id).archived is True  # type: ignore[union-attr]
        ctrl.app._handle_archive_session(forked_id)
        await wait_for(
            lambda: ctrl.state.get_session(forked_id).archived is False,  # type: ignore[union-attr]
            msg="unarchive session did not apply",
        )
        assert ctrl.state.get_session(forked_id).archived is False  # type: ignore[union-attr]

        ctrl.close_session(forked_id)
        await wait_for(
            lambda: ctrl.state.get_session(forked_id) is None,
            msg="close session did not remove session",
        )
        assert ctrl.state.get_session(forked_id) is None

        await contract.invoke(principal, "session.close", {"sessionId": new_sid})


async def test_controller_edge_branches_for_plan_fork_flush_and_events(
    live_gui: User,
) -> None:
    """Cover non-missing-agent plan errors, flush errors, fork failure cleanup, and event edge cases."""
    # 1. Event projection edge cases: invalid usage/content types and string tool/result content
    assert (
        project_event(
            SimpleNamespace(
                type="assistant/message",
                payload={"message": {"content": "not-a-list"}, "usage": "not-a-dict"},
                seq=1,
            )
        )
        == []
    )
    tool_str = project_event(
        SimpleNamespace(
            type="tool/result",
            payload={
                "message": {
                    "toolCallId": "tc-1",
                    "content": "plain text result",
                    "isError": True,
                }
            },
            seq=2,
        )
    )
    assert tool_str[0].payload == {
        "callId": "tc-1",
        "content": "plain text result",
        "isError": True,
    }

    # 2. Controller edge branches
    class _EdgeTransport:
        def __init__(self) -> None:
            self.fail_on: set[str] = set()
            self.plan_response: Any = {"active": True}

        async def call(self, method: str, params: dict[str, Any]) -> Any:
            if method in self.fail_on:
                raise RuntimeError(f"boom:{method}")
            if method == "plan/status":
                return self.plan_response
            if method == "plan/set":
                return self.plan_response
            if method == "session/fork":
                return {"sessionId": "fork-child-1"}
            return {"ok": True}

    transport = _EdgeTransport()
    contract = HostContract(transport)
    principal = Principal("owner", "edge")
    feed = SessionEventFeed(contract, principal, "s-edge")

    await live_gui.open("/live-e2e-probe")
    with live_gui:
        ctrl = ShellController(
            contract,
            principal,
            session_id="s-edge",
            projector=EventProjector(),
            event_feed=feed,
        )
        await ctrl._hydrate_startup()
        assert ctrl.state.plan_mode is True

        # plan.set success + non-dict response branch
        ctrl.toggle_plan_mode(False)
        await wait_for(
            lambda: ctrl.state.plan_mode is True,
            msg="plan_mode did not echo back from host",
        )
        assert ctrl.state.plan_mode is True  # echoed from host

        transport.plan_response = "non-dict"
        ctrl.toggle_plan_mode(False)
        await wait_for(
            lambda: ctrl.state.plan_mode is False,
            msg="non-dict plan response did not flip plan_mode off",
        )
        assert ctrl.state.plan_mode is False

        # plan.set real failure reverts state
        transport.fail_on.add("plan/set")
        ctrl.toggle_plan_mode(True)
        await wait_for(
            lambda: ctrl.state.plan_mode is False,
            msg="plan.set failure did not revert plan_mode",
        )
        assert ctrl.state.plan_mode is False

        # flush failure notifies cleanly without raising
        ctrl._pending_options["s-edge"] = {
            "goal": {"sessionId": "s-edge", "objective": "fail"},
            "preset": "minimal",
        }
        transport.fail_on.add("goal/apply")
        await ctrl._flush_pending_options("s-edge")

        # fork failure via MthApp removes optimistic local placeholder
        transport.fail_on.add("session/fork")
        before = len(ctrl.state.sessions)
        ctrl.app._handle_fork_session("s-edge")
        await wait_for(
            lambda: len(ctrl.state.sessions) == before,
            msg="fork failure did not leave session list unchanged",
        )
        assert len(ctrl.state.sessions) == before
        assert ctrl.state.active_session_id == "s-edge"

        # direct fork returning non-existent child payload branch
        transport.fail_on.discard("session/fork")
        ctrl.fork_session("s-edge")
        await wait_for(
            lambda: ctrl.session_id == "fork-child-1",
            msg="fork did not switch to child session id",
        )
        assert ctrl.session_id == "fork-child-1"
        assert feed.session_id == "fork-child-1"

        # direct fork returning existing session id & controller without event_feed branch
        ctrl.fork_session("s-edge")
        await wait_for(
            lambda: ctrl.session_id == "fork-child-1",
            msg="second fork did not switch to child session id",
        )
        ctrl_no_feed = ShellController(
            contract,
            principal,
            session_id="s-nf",
            projector=EventProjector(),
        )
        ctrl_no_feed.fork_session("s-nf")
        await wait_for(
            lambda: ctrl_no_feed.session_id == "fork-child-1",
            msg="feed-less fork did not switch to child session id",
        )
        assert ctrl_no_feed.session_id == "fork-child-1"

        # closing active session picks remaining session
        ctrl.close_session("fork-child-1")
        await wait_for(
            lambda: ctrl.session_id == "s-edge",
            msg="close active session did not pick remaining session",
        )
        assert ctrl.session_id == "s-edge"

        # closing the final session resets session_id to ""
        ctrl.close_session("s-edge")
        await wait_for(
            lambda: ctrl.session_id == "",
            msg="close final session did not reset session_id",
        )
        assert ctrl.session_id == ""


async def test_saved_title_appears_before_opening_a_session(
    live_gui: User, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The drawer may use a cached title without replaying each chat on boot."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    contract = await asyncio.to_thread(cli.default_contract)
    owner = Principal("owner", "web")
    sessions = contract.transport.context.sessions
    saved = sessions.create("saved-id")
    saved.append(
        "session/title",
        {"title": "Release summary", "messageSeqs": [], "source": {"kind": "user"}},
    )
    await sessions.flush(saved)
    sessions.close("saved-id")
    # Use a second host to exercise the persisted projection instead of live state.
    restarted = await asyncio.to_thread(cli.default_contract)
    listing = await restarted.invoke(owner, "session.list")
    assert listing["titles"] == {"saved-id": "Release summary"}
    guest = await restarted.invoke(Principal("guest", "viewer"), "session.list")
    assert "titles" not in guest
    await live_gui.open("/live-e2e-probe")
    with live_gui:
        controller = ShellController(
            restarted, owner, session_id="web-session", projector=EventProjector()
        )
    await live_gui.should_see("Release summary")
    assert controller.state.get_session("saved-id").turns == []
    assert controller.state.active_session_id == "web-session"
