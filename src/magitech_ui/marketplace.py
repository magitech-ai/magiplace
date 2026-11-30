"""Marketplace-backed Plugins page model.

ADR 0025 decision 6: Notion is the only connector ported; the other five
connectors stay explicit exclusions and are never offered for installation.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from magitech_ui.mcp_accounts import AccountView, McpAccounts

PORTED_CONNECTORS = frozenset({"notion"})


class MarketplaceError(Exception):
    """Marketplace operation failed with a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class ComponentRecord:
    """One marketplace component row."""

    id: str
    name: str
    version: str
    kind: str
    installed: bool = False


class Marketplace(Protocol):
    """Read/write seam over the official mth-components marketplace."""

    def discover(self) -> tuple[ComponentRecord, ...]: ...  # pragma: no cover

    def install(self, component_id: str) -> ComponentRecord: ...  # pragma: no cover

    def versions(self, component_id: str) -> tuple[str, ...]: ...  # pragma: no cover

    def bundle_detail(
        self, component_id: str
    ) -> dict[str, object]: ...  # pragma: no cover


DEFAULT_COMPONENTS = (
    ComponentRecord("notion", "Notion", "1.2.0", "connector"),
    ComponentRecord("linear", "Linear", "0.9.0", "connector"),
    ComponentRecord("feishu", "Feishu", "0.4.0", "connector"),
    ComponentRecord("ollama", "Ollama", "1.0.1", "provider"),
    ComponentRecord("pollinations", "Pollinations", "0.7.2", "provider"),
)


class InMemoryMarketplace:
    """Deterministic marketplace used by the UI and its probes."""

    def __init__(
        self, records: tuple[ComponentRecord, ...] = DEFAULT_COMPONENTS
    ) -> None:
        self._records = {record.id: record for record in records}

    def discover(self) -> tuple[ComponentRecord, ...]:
        return tuple(self._records.values())

    def install(self, component_id: str) -> ComponentRecord:
        record = self._records.get(component_id)
        if record is None:
            raise MarketplaceError(
                "COMPONENT_NOT_FOUND", f"unknown component: {component_id}"
            )
        installed = replace(record, installed=True)
        self._records[component_id] = installed
        return installed

    def versions(self, component_id: str) -> tuple[str, ...]:
        record = self._records.get(component_id)
        if record is None:
            raise MarketplaceError(
                "COMPONENT_NOT_FOUND", f"unknown component: {component_id}"
            )
        return (record.version,)

    def bundle_detail(self, component_id: str) -> dict[str, object]:
        record = self._records.get(component_id)
        if record is None:
            raise MarketplaceError(
                "COMPONENT_NOT_FOUND", f"unknown component: {component_id}"
            )
        return {
            "id": record.id,
            "name": record.name,
            "version": record.version,
            "kind": record.kind,
        }


class PluginsPageModel:
    """Presentation and permission rules for the Plugins page."""

    def __init__(
        self,
        marketplace: Marketplace,
        *,
        ported_connectors: frozenset[str] = PORTED_CONNECTORS,
        accounts: McpAccounts | None = None,
    ) -> None:
        self.marketplace = marketplace
        self.ported_connectors = ported_connectors
        self.accounts = accounts
        self.notices: list[str] = []

    def rows(self) -> list[dict[str, object]]:
        """Rows the page may render: only ported connectors plus other kinds."""
        rows: list[dict[str, object]] = []
        for record in self.marketplace.discover():
            if record.kind == "connector" and record.id not in self.ported_connectors:
                continue
            rows.append(
                {
                    "id": record.id,
                    "name": record.name,
                    "version": record.version,
                    "kind": record.kind,
                    "installed": record.installed,
                }
            )
        return rows

    def install(self, component_id: str) -> dict[str, object]:
        """Install a component, refusing non-ported connectors."""
        record = next(
            (row for row in self.marketplace.discover() if row.id == component_id), None
        )
        if record is None:
            raise MarketplaceError(
                "COMPONENT_NOT_FOUND", f"unknown component: {component_id}"
            )
        if record.kind == "connector" and component_id not in self.ported_connectors:
            raise MarketplaceError(
                "CONNECTOR_NOT_PORTED", f"connector {component_id} is not ported"
            )
        installed = self.marketplace.install(component_id)
        self.notices.append(f"installed {installed.id} {installed.version}")
        return {"id": installed.id, "version": installed.version, "installed": True}

    def refresh(self) -> list[dict[str, object]]:
        """Re-read the marketplace and append the refresh notice."""
        self.notices.append("refreshed")
        return self.rows()

    async def account_rows(self) -> list[dict[str, object]]:
        """Redacted account cards for the Plugins page."""
        if self.accounts is None:
            return []
        return [view.public() for view in await self.accounts.list()]

    async def account_action(self, action: str, server: str) -> dict[str, object]:
        """Run one Plugins-page account action."""
        if self.accounts is None:
            raise MarketplaceError(
                "MCP_ACCOUNTS_UNAVAILABLE", "no managed MCP service is mounted"
            )
        if action == "connect":
            view: AccountView = await self.accounts.connect(server)
        elif action == "cancel":
            view = await self.accounts.cancel(server)
        elif action == "sign-out":
            view = await self.accounts.sign_out(server)
        elif action == "retry":
            view = await self.accounts.retry(server)
        else:
            raise MarketplaceError("UNKNOWN_ACTION", f"unknown action: {action}")
        self.notices.append(f"{action} {server}")
        return view.public()
