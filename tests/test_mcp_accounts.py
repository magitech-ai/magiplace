"""Plugins-page managed-MCP account card probes."""

from __future__ import annotations

import pytest

from magiplace.marketplace import (
    MarketplaceError,
    PluginsPageModel,
)
from magiplace.mcp_accounts import AccountView
from tests.fakes import InMemoryMarketplace, InMemoryMcpAccounts


def test_account_view_redaction() -> None:
    view = AccountView("demo", "connecting", "mcp-client/demo", "https://auth.test/1")
    public = view.public()
    assert public == {
        "server": "demo",
        "state": "connecting",
        "credentialKey": "mcp-client/demo",
        "authorizationUrl": "https://auth.test/1",
    }
    assert "message" not in public
    assert AccountView("demo", "error", "k", message="bad").public()["message"] == "bad"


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
    accounts = InMemoryMcpAccounts(("mcp-demo",))
    model = PluginsPageModel(InMemoryMarketplace(), accounts=accounts)
    assert (await model.account_rows())[0]["state"] == "not-connected"
    assert (await model.account_action("connect", "mcp-demo"))["state"] == "connecting"
    assert (await model.account_action("cancel", "mcp-demo"))[
        "state"
    ] == "not-connected"
    assert (await model.account_action("retry", "mcp-demo"))["state"] == "connecting"
    assert (await model.account_action("sign-out", "mcp-demo"))[
        "state"
    ] == "not-connected"
    assert model.notices[-1] == "sign-out mcp-demo"
    with pytest.raises(MarketplaceError, match="UNKNOWN_ACTION"):
        await model.account_action("nope", "mcp-demo")

    without = PluginsPageModel(InMemoryMarketplace())
    assert await without.account_rows() == []
    with pytest.raises(MarketplaceError, match="MCP_ACCOUNTS_UNAVAILABLE"):
        await without.account_action("connect", "mcp-demo")


class RecordingContract:
    def __init__(self) -> None:
        self.calls: list[tuple[object, str, dict[str, object]]] = []
        self.account = {
            "server": "demo",
            "state": "connected",
            "credentialKey": "mcp-client/demo",
        }

    async def invoke(
        self, principal: object, method: str, params: dict[str, object] | None = None
    ) -> dict[str, object]:
        self.calls.append((principal, method, dict(params or {})))
        if method == "mcp.accounts.list":
            return {"accounts": [self.account]}
        return {"account": self.account}


async def test_contract_accounts() -> None:
    from magiplace.mcp_accounts import McpContractAccounts

    contract = RecordingContract()
    principal = object()
    accounts = McpContractAccounts(contract, principal)
    views = await accounts.list()
    assert views[0].server == "demo"
    assert views[0].authorization_url is None
    assert views[0].message is None
    for name, action in (
        ("connect", "connect"),
        ("cancel", "cancel"),
        ("sign_out", "sign-out"),
        ("retry", "retry"),
    ):
        view = await getattr(accounts, name)("demo")
        assert view.state == "connected"
        assert contract.calls[-1][1:] == (
            "mcp.accounts.action",
            {"action": action, "server": "demo"},
        )

    contract.account = {
        "server": "demo",
        "state": "connecting",
        "credentialKey": "mcp-client/demo",
        "authorizationUrl": "https://auth.test/1",
        "message": "waiting",
    }
    view = (await accounts.list())[0]
    assert view.authorization_url == "https://auth.test/1"
    assert view.message == "waiting"
