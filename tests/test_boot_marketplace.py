"""Boot kernel and Plugins page model probes."""

from __future__ import annotations

import pytest

from magiplace.marketplace import (
    MarketplaceError,
    PluginsPageModel,
)
from tests.fakes import DEFAULT_COMPONENTS, InMemoryMarketplace


def test_marketplace_model() -> None:
    market = InMemoryMarketplace()
    assert len(market.discover()) == len(DEFAULT_COMPONENTS)
    assert market.install("ollama").installed is True
    assert market.versions("ollama") == ("1.0.1",)
    assert market.bundle_detail("ollama") == {
        "id": "ollama",
        "name": "Ollama",
        "version": "1.0.1",
        "kind": "provider",
    }
    for method in (market.install, market.versions, market.bundle_detail):
        with pytest.raises(MarketplaceError, match="COMPONENT_NOT_FOUND"):
            method("nope")

    model = PluginsPageModel(market)
    ids = [row["id"] for row in model.rows()]
    assert ids == ["ollama", "pollinations"]
    assert model.install("ollama")["installed"] is True
    assert model.notices == ["installed ollama 1.0.1"]
    with pytest.raises(MarketplaceError, match="CONNECTOR_NOT_PORTED"):
        model.install("linear")
    with pytest.raises(MarketplaceError, match="COMPONENT_NOT_FOUND"):
        model.install("missing")
    assert [row["id"] for row in model.refresh()] == ids
    assert model.notices[-1] == "refreshed"
