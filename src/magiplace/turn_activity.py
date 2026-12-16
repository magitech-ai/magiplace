"""Render Magimoire's ordered assistant blocks in the shared conversation pane."""

from __future__ import annotations

import json
from typing import Any

from magimoire.tools.contracts import TOOL_ABORTED, TOOL_ABORTED_BEFORE_DISPATCH
from magimoire.tools.pipeline import parse_arguments
from nicegui import ui
from nicegui_ai.mth.app import MthApp
from nicegui_ai.mth.state import MthToolCallItem

from magiplace.events import UiEvent
from magiplace.tool_details import ToolDetails, sections


def _row(title: str, icon: str, preview: str) -> ui.expansion:
    row = ui.expansion(title).classes("mp-activity-row")
    with row.add_slot("header"):
        ui.icon(icon, size="16px")
        ui.label(title).classes("mp-activity-title")
        ui.label(preview).classes("mp-activity-preview")
    return row


class _ToolRow:
    """Keep a call in its original position when parallel results arrive."""

    def __init__(self, tool: MthToolCallItem) -> None:
        self.tool = tool
        self.done = False
        preview = next(
            (
                str(tool.args[k])
                for k in ("command", "path", "file_path", "query", "url", "pattern")
                if tool.args.get(k)
            ),
            "",
        )
        icon = {
            "read_file": "description",
            "write_file": "edit",
            "edit_file": "edit",
            "apply_patch": "difference",
            "glob": "search",
            "grep": "search",
            "web_search": "search",
        }.get(tool.name, "terminal")
        self.row = _row(tool.name, icon, preview).classes("mp-tool")
        self.row.props('data-status="running"')
        with self.row.slots["header"]:
            self.status = (
                ui.label("Running").classes("mp-tool-status").props('role="status"')
            )
        with self.row:
            self.details = ToolDetails()
        with self.details:
            ui.label("Arguments").classes("mp-activity-label")
            ui.label(json.dumps(tool.args, indent=2, ensure_ascii=False)).classes(
                "mp-activity-data"
            )

    def finish(self, status: str, content: str | None = None, meta: Any = None) -> None:
        if self.done:
            return
        self.done = True
        self.row.props(f'data-status="{status.lower()}"')
        self.status.text = status
        if content is not None:
            self.details.props["sections"] = sections(self.tool, meta, content, status)
            with self.details:
                ui.label("Result").classes("mp-activity-label")
                ui.label(content or "No output").classes("mp-activity-data")


class TurnActivity:
    """Use one ordered work area instead of separate thought and tool buckets."""

    def __init__(self, app: MthApp) -> None:
        self.app = app
        self.group: ui.expansion | None = None
        self.pending: dict[str, _ToolRow] = {}
        self.started: float | None = None

    def reset(self) -> None:
        """Forget widget references when the feed changes or the turn closes."""
        for row in self.pending.values():
            row.finish("Stopped")
        self.group = None
        self.pending.clear()
        self.started = None

    def _mount(self, turn_id: str) -> ui.expansion:
        timeline = self.app.timeline
        group = timeline._work_accordions[turn_id]
        if self.group is not group:
            self.group = group
            self.pending.clear()
            # MthApp still owns the turn, trajectory, todo updates and result
            # matching. Detach its two unordered rendering targets only.
            timeline._reasoning_rows.pop(turn_id, None)
            timeline._tool_containers.pop(turn_id, None)
            # A truncated history may begin with a call before a user message.
            # In that case MthApp created a placeholder and a card in one pass.
            for tool in timeline.rendered_turns[turn_id].tool_calls:
                timeline._tool_cards.pop(tool.call_id, None)
            timeline.stop_running_tail()
            group.clear()
            group.classes(replace="mp-activity")
            group.props(remove="icon")
            group.text = "Working"
            group.open()
        group.set_visibility(True)
        return group

    def apply(self, event: UiEvent) -> None:
        kind, payload, raw = event.kind, event.payload, event.raw
        turn = self.app.state.get_active_turn()
        session = self.app.state.get_active_session()
        if session and kind in ("turn-start", "turn-end"):
            reason = payload.get("reason")
            failed = isinstance(reason, dict) and reason.get("kind") == "error"
            session.status = (
                "running" if kind == "turn-start" else ("failed" if failed else "idle")
            )
            self.app._sync_status_badge()
        if kind == "turn-start":
            self.reset()
            self.started = raw.get("time")
        work = kind in ("reasoning-delta", "work-message", "tool-call")
        if work and turn:
            self._mount(turn.turn_id)
        if kind == "tool-call":
            data = raw["payload"]
            args = parse_arguments(data.get("arguments", ""))
            # The UI library consumes a mapping. Preserve the source event.
            raw = {
                **raw,
                "payload": {
                    **data,
                    "arguments": args if isinstance(args, dict) else {"input": args},
                },
            }
        self.app.apply_ui_event(kind, payload, raw)
        if kind in ("user-message", "text-delta") or work:
            current = self.app.state.get_active_turn()
            assert current is not None
            self.app.timeline._assistant_bubbles[current.turn_id].set_visibility(
                bool(current.assistant_text)
            )
        if work:
            active = self.app.state.get_active_turn()
            assert active is not None
            group = self._mount(active.turn_id)
            with group:
                if kind == "reasoning-delta":
                    text = payload["delta"]
                    with _row(
                        "Thinking",
                        "psychology",
                        text.split("\n", 1)[0].replace("**", ""),
                    ).classes("mp-thought"):
                        ui.markdown(
                            text, extras=["fenced-code-blocks", "tables"]
                        ).classes("mth-markdown mp-thought-body")
                elif kind == "work-message":
                    ui.markdown(payload["delta"]).classes("mth-markdown mp-progress")
                else:
                    tool = active.tool_calls[-1]
                    replaced = self.pending.get(tool.call_id)
                    if replaced is not None:
                        replaced.finish("Stopped")
                    self.pending[tool.call_id] = _ToolRow(tool)
        elif kind == "tool-result":
            match = self.pending.pop(payload["callId"], None)
            if match:
                error = raw["payload"].get("error")
                status = "Failed" if payload["isError"] else "Completed"
                if isinstance(error, dict) and error.get("code") in (
                    TOOL_ABORTED,
                    TOOL_ABORTED_BEFORE_DISPATCH,
                ):
                    status = "Stopped"
                match.finish(
                    status, str(payload["content"]), raw["payload"].get("meta")
                )
        elif kind == "turn-end" and self.group is not None:
            self._finish(event)

    def _finish(self, event: UiEvent) -> None:
        assert self.group is not None
        payload, raw = event.payload, event.raw
        reason = payload.get("reason")
        outcome = reason.get("kind") if isinstance(reason, dict) else None
        end = raw.get("time")
        label = "Worked"
        if outcome in ("aborted", "interrupted"):
            label = "Stopped"
        elif outcome == "error":
            label = "Failed"
        elif self.started is not None and end is not None:
            seconds = max(1, round(end - self.started))
            label = f"Worked for {seconds}s"
        for row in self.pending.values():
            row.finish("Stopped")
        self.group.text = label
        self.group.value = outcome in (
            "aborted",
            "interrupted",
            "error",
        ) or self.app.timeline.work_details_mode in ("detailed", "expanded", "verbose")
        self.reset()
