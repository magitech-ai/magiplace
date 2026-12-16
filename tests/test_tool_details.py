"""Structured tool rows must describe the applied change, including on replay."""

from nicegui_ai.mth.state import MthToolCallItem

from magiplace.tool_details import sections


def test_read_window_preserves_host_numbering() -> None:
    tool = MthToolCallItem("r", "read_file")
    lines = [{"number": 40, "text": "<b>literal</b>"}]
    meta = {"lines": lines, "offset": 40, "totalLines": 60, "path": "notes"}
    assert sections(tool, meta, "", "Completed") == [
        {"kind": "source", "title": "notes", "lines": lines}
    ]
    assert sections(tool, meta, "denied", "Failed") == []
    assert sections(tool, {}, "unstructured", "Completed") == []


def test_diff_uses_applied_hunks_in_order() -> None:
    meta = {
        "diffs": [
            {"path": "a", "oldText": "context\nold", "newText": "context\nnew"},
            {"path": "b", "oldText": None, "newText": "added"},
        ]
    }
    for name in ("edit_file", "apply_patch", "write_file"):
        tool = MthToolCallItem("w", name, {"content": "proposed"})
        assert sections(tool, meta, "", "Completed") == [
            {"kind": "diff", "title": "a", "lines": [" context", "-old", "+new"]},
            {"kind": "diff", "title": "b", "lines": ["+added"]},
        ]
        assert sections(tool, meta, "", "Stopped") == []
        assert sections(tool, None, "", "Completed") == []
    created = {"operation": "create", "path": "file", "diffs": []}
    write = MthToolCallItem("w", "write_file", {"content": "first\nsecond"})
    assert sections(write, created, "", "Completed")[0]["lines"] == [
        "+first",
        "+second",
    ]


def test_command_retains_error_output() -> None:
    for name in ("bash", "pwsh"):
        tool = MthToolCallItem("c", name, {"command": "pwd"})
        assert sections(tool, None, "denied\nexit 1", "Failed") == [
            {"kind": "terminal", "title": "pwd", "lines": ["denied", "exit 1"]}
        ]
        assert sections(tool, None, "", "Completed")[0]["lines"] == ["No output"]
