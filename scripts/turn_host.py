"""Disposable model and tool for check_shell.py --turn. Never loaded by Magiplace."""

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

from magimoire.llm.service import MockLlmAdapter
from magimoire.tools.schema import define_tool

from magiplace import cli
from magiplace.cli import default_contract


class NotesModel(MockLlmAdapter):
    step = 0

    async def stream(self, options):
        if options.get("purpose") == "session-title":
            async for chunk in super().stream(options):
                yield chunk
            return
        self.step += 1
        if self.step in (1, 3, 5):
            blocks = [
                {
                    "type": "reasoning",
                    "text": "**Check the notes**\n\nInspect the file.",
                },
                {"type": "text", "text": "I’ll check."},
                {
                    "type": "tool-call",
                    "name": "inspect_notes",
                    "id": f"notes-{self.step}",
                    "arguments": '{"path":"notes.md","tool_use_reason":"Verify the release date."}',
                },
            ]
            reason = "tool-calls"
        elif self.step == 7:
            blocks = [
                {
                    "type": "tool-call",
                    "name": "read_file",
                    "id": "read-source",
                    "arguments": '{"path":"notes.md"}',
                },
                {
                    "type": "tool-call",
                    "name": "grep",
                    "id": "find-source",
                    "arguments": '{"pattern":"Item","include":"notes.md","tool_use_reason":"Find entries to revise."}',
                },
            ]
            reason = "tool-calls"
        elif self.step == 8:
            blocks = [
                {
                    "type": "tool-call",
                    "name": "edit_file",
                    "id": "edit-source",
                    "arguments": '{"path":"notes.md","target":"Item <b>1</b>","replacement":"Revised"}',
                },
                {
                    "type": "tool-call",
                    "name": "bash",
                    "id": "show-output",
                    "arguments": '{"command":"printf verified"}',
                },
            ]
            reason = "tool-calls"
        elif self.step == 10:
            yield {"type": "block-start", "index": 0, "blockType": "text"}
            yield {"type": "text-delta", "index": 0, "text": "Partial answer"}
            signal = options["signal"]
            cancelled = asyncio.Event()
            dispose = signal.on_abort(cancelled.set)
            try:
                await asyncio.wait_for(cancelled.wait(), timeout=30)
                signal.throw_if_aborted()
            finally:
                dispose()
            return
        elif self.step == 4:
            blocks = [
                {
                    "type": "text",
                    "text": "\n\n".join(
                        f"Section {i} of the report." for i in range(60)
                    ),
                }
            ]
            reason = "stop"
        else:
            blocks = [
                {"type": "reasoning", "text": "Review the result"},
                {"type": "text", "text": "The notes are ready."},
            ]
            reason = "stop"
        for index, block in enumerate(blocks):
            kind = block["type"]
            yield {"type": "block-start", "index": index, "blockType": kind}
            if "text" in block:
                text = block["text"]
                if (self.step, kind) in ((1, "reasoning"), (2, "text")):
                    prefix, text = text[:9], text[9:]
                    yield {"type": f"{kind}-delta", "index": index, "text": prefix}
                    async with asyncio.timeout(30):
                        while not (Path.home() / f"continue-{kind}").exists():
                            await asyncio.sleep(0.05)
                yield {"type": f"{kind}-delta", "index": index, "text": text}
            yield {"type": "block-end", "index": index, "block": block}
        yield {"type": "finish", "reason": {"kind": reason}}


def offline_contract(profile):
    contract = default_contract(profile)
    transport = contract.transport
    context = transport.context

    async def lookup(args, run):
        assert args["path"] == "notes.md"
        # Hold the tool until the client has observed it. Cancellation must
        # arrive through the host's actual AbortSignal, even on slower Qt runs.
        async with asyncio.timeout(20):
            if run["callId"] == "notes-3":
                stopped = asyncio.Event()
                dispose = run["signal"].on_abort(stopped.set)
                try:
                    await stopped.wait()
                finally:
                    dispose()
            else:
                release = Path.home() / run["callId"]
                while not release.exists():
                    await asyncio.sleep(0.05)
        return "Release notes verified"

    context.tools.register(
        define_tool(
            name="inspect_notes",
            description="Inspect release notes",
            parameters={"path": {"type": "string"}},
            execute=lookup,
        )
    )
    context.llm.register_adapter(["mock"], NotesModel())
    invoke = transport.call

    async def local_catalog(method, params):
        if method == "skills/list":
            return {
                "skills": [{"name": "review", "description": "Review release notes"}]
            }
        if method == "llm/providers/list":
            return {"providers": [{"id": "mock", "name": "Offline"}]}
        if method == "llm/models/list":
            return {"models": [{"id": "mock", "name": "Mock"}]}
        return await invoke(method, params)

    transport.call = local_catalog
    return contract


if __name__ == "__main__":
    launcher = sys.argv.pop(1)
    with patch.object(cli, "default_contract", offline_contract):
        (cli.serve_desktop if launcher == "magi-desktop" else cli.serve_web)()
