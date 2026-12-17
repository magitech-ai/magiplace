"""Versioned, fail-closed host-facing contract shared by both UIs.

ADR 0025 decision 4: every call carries an explicit principal, there is no
implicit fallback, and an unknown method or principal fails closed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from magimoire.llm.assembler import BlockAssembler

API_VERSION = "1.0"
PRINCIPAL_KINDS = ("owner", "guest", "service")

_METHOD_MAP = {
    "session.list": "session/list",
    "session.get": "session/get",
    "session.create": "session/create",
    "session.close": "session/close",
    "session.prompt": "session/prompt",
    "session.cancel": "session/cancel",
    "session.events": "session/events",
    "session.fork": "session/fork",
    "session.history": "session/history",
    "session.rename": "session/rename",
    "workspace.pinSession": "workspace/pinSession",
    "workspace.unpinSession": "workspace/unpinSession",
    "workspace.archiveSession": "workspace/archiveSession",
    "workspace.unarchiveSession": "workspace/unarchiveSession",
    "deliverables.list": "deliverables/list",
    "workflow.list": "workflow/list",
    "workflow.cancel": "workflow/cancel",
    "session.export": "session/export",
    "present.host": "present/host",
    "present.open": "present/open",
    "feedback.record": "feedback/record",
    "recommendations.list": "recommendations/list",
    "agentPreset.catalog": "agentPreset/catalog",
    "agentPreset.select": "agentPreset/select",
    "agentPreset.current": "agentPreset/current",
    "account.status": "account/status",
    "account.authorizeUrl": "account/authorizeUrl",
    "account.complete": "account/complete",
    "account.refresh": "account/refresh",
    "account.signOut": "account/signOut",
    "workspace.stat": "workspace/stat",
    "workspace.read": "workspace/read",
    "workspace.readBinary": "workspace/readBinary",
    "workspace.list": "workspace/list",
    "workspace.search": "workspace/search",
    "subagent.setLimits": "subagent/setLimits",
    "agentLoop.setMaxParallel": "agentLoop/setMaxParallel",
    "shell.setLimits": "shell/setLimits",
    "workspace.changes": "workspace/changes",
    "workspace.changes.close": "workspace/changes/close",
    "workspace.changes.events": "workspace/changes/events",
    "workspace.diff": "workspace/diff",
    "job.list": "job/list",
    "job.get": "job/get",
    "job.read": "job/read",
    "job.kill": "job/kill",
    "subagent.list": "subagent/list",
    "team.task.list": "team/task/list",
    "team.setEnabled": "team/setEnabled",
    "settings.get": "settings/get",
    "settings.set": "settings/set",
    "terminal.open": "terminal/open",
    "terminal.read": "terminal/read",
    "terminal.write": "terminal/write",
    "terminal.reconnect": "terminal/reconnect",
    "terminal.close": "terminal/close",
    "mcp.accounts.list": "mcp/accounts/list",
    "mcp.accounts.action": "mcp/accounts/action",
    "plugins.list": "plugins/list",
    "plugins.install": "plugins/install",
    "plugins.enable": "plugins/enable",
    "plugins.disable": "plugins/disable",
    "plugins.remove": "plugins/remove",
    "plugins.detail": "plugins/detail",
    "schedule.list": "schedule/list",
    "schedule.create": "schedule/create",
    "schedule.edit": "schedule/edit",
    "schedule.run": "schedule/run",
    "goal.get": "goal/get",
    "goal.apply": "goal/apply",
    "plan.status": "plan/status",
    "plan.set": "plan/set",
    "permission.catalog": "permission/catalog",
    "permission.set": "permission/set",
    "host.capabilities": "host/capabilities",
    "pluginInventory.list": "pluginInventory/list",
    "approval.decide": "approval/decide",
    "question.answer": "question/answer",
    "interactions.list": "interactions/list",
    "liveshare.shares.list": "liveshare/shares/list",
    "liveshare.shares.create": "liveshare/shares/create",
    "liveshare.shares.update": "liveshare/shares/update",
    "liveshare.shares.remove": "liveshare/shares/remove",
    "liveshare.shares.access": "liveshare/shares/access",
    "llm.providers.list": "llm/providers/list",
    "llm.models.list": "llm/models/list",
    "llm.configurableProviders.list": "llm/configurable-providers/list",
    "llm.providers.configure": "llm/providers/configure",
    "llm.providers.remove": "llm/providers/remove",
    "llm.discoverModels": "llm/discover-models",
    "skills.list": "skills/list",
    "commands.list": "commands/list",
    "commands.invoke": "commands/invoke",
    "credentials.describe": "credentials/describe",
    "credentials.set": "credentials/set",
    "credentials.unset": "credentials/unset",
    "actionCards.view": "actionCards/view",
    "actionCards.act": "actionCards/act",
    "session.stats": "session/stats",
    "openIn.apps": "openIn/apps",
    "openIn.launch": "openIn/launch",
    "inspector.runtime": "inspector/runtime",
    "inspector.session": "inspector/session",
    "worktree.list": "worktree/list",
    "worktree.create": "worktree/create",
    "worktree.enter": "worktree/enter",
    "worktree.exit": "worktree/exit",
    "worktree.remove": "worktree/remove",
    "forge.status": "forge/status",
    "forge.rerunChecks": "forge/rerunChecks",
    "voice.status": "voice/status",
    "voice.transcribe": "voice/transcribe",
    "voice.speak": "voice/speak",
    "timeline.state": "timeline/state",
    "timeline.annotate": "timeline/annotate",
}


class HostError(Exception):
    """A contract-level rejection with a stable machine code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class Principal:
    """The explicit caller identity attached to every host-facing call."""

    kind: str
    id: str = ""

    def __post_init__(self) -> None:
        if self.kind not in PRINCIPAL_KINDS:
            raise HostError("INVALID_PRINCIPAL", f"unknown principal kind: {self.kind}")

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "id": self.id}


