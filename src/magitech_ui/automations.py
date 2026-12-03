"""Host-backed automations over the contract's ``schedule/*`` surface.

Active only when the transport exposes controllers with a mounted schedule
service (a ``magitech_harness.schedule.engine:ScheduleService`` profile row);
otherwise the Automations page shows an honest unavailable state instead of a
local-only list that silently persists to UI settings.
"""

from __future__ import annotations

from typing import Any

from magitech_ui.contract import HostContract, Principal


class AutomationsHost:
    """Host-backed schedule model over the ``schedule/*`` methods."""

    def __init__(self, contract: HostContract, principal: Principal) -> None:
        self.contract = contract
        self.principal = principal
        self.tasks: list[dict[str, Any]] | None = None

    async def refresh(self) -> list[dict[str, Any]]:
        result = await self.contract.invoke(self.principal, "schedule.list")
        tasks = result.get("tasks", []) if isinstance(result, dict) else []
        self.tasks = [dict(task) for task in tasks if isinstance(task, dict)]
        return self.tasks

    async def create(
        self, name: str, instruction: str, cron: str, timezone: str
    ) -> dict[str, Any]:
        timing: dict[str, Any] = {"kind": "cron", "expression": cron}
        if timezone:
            timing["time_zone"] = timezone
        result = await self.contract.invoke(
            self.principal,
            "schedule.create",
            {"name": name, "instruction": instruction, "timing": timing},
        )
        return dict(result.get("task", {})) if isinstance(result, dict) else {}

    async def update(
        self, task_id: str, title: str, instruction: str, cron: str, timezone: str
    ) -> dict[str, Any]:
        timing: dict[str, Any] = {"kind": "cron", "expression": cron}
        if timezone:
            timing["time_zone"] = timezone
        result = await self.contract.invoke(
            self.principal,
            "schedule.edit",
            {
                "taskId": task_id,
                "action": "update",
                "patch": {"title": title, "prompt": instruction, "timing": timing},
            },
        )
        return dict(result.get("task", {})) if isinstance(result, dict) else {}

    async def set_active(self, task_id: str, active: bool) -> dict[str, Any]:
        result = await self.contract.invoke(
            self.principal,
            "schedule.edit",
            {"taskId": task_id, "action": "resume" if active else "pause"},
        )
        return dict(result.get("task", {})) if isinstance(result, dict) else {}

    async def delete(self, task_id: str) -> dict[str, Any]:
        result = await self.contract.invoke(
            self.principal,
            "schedule.edit",
            {"taskId": task_id, "action": "delete"},
        )
        return dict(result) if isinstance(result, dict) else {}

    async def run(self, task_id: str) -> dict[str, Any]:
        result = await self.contract.invoke(
            self.principal, "schedule.run", {"taskId": task_id}
        )
        return dict(result) if isinstance(result, dict) else {}


def automations_host_from_transport(
    contract: HostContract, principal: Principal
) -> AutomationsHost | None:
    """Build a host automations model when the transport owns a schedule."""
    controllers = getattr(contract.transport, "controllers", None)
    ctx = getattr(controllers, "ctx", None)
    if ctx is None or ctx.get("schedule", None, strict=False) is None:
        return None
    return AutomationsHost(contract, principal)
