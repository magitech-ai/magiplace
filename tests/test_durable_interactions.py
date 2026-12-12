"""Durable-event-to-user-response probes for approvals, questions, plans.

Closes the row-163 GUI parity gap: durable harness asks (``approval/asked``,
``user/question``, plan-review intent) reach composer takeover cards, and the
user's decision settles the host bridge through ``approval/decide`` and
``question/answer``. Pending asks are re-hydrated from ``interactions/list``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector, project_event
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

OWNER_PRINCIPAL = {"kind": "owner", "id": "probe"}


class _BridgeTransport:
    """Records contract calls; serves configurable interactions snapshots."""

    def __init__(
        self,
        *,
        fail_on: set[str] | None = None,
        interactions: dict[str, Any] | None = None,
    ) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.fail_on = fail_on or set()
        self.interactions = interactions or {"approvals": [], "questions": []}

    async def call(self, method: str, params: Any) -> Any:
        self.calls.append((method, params))
        if method in self.fail_on:
            raise RuntimeError(f"boom:{method}")
        if method == "interactions/list":
            return self.interactions
        return {"ok": True}


def _controller(
    transport: _BridgeTransport, projector: EventProjector | None = None
) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=projector or EventProjector(),
    )


def _feed(
    controller: ShellController, kind: str, payload: dict[str, Any], seq: int
) -> None:
    controller.projector.feed(SimpleNamespace(type=kind, payload=payload, seq=seq))


def _decide_calls(transport: _BridgeTransport, method: str) -> list[Any]:
    return [
        {k: v for k, v in params.items() if k != "principal"}
        for name, params in transport.calls
        if name == method
    ]


@pytest.fixture
async def interactions_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean probe route."""

    @ui.page("/interactions-probe")
    def _probe_page() -> None:
        ui.label("interactions-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def test_durable_projection_shapes() -> None:
    """Durable asks project to takeover-card events; legacy names stay raw."""
    asked = project_event(
        SimpleNamespace(
            type="approval/asked",
            payload={"id": "r-1", "toolName": "bash", "callId": "c-1", "reason": "run"},
            seq=1,
        )
    )
    assert asked[0].kind == "approval-request"
    assert asked[0].payload == {
        "requestId": "r-1",
        "callId": "c-1",
        "name": "bash",
        "reason": "run",
        "command": "",
        "digest": "",
    }
    decided = project_event(
        SimpleNamespace(
            type="approval/decided",
            payload={"id": "r-1", "outcome": "rejected"},
            seq=2,
        )
    )
    assert decided[0].kind == "approval-decided"
    assert decided[0].payload == {"requestId": "r-1", "outcome": "rejected"}

    question = project_event(
        SimpleNamespace(
            type="user/question",
            payload={
                "callId": "ask-1",
                "questions": [
                    {
                        "id": "q-1",
                        "question": "Proceed?",
                        "options": [{"label": "Yes"}, {"label": "No"}],
                    }
                ],
            },
            seq=3,
        )
    )
    assert question[0].kind == "user-question"
    assert question[0].payload == {
        "callId": "ask-1",
        "questionId": "q-1",
        "question": "Proceed?",
        "options": ["Yes", "No"],
    }

    plan = project_event(
        SimpleNamespace(
            type="user/question",
            payload={
                "callId": "ask-2",
                "questions": [
                    {
                        "id": "plan-review",
                        "header": "Plan review",
                        "detail": "the plan",
                        "question": "Approve this plan?",
                        "intent": {"kind": "plan-review"},
                    }
                ],
            },
            seq=4,
        )
    )
    assert plan[0].kind == "plan-review"
    assert plan[0].payload == {
        "callId": "ask-2",
        "questionId": "plan-review",
        "title": "Plan review",
        "summary": "the plan",
    }

    # Degenerate payloads fail closed into plain, empty projections.
    empty = project_event(
        SimpleNamespace(type="user/question", payload={"callId": "ask-3"}, seq=5)
    )
    assert empty[0].kind == "user-question"
    assert empty[0].payload["options"] == []
    malformed = project_event(
        SimpleNamespace(
            type="user/question", payload={"callId": "ask-5", "questions": [7]}, seq=8
        )
    )
    assert malformed[0].kind == "user-question"
    assert malformed[0].payload["questionId"] == ""
    strings = project_event(
        SimpleNamespace(
            type="user/question",
            payload={
                "callId": "ask-4",
                "questions": [{"id": "q", "question": "Q", "options": ["raw"]}],
            },
            seq=6,
        )
    )
    assert strings[0].payload["options"] == ["raw"]

    # The synthetic names the old UI listened for are not durable events.
    assert all(
        project_event(
            SimpleNamespace(type=name, payload={"callId": "c", "questions": []}, seq=7)
        )[0].kind
        == "raw"
        for name in ("approval/request", "question/ask", "plan/review")
    )


async def test_approval_decision_roundtrip(interactions_gui: User) -> None:
    """An approval card settles the durable request over approval/decide."""
    await interactions_gui.open("/interactions-probe")
    transport = _BridgeTransport()
    with interactions_gui:
        controller = _controller(transport)
        _feed(
            controller,
            "approval/asked",
            {"id": "r-1", "toolName": "bash", "callId": "c-1", "reason": "run"},
            1,
        )
        controller.ingest_new_events()
        assert len(list(controller.app.composer.takeover_slot)) > 0

        controller.handle_approval_decision("r-1", "allow")
        controller.handle_approval_decision("r-1", "allow_session")
        controller.handle_approval_decision("r-1", "reject")
        controller.handle_approval_decision("r-1", "bogus")
        assert len(controller.projector.events) == 1
        controller.ingest_new_events()  # the counter is already advanced

    # Scheduled decide tasks run on the client loop; poll briefly instead of
    # trusting one fixed sleep (CI runners are slower than local loops).
    for _ in range(50):
        await asyncio.sleep(0.1)
        if len(_decide_calls(transport, "approval/decide")) == 3:
            break
    decides = _decide_calls(transport, "approval/decide")
    assert [d["outcome"] for d in decides] == [
        "allowed-once",
        "allowed-session",
        "rejected",
    ]
    assert all(d["requestId"] == "r-1" for d in decides)


async def test_durable_decision_clears_the_card(interactions_gui: User) -> None:
    """approval/decided from the audit pair settles the local takeover card."""
    await interactions_gui.open("/interactions-probe")
    transport = _BridgeTransport()
    with interactions_gui:
        controller = _controller(transport)
        _feed(
            controller,
            "approval/asked",
            {"id": "r-1", "toolName": "bash", "callId": "c-1", "reason": "run"},
            1,
        )
        _feed(
            controller,
            "approval/decided",
            {"id": "r-1", "outcome": "allowed-once"},
            2,
        )
        controller.ingest_new_events()
        assert len(list(controller.app.composer.takeover_slot)) == 0


async def test_question_answer_roundtrip(interactions_gui: User) -> None:
    """A question card settles the pending ask over question/answer."""
    await interactions_gui.open("/interactions-probe")
    transport = _BridgeTransport()
    with interactions_gui:
        controller = _controller(transport)
        _feed(
            controller,
            "user/question",
            {
                "callId": "ask-1",
                "questions": [
                    {
                        "id": "q-1",
                        "question": "Proceed?",
                        "options": [{"label": "Yes"}],
                    }
                ],
            },
            1,
        )
        controller.ingest_new_events()
        assert controller._pending_questions["q-1"] == {"callId": "ask-1"}

        controller.handle_question_answer(
            {"questionId": "q-1", "selected": ["Yes"], "custom": "ok"}
        )
        # A second settle for the same question is rejected, not re-sent.
        controller.handle_question_answer({"questionId": "q-1", "selected": []})
        assert controller._pending_questions == {}

        _feed(
            controller,
            "user/question",
            {"callId": "ask-2", "questions": [{"id": "q-2", "question": "Again?"}]},
            2,
        )
        controller.ingest_new_events()
        controller.handle_question_answer({"questionId": "q-2", "skipped": True})
        assert controller._pending_questions == {}

        # A turn ends: any residual tracking is dropped before the next ask.
        _feed(controller, "user/question", {"callId": "ask-3"}, 3)
        controller.ingest_new_events()
        _feed(controller, "turn/end", {"reason": "stop"}, 4)
        controller.ingest_new_events()
        assert controller._pending_questions == {}
        controller.handle_question_answer({"questionId": "q-9", "selected": []})

    await asyncio.sleep(0.15)
    answers = _decide_calls(transport, "question/answer")
    assert answers == [
        {
            "callId": "ask-1",
            "answers": [{"id": "q-1", "selected": ["Yes"], "custom": "ok"}],
        },
        {"callId": "ask-2", "cancelled": True},
    ]


async def test_plan_review_roundtrip(interactions_gui: User) -> None:
    """Plan review approve and change requests settle the plan question."""
    await interactions_gui.open("/interactions-probe")
    transport = _BridgeTransport()
    with interactions_gui:
        controller = _controller(transport)
        _feed(
            controller,
            "user/question",
            {
                "callId": "ask-2",
                "questions": [
                    {
                        "id": "plan-review",
                        "header": "Plan review",
                        "detail": "the plan",
                        "question": "Approve this plan?",
                        "intent": {"kind": "plan-review"},
                    }
                ],
            },
            1,
        )
        controller.ingest_new_events()
        assert controller._pending_plans["ask-2"] == {"questionId": "plan-review"}

        controller.handle_approval_decision("ask-2", "approve")
        assert controller._pending_plans == {}

        _feed(
            controller,
            "user/question",
            {
                "callId": "ask-3",
                "questions": [
                    {
                        "id": "plan-review",
                        "header": "Plan review",
                        "detail": "the plan",
                        "question": "Approve this plan?",
                        "intent": {"kind": "plan-review"},
                    }
                ],
            },
            2,
        )
        controller.ingest_new_events()
        controller.handle_approval_decision("ask-3", "request_changes")
        for btn in list(interactions_gui.find(ui.button).elements):
            if btn.text == "Cancel":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break

        controller.handle_approval_decision("ask-3", "request_changes")
        for btn in list(interactions_gui.find(ui.button).elements):
            if btn.text == "Send":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
        assert controller._pending_plans == {}

        # An unknown plan id fails closed without a host call.
        before = len(transport.calls)
        controller.handle_approval_decision("ask-404", "approve")
        controller.handle_approval_decision("ask-404", "weird")
        assert len(transport.calls) == before

    await asyncio.sleep(0.15)
    answers = _decide_calls(transport, "question/answer")
    assert answers == [
        {
            "callId": "ask-2",
            "answers": [{"id": "plan-review", "selected": ["Approve"]}],
        },
        {
            "callId": "ask-3",
            "answers": [{"id": "plan-review", "selected": [], "custom": ""}],
        },
    ]


async def test_decision_failures_notify(interactions_gui: User) -> None:
    """Bridge failures surface as notifications, never as raised exceptions."""
    await interactions_gui.open("/interactions-probe")
    transport = _BridgeTransport(fail_on={"approval/decide", "question/answer"})
    with interactions_gui:
        controller = _controller(transport)
        _feed(
            controller,
            "approval/asked",
            {"id": "r-1", "toolName": "bash", "callId": "c-1", "reason": "run"},
            1,
        )
        controller.ingest_new_events()
        controller.handle_approval_decision("r-1", "allow")

        controller._pending_plans["ask-2"] = {"questionId": "plan-review"}
        controller.handle_approval_decision("ask-2", "approve")

        _feed(
            controller,
            "user/question",
            {"callId": "ask-3", "questions": [{"id": "q-3", "question": "Q?"}]},
            2,
        )
        controller.ingest_new_events()
        controller.handle_question_answer({"questionId": "q-3", "selected": []})

        # A projected plan review without a call id is not tracked.
        _feed(
            controller,
            "user/question",
            {
                "questions": [
                    {
                        "id": "plan-review",
                        "intent": {"kind": "plan-review"},
                    }
                ]
            },
            3,
        )
        controller.ingest_new_events()
        assert "plan-review" not in controller._pending_plans

    await asyncio.sleep(0.15)
    assert len(_decide_calls(transport, "approval/decide")) == 1
    assert len(_decide_calls(transport, "question/answer")) == 2


async def test_pending_hydration(interactions_gui: User) -> None:
    """interactions/list re-shows open approvals and questions after reload."""
    await interactions_gui.open("/interactions-probe")
    transport = _BridgeTransport(
        interactions={
            "approvals": [
                {"id": "r-h", "toolName": "bash", "callId": "c-h", "reason": "hi"}
            ],
            "questions": [
                {
                    "callId": "ask-h",
                    "questions": [{"id": "q-h", "question": "Hi?", "options": []}],
                }
            ],
        }
    )
    with interactions_gui:
        controller = _controller(transport)
        await controller.hydrate_pending()
        assert controller._pending_questions["q-h"] == {"callId": "ask-h"}

        controller.select_session("s-2")
        assert controller.session_id == "s-2"
        # Drive hydration explicitly so the assertion does not race the timer.
        await controller.hydrate_pending()

        # Hydration failures and non-dict snapshots are swallowed, not raised.
        failing = _BridgeTransport(fail_on={"interactions/list"})
        controller_fail = _controller(failing)
        await controller_fail.hydrate_pending()

        class _NonDict:
            async def call(self, _method: str, _params: Any) -> Any:
                return "not-a-dict"

        controller_nd = _controller(_BridgeTransport())
        controller_nd.contract.transport = _NonDict()  # type: ignore[assignment]
        await controller_nd.hydrate_pending()

    await asyncio.sleep(0.2)
    hydrations = _decide_calls(transport, "interactions/list")
    assert hydrations[-1]["sessionId"] == "s-2"
    await asyncio.sleep(0.1)
