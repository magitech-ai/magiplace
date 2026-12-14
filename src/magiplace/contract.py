"""Versioned, fail-closed host-facing contract shared by both UIs.

ADR 0025 decision 4: every call carries an explicit principal, there is no
implicit fallback, and an unknown method or principal fails closed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

API_VERSION = "1.0"
PRINCIPAL_KINDS = ("owner", "guest", "service")

_METHOD_MAP = {
    "session.list": "session_list",
    "session.get": "session_get",
    "session.create": "session_create",
    "session.close": "session_close",
    "session.prompt": "session_prompt",
    "session.cancel": "session_cancel",
    "session.events": "session_events",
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
    "workspace.stat": "workspace_stat",
    "workspace.read": "workspace_read",
    "workspace.readBinary": "workspace/readBinary",
    "workspace.list": "workspace_list",
    "workspace.search": "workspace/search",
    "subagent.setLimits": "subagent/setLimits",
    "agentLoop.setMaxParallel": "agentLoop/setMaxParallel",
    "shell.setLimits": "shell/setLimits",
    "workspace.changes": "workspace/changes",
    "workspace.changes.close": "workspace/changes/close",
    "workspace.changes.events": "workspace/changes/events",
    "workspace.diff": "workspace/diff",
    "job.list": "job_list",
    "job.get": "job_get",
    "job.read": "job_read",
    "job.kill": "job_kill",
    "subagent.list": "subagent/list",
    "team.task.list": "team/task/list",
    "team.setEnabled": "team/setEnabled",
    "settings.get": "settings_get",
    "settings.set": "settings_set",
    "terminal.open": "terminal_open",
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
    """Transport over the harness's remote controller service."""

    def __init__(self, controllers: Any) -> None:
        self.controllers = controllers
        self.context = getattr(controllers, "ctx", None)

    async def call(self, method: str, params: Mapping[str, Any]) -> Any:
        handlers = getattr(self.controllers, "handlers", None)
        target = method
        if isinstance(handlers, Mapping) and target not in handlers:
            slash_target = target.replace("_", "/")
            if slash_target in handlers:
                target = slash_target
        return await self.controllers.call(target, dict(params))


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
