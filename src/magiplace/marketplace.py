"""Marketplace-backed Plugins page model.

D-046: dsh connectors are out of scope; Composio is the connector strategy.
The marketplace therefore offers only provider-kind components by default.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Protocol

from magirunes.index import load_index

from magiplace.contract import HostContract, Principal
from magiplace.mcp_accounts import AccountView, McpAccounts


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
    """Read/write seam over the official magirunes marketplace."""

    def discover(self) -> tuple[ComponentRecord, ...]: ...  # pragma: no cover

    def install(self, component_id: str) -> ComponentRecord: ...  # pragma: no cover

    def versions(self, component_id: str) -> tuple[str, ...]: ...  # pragma: no cover

    def bundle_detail(
        self, component_id: str
    ) -> dict[str, object]: ...  # pragma: no cover


DEFAULT_COMPONENTS = (
    ComponentRecord("linear", "Linear", "0.9.0", "connector"),
    ComponentRecord("feishu", "Feishu", "0.4.0", "connector"),
    ComponentRecord("ollama", "Ollama", "1.0.1", "provider"),
    ComponentRecord("pollinations", "Pollinations", "0.7.2", "provider"),
)


def magirunes_index_components() -> list[dict[str, str]]:
    """Read real component metadata shipped in ``magirunes`` ``index.json``."""
    raw = load_index()
    entries: list[dict[str, str]] = []
    for category, mapping in raw.items():
        if not isinstance(mapping, dict):
            continue
        for comp_id, info in mapping.items():
            if not isinstance(info, dict):
                continue
            entries.append(
                {
                    "id": str(comp_id),
                    "name": str(comp_id),
                    "category": str(category),
                    "version": str(info.get("version", "")),
                    "description": str(info.get("description", "")),
                }
            )
    return entries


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


class HostMarketplace:
    """Host-backed marketplace over the contract's ``plugins/*`` surface.

    Active only when the transport exposes controllers with a mounted plugin
    manager (an ``magirunes.plugin_manager.component:apply`` profile row);
    otherwise the page keeps its deterministic in-memory marketplace.
    """

    def __init__(self, contract: HostContract, principal: Principal) -> None:
        self.contract = contract
        self.principal = principal
        self.bundles: tuple[dict[str, Any], ...] = ()

    async def refresh(self) -> tuple[dict[str, Any], ...]:
        result = await self.contract.invoke(self.principal, "plugins.list")
        bundles = result.get("bundles", []) if isinstance(result, dict) else []
        self.bundles = tuple(row for row in bundles if isinstance(row, dict))
        return self.bundles

    async def install(self, spec: str) -> dict[str, Any]:
        result = await self.contract.invoke(
            self.principal, "plugins.install", {"spec": spec}
        )
        return dict(result) if isinstance(result, dict) else {}

    async def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        method = "plugins.enable" if enabled else "plugins.disable"
        result = await self.contract.invoke(self.principal, method, {"name": name})
        return dict(result) if isinstance(result, dict) else {}

    async def remove(self, name: str) -> dict[str, Any]:
        result = await self.contract.invoke(
            self.principal, "plugins.remove", {"name": name}
        )
        return dict(result) if isinstance(result, dict) else {}

    async def detail(self, name: str) -> dict[str, Any]:
        result = await self.contract.invoke(
            self.principal, "plugins.detail", {"name": name}
        )
        return dict(result) if isinstance(result, dict) else {}

    def rows(self) -> list[dict[str, object]]:
        """Page rows derived from the last host refresh."""
        return [
            {
                "id": str(bundle.get("name", "")),
                "name": str(bundle.get("title") or bundle.get("name", "")),
                "version": str(bundle.get("version", "") or ""),
                "kind": str(bundle.get("kind", "extension")),
                "installed": bool(bundle.get("installed")),
                "enabled": bool(bundle.get("enabled")),
                "removable": bool(bundle.get("removable")),
                "managed": True,
            }
            for bundle in self.bundles
        ]


def host_marketplace_from_transport(
    contract: HostContract, principal: Principal
) -> HostMarketplace | None:
    """Build a host marketplace when the transport owns a plugin manager."""
    controllers = getattr(contract.transport, "controllers", None)
    ctx = getattr(controllers, "ctx", None)
    if ctx is None or ctx.get("pluginManager", None, strict=False) is None:
        return None
    return HostMarketplace(contract, principal)


class PluginsPageModel:
    """Presentation and permission rules for the Plugins page."""

    def __init__(
        self,
        marketplace: Marketplace | None = None,
        *,
        ported_connectors: frozenset[str] = frozenset(),
        accounts: McpAccounts | None = None,
        host: HostMarketplace | None = None,
    ) -> None:
        self.marketplace = marketplace
        self.ported_connectors = ported_connectors
        self.accounts = accounts
        self.host = host
        self.host_rows: list[dict[str, object]] | None = None
        self.notices: list[str] = []

    def rows(self) -> list[dict[str, object]]:
        """Rows the page may render: only ported connectors plus other kinds."""
        if self.host is not None:
            return list(self.host_rows or [])
        if self.marketplace is None:
            return []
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
        if self.marketplace is None:
            raise MarketplaceError(
                "PLUGIN_MANAGER_UNAVAILABLE",
                "no marketplace or plugin manager is mounted",
            )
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

    async def refresh_host(self) -> list[dict[str, object]]:
        """Re-read the host plugin manager and refresh the cached rows."""
        if self.host is None:
            raise MarketplaceError(
                "PLUGIN_MANAGER_UNAVAILABLE", "no plugin manager is mounted"
            )
        await self.host.refresh()
        self.host_rows = self.host.rows()
        self.notices.append("refreshed")
        return self.host_rows

    async def install_host(self, spec: str) -> dict[str, object]:
        """Install one bundle spec through the host plugin manager."""
        if self.host is None:
            raise MarketplaceError(
                "PLUGIN_MANAGER_UNAVAILABLE", "no plugin manager is mounted"
            )
        result = await self.host.install(spec)
        self.notices.append(f"installed {spec}")
        await self.refresh_host()
        return result

    async def set_host_enabled(self, name: str, enabled: bool) -> dict[str, object]:
        """Enable or disable one host bundle."""
        if self.host is None:
            raise MarketplaceError(
                "PLUGIN_MANAGER_UNAVAILABLE", "no plugin manager is mounted"
            )
        result = await self.host.set_enabled(name, enabled)
        self.notices.append(f"{'enabled' if enabled else 'disabled'} {name}")
        await self.refresh_host()
        return result

    async def remove_host(self, name: str) -> dict[str, object]:
        """Remove one host bundle."""
        if self.host is None:
            raise MarketplaceError(
                "PLUGIN_MANAGER_UNAVAILABLE", "no plugin manager is mounted"
            )
        result = await self.host.remove(name)
        self.notices.append(f"removed {name}")
        await self.refresh_host()
        return result

    async def host_detail(self, name: str) -> dict[str, object]:
        """Read one host bundle detail document."""
        if self.host is None:
            raise MarketplaceError(
                "PLUGIN_MANAGER_UNAVAILABLE", "no plugin manager is mounted"
            )
        return await self.host.detail(name)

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
