"""Preset YAML expansion must not trigger the card's preset-select handler.

Regression (live-verified): each preset card carried ``.on("click",
_set_preset)`` and nested ``ui.expansion("View YAML Config")`` inside it.
Clicking the expansion header bubbled to the card handler, which called
``_set_preset`` -> ``_render_section()``: the section rebuilt with the
expansion recreated collapsed, so the YAML could never be viewed. On an
inactive preset the same click silently *activated* that preset instead
of showing its YAML. The expansion must live outside the clickable
subtree; clicking the card header must still select the preset.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.settings_modal import SettingsModal, UiSettingsState

app.config.add_run_config(
    reload=False,
    title="probe",
    viewport="width=device-width",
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
    favicon=None,
)


@pytest.fixture
async def presets_gui() -> AsyncIterator[User]:
    @ui.page("/presets-probe")
    def _probe_page() -> None:
        ui.label("presets-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _ancestors(el: ui.element) -> Iterator[ui.element]:
    slot = el.parent_slot
    while slot is not None and slot.parent is not None:
        parent: ui.element = slot.parent  # type: ignore[assignment]
        yield parent
        slot = parent.parent_slot


def _has_click_listener(el: ui.element) -> bool:
    return any(
        listener.type == "click"
        for listener in el._event_listeners.values()  # noqa: SLF001
    )


def _texts(el: ui.element) -> set[str]:
    out: set[str] = set()
    for desc in el.descendants():
        text = getattr(desc, "text", None)
        if isinstance(text, str) and text.strip():
            out.add(text.strip())
    return out


def _make_modal() -> SettingsModal:
    modal = SettingsModal(
        UiSettingsState(),
        agent_presets=[
            {
                "id": "alpha",
                "name": "Alpha Preset",
                "description": "first preset",
                "components": {"x": 1},
            },
            {
                "id": "beta",
                "name": "Beta Preset",
                "description": "second preset",
                "components": {"y": 2},
            },
        ],
    )
    modal.set_section("presets")
    return modal


async def test_preset_yaml_expansions_outside_clickable_subtree(
    presets_gui: User,
) -> None:
    await presets_gui.open("/presets-probe")
    with presets_gui:
        modal = _make_modal()
        expansions = [el for el in modal.descendants() if isinstance(el, ui.expansion)]
        assert expansions, "preset YAML expansions not rendered"
        for expansion in expansions:
            clickable_ancestors = [
                ancestor
                for ancestor in _ancestors(expansion)
                if _has_click_listener(ancestor)
            ]
            assert not clickable_ancestors, (
                "YAML expansion nested inside a click-to-select element: "
                "expanding it would fire the preset-select handler"
            )


async def test_preset_yaml_content_rendered_in_expansion(
    presets_gui: User,
) -> None:
    await presets_gui.open("/presets-probe")
    with presets_gui:
        modal = _make_modal()
        expansions = [el for el in modal.descendants() if isinstance(el, ui.expansion)]
        joined = "\n".join(
            text for expansion in expansions for text in _texts(expansion)
        )
        assert "id: alpha" in joined
        assert "id: beta" in joined


async def test_preset_header_click_still_selects_preset(
    presets_gui: User,
) -> None:
    await presets_gui.open("/presets-probe")
    with presets_gui:
        modal = _make_modal()
        assert modal.settings.active_preset != "beta"
        clickable = [
            el
            for el in modal.descendants()
            if _has_click_listener(el) and "Beta Preset" in _texts(el)
        ]
        assert clickable, "no clickable preset header for beta"
        # The testing User does not simulate DOM bubbling from the label
        # to its clickable ancestor, so dispatch the ancestor's own click
        # listener (the real _set_preset handler) directly.
        from nicegui.events import ClickEventArguments

        target = clickable[0]
        # Snapshot: the handler re-renders the section, deleting this element.
        for listener in list(target._event_listeners.values()):  # noqa: SLF001
            if listener.type == "click" and listener.handler is not None:
                listener.handler(
                    ClickEventArguments(sender=target, client=target.client)
                )
                break
        assert modal.settings.active_preset == "beta"
