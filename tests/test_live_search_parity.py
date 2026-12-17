"""Live-search binding parity for magiplace-owned search inputs.

Verify the shortcut list after the input value has synchronized.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.inline_views import render_plugins_view
from magiplace.marketplace import PluginsPageModel
from magiplace.shortcuts_modal import ShortcutsModal, ShortcutsRegistry
from tests.fakes import InMemoryMarketplace

app.config.add_run_config(
    reload=False,
    title="probe",
    viewport="width=device-width",
    favicon=None,
    dark=True,
    language=None,
    binding_refresh_interval=0.1,
    reconnect_timeout=3.0,
    message_history_length=100,
    tailwind=True,
    unocss="mini",
    prod_js=True,
    show_welcome_message=False,
    markdown=False,
)


@pytest.fixture
async def gui() -> AsyncIterator[User]:
    @ui.page("/live-search-probe")
    def _probe_page() -> None:
        ui.label("live-search-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _types(element: object) -> set[str]:
    return {listener.type for listener in element._event_listeners.values()}  # type: ignore[attr-defined]


def _assert_live_bound(element: object) -> None:
    types = _types(element)
    assert "input" in types
    assert any(t.startswith("update:model") for t in types)


async def test_plugins_and_shortcuts_search_use_live_binding(gui: User) -> None:
    await gui.open("/live-search-probe")
    with gui:
        box = ui.column()
        actions = render_plugins_view(
            box,
            PluginsPageModel(InMemoryMarketplace()),
            on_open_settings=lambda section: None,
        )
        configure = next(
            el
            for el in box.descendants()
            if el.props.get("aria-label") == "Configure Shell"
        )
        actions["refresh"]()
        assert not configure.is_deleted
        inputs = [
            element
            for element in box.descendants()
            if element.__class__.__name__ == "Input"
        ]
        assert inputs, "plugins view should render its search input"
        for element in inputs:
            _assert_live_bound(element)

        modal = ShortcutsModal(ShortcutsRegistry())
        modal.search_input.set_value("Toggle left")
        assert modal.search_query == "Toggle left"
        labels = [getattr(el, "text", "") for el in modal.list_container.descendants()]
        assert "Toggle left sidebar" in labels
        assert "Toggle right sidebar" not in labels
