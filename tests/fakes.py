"""Test-only in-memory doubles for marketplace and MCP account probes."""

from __future__ import annotations

from dataclasses import replace

from magiplace.marketplace import ComponentRecord, MarketplaceError
from magiplace.mcp_accounts import AccountView

DEFAULT_COMPONENTS = (
    ComponentRecord("linear", "Linear", "0.9.0", "connector"),
    ComponentRecord("feishu", "Feishu", "0.4.0", "connector"),
    ComponentRecord("ollama", "Ollama", "1.0.1", "provider"),
    ComponentRecord("pollinations", "Pollinations", "0.7.2", "provider"),
)


class InMemoryMarketplace:
    """Deterministic in-memory marketplace for tests."""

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


class InMemoryMcpAccounts:
    """Deterministic in-memory MCP account store for tests."""

    def __init__(self, servers: tuple[str, ...] = ()) -> None:
        self._views = {
            server: AccountView(server, "not-connected", f"mcp-client/{server}")
            for server in servers
        }

    def set_view(self, view: AccountView) -> None:
        self._views[view.server] = view

    async def list(self) -> tuple[AccountView, ...]:
        return tuple(self._views[server] for server in sorted(self._views))

    async def connect(self, server: str) -> AccountView:
        current = self._views[server]
        updated = replace(
            current,
            state="connecting",
            authorization_url=f"https://auth.test/{server}",
            message=None,
        )
        self._views[server] = updated
        return updated

    async def cancel(self, server: str) -> AccountView:
        current = self._views[server]
        updated = replace(
            current, state="not-connected", authorization_url=None, message=None
        )
        self._views[server] = updated
        return updated

    async def sign_out(self, server: str) -> AccountView:
        return await self.cancel(server)

    async def retry(self, server: str) -> AccountView:
        await self.cancel(server)
        return await self.connect(server)
