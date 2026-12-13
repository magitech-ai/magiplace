"""Built-in Plugins search: live filtering wired via bind_live_search.

Regression: the search input bound only the ``input`` event and read
``q_input.value`` server-side. At handler time the server value had not
synced yet (sync rides ``update:model-value``), so every keystroke read
the stale/empty value and the catalog never filtered (live-verified:
query "terminal" in the box, full unfiltered list rendered).
``bind_live_search`` (input + update:model-value, already used by the
plugins page and shortcuts modal) is the working pattern.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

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
async def plugins_gui() -> AsyncIterator[User]:
    @ui.page("/builtin-probe")
    def _probe_page() -> None:
        ui.label("builtin-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _find_search_input(modal: SettingsModal) -> ui.input:
    for el in modal.descendants():
        if "Search built-in" in str(el.props.get("placeholder", "")):
            return el  # type: ignore[return-value]
    raise AssertionError("builtin search input not rendered")


async def test_builtin_search_binds_update_model_value(
    plugins_gui: User,
) -> None:
    await plugins_gui.open("/builtin-probe")
    with plugins_gui:
        modal = SettingsModal(
            UiSettingsState(),
            builtin_plugins=[
                {"name": "commands", "description": "slash commands"},
                {"name": "terminal", "description": "host terminal"},
            ],
        )
        modal.set_section("plugins")
        search = _find_search_input(modal)
        listener_types = {
            listener.type
            for listener in search._event_listeners.values()  # noqa: SLF001
        }
        assert "input" in listener_types
        # NiceGUI camelCases the Quasar event name when registering.
        assert "update:modelValue" in listener_types


async def test_builtin_search_query_filters_rendered_cards(
    plugins_gui: User,
) -> None:
    await plugins_gui.open("/builtin-probe")
    with plugins_gui:
        modal = SettingsModal(
            UiSettingsState(),
            builtin_plugins=[
                {"name": "commands", "description": "slash commands"},
                {"name": "terminal", "description": "host terminal"},
            ],
        )
        modal.set_section("plugins")

        def _labels() -> set[str]:
            out: set[str] = set()
            for el in modal.descendants():
                text = getattr(el, "text", None)
                if isinstance(text, str) and text.strip():
                    out.add(text.strip())
            return out

        labels = _labels()
        assert "commands" in labels
        modal._set_plugin_query("terminal")  # noqa: SLF001
        labels_after = _labels()
        assert "terminal" in labels_after
        assert "commands" not in labels_after


async def test_builtin_search_preserves_input_element(
    plugins_gui: User,
) -> None:
    """Query changes must not recreate the search input (focus/value loss).

    Rebuilding the whole section per keystroke replaces the input element
    mid-typing: focus drops and the DOM value resets, so multi-character
    queries can never be typed. Only the results grid may rebuild.
    """
    await plugins_gui.open("/builtin-probe")
    with plugins_gui:
        modal = SettingsModal(
            UiSettingsState(),
            builtin_plugins=[
                {"name": "commands", "description": "slash commands"},
                {"name": "terminal", "description": "host terminal"},
            ],
        )
        modal.set_section("plugins")
        before = _find_search_input(modal)
        modal._set_plugin_query("terminal")  # noqa: SLF001
        after = _find_search_input(modal)
        assert after is before


async def test_builtin_search_query_before_section_render_is_safe(
    plugins_gui: User,
) -> None:
    """A query set before the plugins section ever rendered must not crash.

    ``_plugin_grid`` is None until ``_render_builtin_plugins`` runs; the
    grid renderer guards that state and simply records the query for the
    first render.
    """
    await plugins_gui.open("/builtin-probe")
    with plugins_gui:
        modal = SettingsModal(UiSettingsState())
        assert modal._plugin_grid is None  # noqa: SLF001
        modal._set_plugin_query("terminal")  # noqa: SLF001
        assert modal.plugin_query == "terminal"
