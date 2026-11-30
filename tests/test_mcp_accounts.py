"""Plugins-page managed-MCP account card probes."""

from __future__ import annotations

import pytest

from magitech_ui.marketplace import (
    InMemoryMarketplace,
    MarketplaceError,
    PluginsPageModel,
)
from magitech_ui.mcp_accounts import AccountView, InMemoryMcpAccounts


def test_account_view_redaction() -> None:
    view = AccountView(
        "notion", "connecting", "mcp-client/notion", "https://auth.test/1"
    )
    public = view.public()
    assert public == {
        "server": "notion",
        "state": "connecting",
        "credentialKey": "mcp-client/notion",
        "authorizationUrl": "https://auth.test/1",
    }
    assert "message" not in public
    assert (
        AccountView("notion", "error", "k", message="bad").public()["message"] == "bad"
    )


async def test_in_memory_lifecycle() -> None:
    accounts = InMemoryMcpAccounts(("beta", "alpha"))
    assert [view.server for view in await accounts.list()] == ["alpha", "beta"]
    connecting = await accounts.connect("alpha")
    assert connecting.state == "connecting"
    assert connecting.authorization_url == "https://auth.test/alpha"
    assert (await accounts.cancel("alpha")).state == "not-connected"
    assert (await accounts.sign_out("alpha")).state == "not-connected"
    assert (await accounts.retry("alpha")).state == "connecting"


async def test_model_account_actions() -> None:
    accounts = InMemoryMcpAccounts()
    model = PluginsPageModel(InMemoryMarketplace(), accounts=accounts)
    assert (await model.account_rows())[0]["state"] == "not-connected"
    assert (await model.account_action("connect", "mcp-notion"))[
        "state"
    ] == "connecting"
    assert (await model.account_action("cancel", "mcp-notion"))[
        "state"
    ] == "not-connected"
    assert (await model.account_action("retry", "mcp-notion"))["state"] == "connecting"
    assert (await model.account_action("sign-out", "mcp-notion"))[
        "state"
    ] == "not-connected"
    assert model.notices[-1] == "sign-out mcp-notion"
    with pytest.raises(MarketplaceError, match="UNKNOWN_ACTION"):
        await model.account_action("nope", "mcp-notion")

    without = PluginsPageModel(InMemoryMarketplace())
    assert await without.account_rows() == []
    with pytest.raises(MarketplaceError, match="MCP_ACCOUNTS_UNAVAILABLE"):
        await without.account_action("connect", "mcp-notion")


class RecordingContract:
    def __init__(self) -> None:
        self.calls: list[tuple[object, str, dict[str, object]]] = []
        self.account = {
            "server": "notion",
            "state": "connected",
            "credentialKey": "mcp-client/notion",
        }

    async def invoke(
        self, principal: object, method: str, params: dict[str, object] | None = None
    ) -> dict[str, object]:
        self.calls.append((principal, method, dict(params or {})))
        if method == "mcp.accounts.list":
            return {"accounts": [self.account]}
        return {"account": self.account}


async def test_contract_accounts() -> None:
    from magitech_ui.mcp_accounts import McpContractAccounts

    contract = RecordingContract()
    principal = object()
    accounts = McpContractAccounts(contract, principal)
    views = await accounts.list()
    assert views[0].server == "notion"
    assert views[0].authorization_url is None
    assert views[0].message is None
    for name, action in (
        ("connect", "connect"),
        ("cancel", "cancel"),
        ("sign_out", "sign-out"),
        ("retry", "retry"),
    ):
        view = await getattr(accounts, name)("notion")
        assert view.state == "connected"
        assert contract.calls[-1][1:] == (
            "mcp.accounts.action",
            {"action": action, "server": "notion"},
        )

    contract.account = {
        "server": "notion",
        "state": "connecting",
        "credentialKey": "mcp-client/notion",
        "authorizationUrl": "https://auth.test/1",
        "message": "waiting",
    }
    view = (await accounts.list())[0]
    assert view.authorization_url == "https://auth.test/1"
    assert view.message == "waiting"
