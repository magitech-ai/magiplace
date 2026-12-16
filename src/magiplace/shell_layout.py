"""Layout and window behavior shared by the two Magiplace renderers."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from nicegui import app as nicegui_app
from nicegui import ui
from nicegui.events import GenericEventArguments
from nicegui_ai.mth.app import MthApp


def install_shell_styles(mode: str) -> None:
    """Include the host stylesheet in this page, including detached dialogs."""
    ui.add_css(Path(__file__).with_name("shell.css"))
    # MthApp sets the first paint. Keep its palette and Quasar widgets
    # synchronized when the OS changes appearance during a long session.
    ui.context.client.layout.props(f'data-appearance="{mode}"')
    ui.add_head_html("""
        <script>
        window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', event => {
            if (!document.querySelector('[data-appearance="system"]')) return
            window.Quasar.Dark.set(event.matches)
            document.documentElement.dataset.dsDarkTheme = String(event.matches)
            document.body.dataset.dsDarkTheme = String(event.matches)
        })
        </script>
    """)


class ShellLayout:
    """Keep the user's wide-screen drawer choice separate from narrow layouts."""

    def __init__(self, app: MthApp) -> None:
        install_shell_styles(app.state.theme_mode)
        self.app = app
        self.mode = "wide"
        self.wide_collapsed = app.session_drawer.collapsed
        app.classes("mp-shell")
        # The library replaces utility classes as drawers and views change.
        # Stable attributes keep layout hooks attached through these updates.
        app.session_drawer.props(
            'data-drawer="sessions" role="navigation" aria-label="Sessions"'
        )
        app.inspector_drawer.props('data-drawer="tools" aria-label="Workspace tools"')
        app.session_panel.props('data-drawer="details"')
        app.conversation_header.classes("mp-header")
        app.workspace_chooser.props("flat")
        app.mode_chooser.props("flat")
        app.conversation_body.props("data-conversation")
        app.inline_view_container.classes("mp-page")
        app.timeline.hero_stage.classes("mp-hero")
        app.timeline.scroll_area.classes("mp-timeline")
        app.composer.classes("mp-composer")
        app.composer.input.props('aria-label="Message"')
        app.composer.add_btn.props('aria-label="Add files and commands"')
        app.composer.perm_btn.props('aria-label="Permissions"')
        app.composer.model_btn.props('aria-label="Choose model"')
        app.composer.stop_btn.props('aria-label="Stop response"')
        app.composer.action_btn.props('aria-label="Send message"')
        app.composer.perm_btn.classes("mp-permission")
        app.composer.model_btn.classes("mp-model")
        app.composer.action_btn.classes("mp-send")
        app.inspector_toggle_btn.props('aria-label="Toggle workspace tools"')
        app.session_panel_btn.props('aria-label="Session details"')
        app.more_menu_btn.props('aria-label="Session actions"')
        # The built-in button lives inside the active-turn header. The host
        # toggle also has to be reachable on the empty and inline pages.
        app.sidebar_toggle_btn.set_visibility(False)
        with app:
            self.open_button = (
                ui.button(icon="vertical_split", on_click=app.toggle_sidebar)
                .props('flat dense round aria-label="Open sessions"')
                .classes("mp-open-sessions mth-ink-secondary")
            )
            ui.element("div").classes("mp-scrim").on("click", self.dismiss_sessions)
            ui.element("q-resize-observer").props("debounce=50").on(
                "resize", self._resize
            )
        app.session_drawer.on_toggle_collapsed = self._drawer_changed
        self._drawer_changed(app.session_drawer.collapsed)

    def _resize(self, event: GenericEventArguments) -> None:
        width = event.args["width"]
        mode = "phone" if width < 640 else "rail" if width < 1000 else "wide"
        if mode == self.mode:
            return
        self.mode = mode
        collapsed = self.wide_collapsed if mode == "wide" else True
        if self.app.session_drawer.collapsed != collapsed:
            self.app.toggle_sidebar()
        self.app.props(f'data-layout="{mode}"')

    def _drawer_changed(self, collapsed: bool) -> None:
        self.app.state.sidebar_collapsed = collapsed
        if self.mode == "wide":
            self.wide_collapsed = collapsed
        self.app.props(f'data-collapsed="{str(collapsed).lower()}"')
        self.open_button.props(f'aria-expanded="{str(not collapsed).lower()}"')

    def dismiss_sessions(self) -> bool:
        """Dismiss the phone overlay without collapsing a docked sidebar."""
        if self.mode != "phone" or self.app.session_drawer.collapsed:
            return False
        self.app.toggle_sidebar()
        return True

    def search_sessions(self) -> None:
        drawer = self.app.session_drawer
        if drawer.collapsed:
            self.app.toggle_sidebar()
        if not drawer.show_search_input:
            drawer._toggle_search()
        drawer.search_input.run_method("focus")

    def open_tool(self, tab: str) -> None:
        self.dismiss_sessions()
        if not self.app.state.inspector_open:
            self.app.toggle_inspector()
        self.app.inspector_drawer.set_tab(tab)

    def dismiss_overlay(self) -> bool:
        if self.dismiss_sessions():
            self.app.client.run_javascript(
                "document.querySelector('.mp-open-sessions')?.focus()"
            )
            return True
        if self.mode != "wide" and self.app.state.inspector_open:
            self.app.toggle_inspector()
            return True
        return False


_window_maximized = False
_window_events_installed = False
_window_updaters: dict[str, Callable[[bool], None]] = {}


def _apply_window_state(maximized: bool) -> None:
    global _window_maximized
    _window_maximized = maximized
    for update in tuple(_window_updaters.values()):
        update(maximized)


def _install_window_state_events() -> None:
    """Subscribe once to native OS window state changes."""
    global _window_events_installed
    if _window_events_installed:
        return
    _window_events_installed = True
    nicegui_app.native.on("maximized", lambda: _apply_window_state(True))
    nicegui_app.native.on("restored", lambda: _apply_window_state(False))


def render_window_controls() -> None:
    """Give a frameless pywebview window a drag target and native actions."""
    window = nicegui_app.native.main_window
    if window is None:
        return
    _install_window_state_events()

    def apply_state(maximized: bool) -> None:
        resize.set_text("❐" if maximized else "□")
        resize.props('aria-label="Restore"' if maximized else 'aria-label="Maximize"')

    def resize_window() -> None:
        target = not _window_maximized
        if target:
            window.maximize()
        else:
            window.restore()
        _apply_window_state(target)

    with ui.row().classes("mp-titlebar"):
        ui.label("Magimoire").classes("pywebview-drag-region").on(
            "dblclick", resize_window
        )
        ui.button("−", on_click=window.minimize).props(
            'flat dense aria-label="Minimize"'
        )
        resize = ui.button("□", on_click=resize_window).props(
            'flat dense aria-label="Maximize"'
        )
        ui.button("×", on_click=window.destroy).props(
            'flat dense aria-label="Close window"'
        )
    client = ui.context.client
    client_id = client.id
    client.on_delete(lambda: _window_updaters.pop(client_id, None))
    _window_updaters[client_id] = apply_state
    apply_state(_window_maximized)
