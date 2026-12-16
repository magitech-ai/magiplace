"""Compact result sections from Magimoire's validated presentation metadata."""

from __future__ import annotations

from difflib import unified_diff
from typing import Any

from magimoire.tools.fs_presentation import diffs_from_meta, read_meta_from_meta
from nicegui import ui
from nicegui_ai.mth.state import MthToolCallItem


class ToolDetails(ui.element, component="tool_details.js"):
    """Keep the original call and result in the default slot for inspection."""


def sections(
    tool: MthToolCallItem, meta: Any, output: str, status: str
) -> list[dict[str, Any]]:
    command = tool.args.get("command")
    if tool.name in ("bash", "pwsh") and isinstance(command, str):
        return [
            {
                "title": command,
                "lines": output.splitlines() or ["No output"],
                "kind": "terminal",
            }
        ]
    if status != "Completed":
        return []
    if tool.name == "read_file" and (window := read_meta_from_meta(meta)):
        return [{"title": window["path"], "kind": "source", "lines": window["lines"]}]
    if tool.name not in ("edit_file", "write_file", "apply_patch"):
        return []
    hunks = diffs_from_meta(meta) or []
    if (
        tool.name == "write_file"
        and isinstance(meta, dict)
        and meta.get("operation") == "create"
    ):
        hunks = [
            {
                "path": str(meta.get("path", "")),
                "oldText": None,
                "newText": str(tool.args.get("content", "")),
            }
        ]
    result = []
    for hunk in hunks:
        before = (hunk["oldText"] or "").splitlines()
        after = hunk["newText"].splitlines()
        # Each recorded hunk already has its own context. File offsets aren't
        # stored, so omit the synthetic unified-diff header and line numbers.
        lines = list(
            unified_diff(before, after, n=max(len(before), len(after)), lineterm="")
        )[3:]
        result.append({"title": hunk["path"], "kind": "diff", "lines": lines})
    return result
