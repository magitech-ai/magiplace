"""Integration and controller probes for P1 Action Cards, Worktrees, Forge, Voice, and Observability."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User
from nicegui_ai.mth.state import MthSession

from magiplace import cli
from magiplace.contract import HostContract, InProcessTransport, Principal
from magiplace.events import EventProjector, SessionEventFeed, project_event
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
async def p1_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean test route."""

    @ui.page("/p1-probe")
    def _probe_page() -> None:
        ui.label("p1-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def test_events_project_action_cards_decision() -> None:
    ev_dict = SimpleNamespace(
        type="action-cards/decision",
        seq=5,
        payload={
            "cardId": "1:5",
            "action": "enable-plugin",
            "phase": "settled",
            "data": {"reason": "done"},
        },
    )
    projected = project_event(ev_dict)
    assert len(projected) == 1
    assert projected[0].kind == "action-card-decision"
    assert projected[0].payload["cardId"] == "1:5"
    assert projected[0].payload["data"] == {"reason": "done"}

    ev_non_dict = SimpleNamespace(
        type="action-cards/decision",
        seq=6,
        payload={
            "cardId": "1:6",
            "action": "enable-plugin",
            "phase": "refused",
            "data": "raw",
        },
    )
    projected2 = project_event(ev_non_dict)
    assert projected2[0].payload["data"] == {}


def test_default_contract_mounts_p1_services(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "magimoire"))
    contract = cli.default_contract()
    assert isinstance(contract.transport, InProcessTransport)
    ctx = contract.transport.context
    assert ctx is not None
    assert ctx.get("worktrees", None, strict=False) is not None
    assert ctx.get("githubForge", None, strict=False) is not None
    assert ctx.get("timeline", None, strict=False) is not None
    assert ctx.get("voice", None, strict=False) is not None
    assert ctx.get("actionCards", None, strict=False) is not None
    assert {
        "actionCards.view",
        "actionCards.act",
        "session.stats",
        "inspector.runtime",
        "inspector.session",
        "worktree.list",
        "worktree.create",
        "worktree.enter",
        "worktree.exit",
        "worktree.remove",
        "forge.status",
        "forge.rerunChecks",
        "voice.status",
        "voice.transcribe",
        "voice.speak",
        "timeline.state",
        "timeline.annotate",
    } <= set(contract.methods)


