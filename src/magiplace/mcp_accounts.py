"""Plugins-page view model for managed MCP server accounts.

The UI depends on a protocol, not on a concrete connector: a managed MCP
registry with OAuth lifecycle can be supplied by the host. Credential values
never enter a view, so a card can be rendered in any surface.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Protocol


@dataclass(frozen=True)
class AccountView:
    """Redacted status of one managed MCP server account."""

    server: str
    state: str
    credential_key: str
    authorization_url: str | None = None
    message: str | None = None

    @classmethod
    def from_view(cls, value: dict[str, Any]) -> AccountView:
        """Rebuild a redacted view from a host Remote response."""
        return cls(
            server=str(value["server"]),
            state=str(value["state"]),
            credential_key=str(value["credentialKey"]),
            authorization_url=(
                str(value["authorizationUrl"])
                if value.get("authorizationUrl") is not None
                else None
            ),
            message=str(value["message"]) if value.get("message") is not None else None,
        )

    def public(self) -> dict[str, object]:
        """The only shape the Plugins page renders."""
        view: dict[str, object] = {
            "server": self.server,
            "state": self.state,
            "credentialKey": self.credential_key,
        }
        if self.authorization_url is not None:
            view["authorizationUrl"] = self.authorization_url
        if self.message is not None:
            view["message"] = self.message
        return view


class McpAccounts(Protocol):
    """Read/write seam supplied by the host's managed MCP service."""

    async def list(self) -> tuple[AccountView, ...]: ...  # pragma: no cover

    async def connect(self, server: str) -> AccountView: ...  # pragma: no cover

    async def cancel(self, server: str) -> AccountView: ...  # pragma: no cover

    async def sign_out(self, server: str) -> AccountView: ...  # pragma: no cover

    async def retry(self, server: str) -> AccountView: ...  # pragma: no cover


class InMemoryMcpAccounts:
    """Deterministic account store for the UI and its probes."""

    def __init__(self, servers: tuple[str, ...] = ("mcp-notion",)) -> None:
        self._views = {
            server: AccountView(server, "not-connected", f"mcp-client/{server}")
            for server in servers
        }

    def set_view(self, view: AccountView) -> None:
        """Replace one account view; used by the host adapter and probes."""
        self._views[view.server] = view

    async def list(self) -> tuple[AccountView, ...]:
        """All account views, in stable server order."""
        return tuple(self._views[server] for server in sorted(self._views))

    async def connect(self, server: str) -> AccountView:
        """Start an authorization attempt."""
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
        """Cancel an attempt; an existing grant is untouched."""
        current = self._views[server]
        updated = replace(
            current, state="not-connected", authorization_url=None, message=None
        )
        self._views[server] = updated
        return updated

    async def sign_out(self, server: str) -> AccountView:
        """Delete the local grant."""
        return await self.cancel(server)

    async def retry(self, server: str) -> AccountView:
        """Cancel, drop the grant, then start a fresh attempt."""
        await self.cancel(server)
        return await self.connect(server)


class McpContractAccounts:
    """McpAccounts implementation over the versioned host contract."""

    def __init__(self, contract: Any, principal: Any) -> None:
        self.contract = contract
        self.principal = principal

    async def list(self) -> tuple[AccountView, ...]:
        result = await self.contract.invoke(self.principal, "mcp.accounts.list")
        return tuple(AccountView.from_view(view) for view in result["accounts"])

    async def _action(self, action: str, server: str) -> AccountView:
        result = await self.contract.invoke(
            self.principal,
            "mcp.accounts.action",
            {"action": action, "server": server},
        )
        return AccountView.from_view(result["account"])

    async def connect(self, server: str) -> AccountView:
        return await self._action("connect", server)

    async def cancel(self, server: str) -> AccountView:
        return await self._action("cancel", server)

    async def sign_out(self, server: str) -> AccountView:
        return await self._action("sign-out", server)

    async def retry(self, server: str) -> AccountView:
        return await self._action("retry", server)


__all__ = [
    "AccountView",
    "InMemoryMcpAccounts",
    "McpAccounts",
    "McpContractAccounts",
]
