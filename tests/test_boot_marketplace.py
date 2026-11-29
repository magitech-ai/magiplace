"""Boot kernel and Plugins page model probes."""

from __future__ import annotations

import pytest

from magitech_ui.boot import BootError, BootKernel, BootPage, ModuleEntry
from magitech_ui.marketplace import (
    DEFAULT_COMPONENTS,
    InMemoryMarketplace,
    MarketplaceError,
    PluginsPageModel,
)


async def test_boot_kernel() -> None:
    page = BootPage()
    page.set_total(3)
    page.set_state("a", "active")
    assert page.total == 3 and page.states == {"a": "active"}
    page.fail("bad")
    assert page.failure == "bad"
    page.dispose()
    assert page.states == {}

    loaded: list[str] = []
    prefetched: list[str] = []

    async def _load(name: str) -> object:
        async def _inner() -> object:
            loaded.append(name)
            return name

        return _inner

    async def _prefetch(name: str) -> None:
        prefetched.append(name)

    entries = [
        ModuleEntry("a", immediately=True),
        ModuleEntry("b", required=False, immediately=True),
    ]
    kernel = BootKernel(
        entries,
        {"a": await _load("a"), "b": await _load("b")},
        prefetch=_prefetch,
        page=page,
    )
    manifest = await kernel.run()
    assert manifest.names == ("a", "b")
    assert sorted(prefetched) == ["a", "b"]
    assert sorted(loaded) == ["a", "b"]
    assert page.states == {"a": "active", "b": "active"}
    assert kernel.failures == {}

    async def _boom() -> object:
        raise RuntimeError("failed")

    optional = BootKernel(
        [
            ModuleEntry("optional", required=False),
            ModuleEntry("missing", required=False),
        ],
        {"optional": _boom},
    )
    assert (await optional.run()).names == ()
    assert optional.failures == {"optional": "failed", "missing": "missing loader"}

    required = BootKernel([ModuleEntry("must")], {})
    with pytest.raises(BootError, match="REQUIRED_ENTRY_FAILED"):
        await required.run()
    assert required.page.failure is not None


def test_marketplace_model() -> None:
    market = InMemoryMarketplace()
    assert len(market.discover()) == len(DEFAULT_COMPONENTS)
    assert market.install("notion").installed is True
    assert market.versions("notion") == ("1.2.0",)
    assert market.bundle_detail("notion") == {
        "id": "notion",
        "name": "Notion",
        "version": "1.2.0",
        "kind": "connector",
    }
    for method in (market.install, market.versions, market.bundle_detail):
        with pytest.raises(MarketplaceError, match="COMPONENT_NOT_FOUND"):
            method("nope")

    model = PluginsPageModel(market)
    ids = [row["id"] for row in model.rows()]
    assert ids == ["notion", "ollama", "pollinations"]
    assert model.install("notion")["installed"] is True
    assert model.notices == ["installed notion 1.2.0"]
    with pytest.raises(MarketplaceError, match="CONNECTOR_NOT_PORTED"):
        model.install("linear")
    with pytest.raises(MarketplaceError, match="COMPONENT_NOT_FOUND"):
        model.install("missing")
    assert [row["id"] for row in model.refresh()] == ids
    assert model.notices[-1] == "refreshed"