class _FakeP1Transport:
    """In-memory HostContract transport supporting all P1 RPCs + edge errors."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_methods: set[str] = set()
        self.non_dict_methods: set[str] = set()
        self.capabilities_payload: dict[str, Any] = {
            "actionCards": True,
            "worktrees": True,
            "githubForge": True,
            "voice": True,
            "timeline": True,
            "inspector": True,
        }
        self.voice_status_payload: dict[str, Any] = {
            "sttAvailable": True,
            "ttsAvailable": True,
        }
        self.action_cards_payload: dict[str, Any] = {
            "proposals": {
                "1:1": {
                    "cardId": "1:1",
                    "action": "enter-worktree",
                    "title": "Enter WT",
                    "brief": "Isolate",
                    "details": {"slug": "wt-1"},
                }
            },
            "decisions": {
                "1:1": {"phase": "settled", "data": {"reason": "entered", "extra": 1}}
            },
        }
        self.voice_text = "transcribed words"
        self.speak_payload: dict[str, Any] = {
            "mimeType": "audio/wav",
            "audioBase64": base64.b64encode(b"RIFF").decode("ascii"),
        }

    async def call(self, method: str, params: object) -> Any:
        p = dict(params) if isinstance(params, dict) else {}
        self.calls.append((method, p))
        if method in self.fail_methods:
            raise RuntimeError(f"boom:{method}")
        if method in self.non_dict_methods:
            return "not-a-dict"
        if method == "host/capabilities":
            return self.capabilities_payload
        if method == "voice/status":
            return self.voice_status_payload
        if method == "actionCards/act":
            return {"status": "settled", "reason": "ok"}
        if method == "actionCards/view":
            return self.action_cards_payload
        if method == "voice/transcribe":
            return {"text": self.voice_text}
        if method == "voice/speak":
            return self.speak_payload
        if method == "session/stats":
            return {"summary": {"totalCost": 0.01}, "turns": [], "steps": []}
        if method == "forge/status":
            return {"branch": "main", "dirty": [], "worktrees": []}
        if method in (
            "worktree/create",
            "worktree/enter",
            "worktree/exit",
            "worktree/remove",
            "forge/rerunChecks",
            "timeline/annotate",
        ):
            return {"ok": True}
        if method == "timeline/state":
            return {"activeTreeId": "session", "trees": [], "annotations": []}
        if method == "inspector/runtime":
            return {"services": [], "fibers": []}
        if method == "inspector/session":
            return {
                "projections": {"as_of_seq": 0, "values": {}},
                "events": [],
                "llmFetches": [],
            }
        return {}


async def test_shell_controller_p1_wiring_and_edges(
    p1_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = _FakeP1Transport()
    contract = HostContract(transport)
    principal = Principal("owner", "p1-user")
    projector = EventProjector()
    feed = SessionEventFeed(contract, principal, "s1", projector)
    js_calls: list[str] = []
    monkeypatch.setattr("magiplace.shell_controller.ui.run_javascript", js_calls.append)

    await p1_gui.open("/p1-probe")
    with p1_gui:
        ctrl = ShellController(
            contract,
            principal,
            session_id="s1",
            projector=projector,
            event_feed=feed,
        )
        await ctrl._hydrate_startup()
        assert ctrl.state.capabilities.action_cards is True
        assert ctrl.state.capabilities.worktrees is True
        assert ctrl.state.capabilities.github_forge is True
        assert ctrl.state.capabilities.voice_stt is True
        assert ctrl.state.capabilities.voice_tts is True
        assert ctrl.state.capabilities.timeline is True
        assert ctrl.state.capabilities.inspector is True

        # Trigger turn so active_turn exists for action cards
        turn = ctrl.state.add_turn("Run check")
        ctrl.app.timeline.render_turn(turn)
        ctrl.app.timeline.set_action_card(
            turn.turn_id,
            {
                "cardId": "1:1",
                "action": "enter-worktree",
                "title": "Enter WT",
                "details": {},
            },
        )

        # Deliver action-card-decision (dict & non-dict) + turn-end
        ctrl._deliver(
            [
                *project_event(
                    SimpleNamespace(
                        type="action-cards/decision",
                        seq=1,
                        payload={
                            "cardId": "1:1",
                            "action": "enter-worktree",
                            "phase": "settled",
                            "data": {"reason": "ok"},
                        },
                    )
                ),
                *project_event(
                    SimpleNamespace(
                        type="action-cards/decision",
                        seq=2,
                        payload={
                            "cardId": "1:1",
                            "action": "enter-worktree",
                            "phase": "refused",
                            "data": "not-dict",
                        },
                    )
                ),
                *project_event(
                    SimpleNamespace(type="turn/end", seq=3, payload={"reason": None})
                ),
            ]
        )
        await asyncio.sleep(0.05)

        # Action card act (settled triggers forge reload) + non-forge branch
        ctrl.act_on_action_card("1:1", "enter")
        ctrl.transcribe_voice_audio("UklGRg==")
        ctrl.read_aloud("Hello user")
        ctrl.refresh_stats()
        ctrl.refresh_forge()
        ctrl.create_worktree("wt-a", "origin/main")
        ctrl.create_worktree("wt-b", "")
        ctrl.enter_worktree("wt-a")
        ctrl.exit_worktree(remove=True)
        ctrl.remove_worktree("wt-b")
        ctrl.rerun_forge_checks(42)
        ctrl.rerun_forge_checks(None)
        ctrl.refresh_timeline_tree()
        ctrl.annotate_timeline_tree("note-a", "t1")
        ctrl.annotate_timeline_tree("note-b", None)
        ctrl.refresh_inspector()
        await asyncio.sleep(0.1)

        assert any(c[0] == "forge/status" for c in transport.calls)
        assert any("new Audio(" in js for js in js_calls)
        assert "transcribed words" in ctrl.app.composer.get_text()

        # Edge cases: empty voice transcript, rejected invalid audio_b64/mime, empty speak audio
        transport.voice_text = "   "
        before_js = len(js_calls)
        transport.speak_payload = {
            "mimeType": "audio/wav';alert(1)//",
            "audioBase64": "';alert(1)//",
        }
        ctrl.transcribe_voice_audio("UklGRg==")
        ctrl.read_aloud("Inject attempt")
        await asyncio.sleep(0.05)
        assert len(js_calls) == before_js
        transport.speak_payload = {}
        ctrl.read_aloud("Empty")
        ctrl.host_capabilities["githubForge"] = False
        ctrl.act_on_action_card("1:1", "enter")
        await asyncio.sleep(0.05)

        # Error & None return paths across all async helpers
        transport.fail_methods.update(
            {
                "actionCards/act",
                "voice/transcribe",
                "voice/speak",
                "session/stats",
                "forge/status",
                "worktree/create",
                "worktree/enter",
                "worktree/exit",
                "worktree/remove",
                "forge/rerunChecks",
                "timeline/state",
                "timeline/annotate",
                "voice/status",
            }
        )
        await ctrl._hydrate_startup()
        ctrl.act_on_action_card("1:1", "enter")
        ctrl.transcribe_voice_audio("AA==")
        ctrl.read_aloud("fail")
        ctrl.refresh_stats()
        ctrl.refresh_forge()
        ctrl.create_worktree("x")
        ctrl.enter_worktree("x")
        ctrl.exit_worktree()
        ctrl.remove_worktree("x")
        ctrl.rerun_forge_checks(1)
        ctrl.refresh_timeline_tree()
        ctrl.annotate_timeline_tree("note")
        await asyncio.sleep(0.1)

        # Non-dict result + _sync_action_cards edge branches
        transport.fail_methods.clear()
        transport.non_dict_methods.update({"voice/status", "actionCards/view"})
        await ctrl._hydrate_startup()
        await ctrl._sync_action_cards()
        transport.non_dict_methods.clear()
        transport.action_cards_payload = {"proposals": "bad"}
        await ctrl._sync_action_cards()
        transport.action_cards_payload = {
            "proposals": {"1:x": "bad-entry", "1:y": {"action": "a", "title": "t"}},
            "decisions": "bad-dec",
        }
        await ctrl._sync_action_cards()

        # _sync_action_cards when no active turn exists
        ctrl.state.sessions = [MthSession(id="empty", title="Empty")]
        ctrl.state.active_session_id = "empty"
        await ctrl._sync_action_cards()