class HostTransport(Protocol):
    """Transport boundary behind the contract."""

    async def call(
        self, method: str, params: Mapping[str, Any]
    ) -> Any: ...  # pragma: no cover


class InProcessTransport:
    """Transport over the harness's remote dispatch service."""

    def __init__(self, dispatch: Any, context: Any = None) -> None:
        self.dispatch = dispatch
        self.context = context
        self._live: dict[str, tuple[str, BlockAssembler]] = {}

    def observe_stream(self, payload: dict[str, Any]) -> None:
        """Keep one transient model attempt per session, shared by its viewers."""
        session_id = payload["agent"].session.id
        frame = payload["frame"]
        attempt = frame["attemptId"]
        if frame["type"] == "start":
            self._live[session_id] = (attempt, BlockAssembler())
            return
        current = self._live.get(session_id)
        if current is None or current[0] != attempt:
            return
        if frame["type"] == "end":
            del self._live[session_id]
        else:
            current[1].push(frame["chunk"])

    async def call(self, method: str, params: Mapping[str, Any]) -> Any:
        result = await self.dispatch.call(method, dict(params))
        # Owner-only transient preview, attached after dispatch. The durable
        # read above has already run; preview blocks carry text/reasoning
        # only (never tool arguments). Direct transport.call callers may
        # omit principal/sessionId — treat those as non-owner.
        principal = params.get("principal")
        kind = principal.get("kind") if isinstance(principal, dict) else None
        session_id = params.get("sessionId")
        current = self._live.get(session_id) if isinstance(session_id, str) else None
        if method == "session/events" and kind == "owner" and current is not None:
            return {**result, "preview": current[1].interrupted_blocks()}
        if (
            method == "session/list"
            and self.context is not None
            and params["principal"]["kind"] == "owner"
            and result["sessions"]
        ):
            titles = await self._cached_titles(set(result["sessions"]))
            return {**result, "titles": titles}
        return result

    async def _cached_titles(self, listed: set[str]) -> dict[str, str]:
        """Join only approved IDs to lifecycle-checked headers, never chat histories."""
        storage = self.context.get("sessionPersistence", None, strict=False)
        projections = self.context.get("sessionProjectionCache", None, strict=False)
        backend = getattr(storage, "backend", None)
        cache = getattr(projections, "cache", None)
        if backend is None or cache is None:
            return {}
        try:
            headers = await asyncio.to_thread(backend.list)
        except Exception:  # noqa: BLE001 - optional labels must not hide the list
            return {}
        titles = {}
        for item in headers:
            try:
                header = item.header
                session_id = header["id"]
                if session_id not in listed:
                    continue
                snapshot = cache.cached_snapshot(header, ["title"])
                title = snapshot["values"].get("title") if snapshot else None
            except Exception:  # noqa: BLE001 - skip only the malformed hint
                continue
            if isinstance(title, str) and title.strip():
                titles[session_id] = title.strip()
        return titles


class HostContract:
    """Single explicit entry point for host-facing UI calls."""

    def __init__(
        self,
        transport: HostTransport,
        *,
        version: str = API_VERSION,
    ) -> None:
        self.transport = transport
        self.version = version

    @property
    def methods(self) -> tuple[str, ...]:
        return tuple(sorted(_METHOD_MAP))

    async def invoke(
        self,
        principal: Principal,
        method: str,
        params: Mapping[str, Any] | None = None,
    ) -> Any:
        if self.version != API_VERSION:
            raise HostError(
                "VERSION_MISMATCH", f"unsupported contract version: {self.version}"
            )
        if not isinstance(principal, Principal):
            raise HostError("MISSING_PRINCIPAL", "an explicit principal is required")
        target = _METHOD_MAP.get(method)
        if target is None:
            raise HostError("UNKNOWN_METHOD", f"unknown host method: {method}")
        call_params = dict(params) if params else {}
        # The verified principal always wins: caller params may not spoof it.
        call_params["principal"] = principal.as_dict()
        return await self.transport.call(target, call_params)
