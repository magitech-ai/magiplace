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
        <script>
        // Center width axis (DSH ConversationWidthControls parity): the reading
        // column resolves from the center column's own width, a dragged
        // preference persists locally, and wheel over the composer chains to
        // the transcript once the draft itself cannot scroll further.
        (function () {
          if (window.__mpCenterInit) return
          window.__mpCenterInit = true
          const PREF_KEY = 'magiplace.conversation.contentWidth'
          const MIN = 640
          const EDGE_BUDGET = 176
          const pref = () => {
            try {
              const v = Number(localStorage.getItem(PREF_KEY))
              return Number.isFinite(v) && v > 0 ? v : null
            } catch { return null }
          }
          const resolve = (col, p) => {
            if (p !== null) return Math.min(Math.max(p, MIN), Math.max(MIN, col - EDGE_BUDGET))
            return Math.max(680, Math.min(col * 0.64, 880))
          }
          const wheelDelta = (event, port) => {
            let dy = event.deltaY
            if (event.deltaMode === 1) dy *= 16
            else if (event.deltaMode === 2) dy *= port.clientHeight
            return dy
          }
          const init = () => {
            const shell = document.querySelector('.mp-shell')
            const body = shell?.querySelector('[data-conversation]')
            if (!shell || !body) return
            const setWidth = px => shell.style.setProperty('--mp-reading-width', `${Math.round(px)}px`)
            const sync = () => {
              if (body.clientWidth <= 0) return
              shell.dataset.widthHandles = body.clientWidth < MIN + EDGE_BUDGET ? 'off' : 'on'
              setWidth(resolve(body.clientWidth, pref()))
            }
            sync()
            if (window.ResizeObserver) new ResizeObserver(sync).observe(body)
            let transcript = null
            const findTranscript = () => transcript ??= document.querySelector('.mp-transcript')
            document.querySelectorAll('.mp-width-handle').forEach(handle => {
              let drag = null
              let raf = null
              let latestX = 0
              const applyLatest = () => {
                raf = null
                if (!drag) return
                const dx = latestX - drag.originX
                drag.width = resolve(body.clientWidth, drag.startWidth + (handle.dataset.side === 'right' ? dx : -dx) * 2)
                setWidth(drag.width)
              }
              const end = commit => {
                if (!drag) return
                if (raf !== null) {
                  cancelAnimationFrame(raf)
                  applyLatest()
                }
                if (commit && latestX !== drag.originX) {
                  try { localStorage.setItem(PREF_KEY, String(Math.round(drag.width))) } catch {}
                }
                drag = null
                handle.toggleAttribute('data-dragging', false)
                sync()
              }
              handle.addEventListener('pointerdown', event => {
                if (event.button !== 0) return
                event.preventDefault()
                handle.setPointerCapture(event.pointerId)
                const width = resolve(body.clientWidth, pref())
                drag = { id: event.pointerId, originX: event.clientX, startWidth: width, width }
                latestX = event.clientX
                handle.toggleAttribute('data-dragging', true)
              })
              handle.addEventListener('pointermove', event => {
                if (!drag || event.pointerId !== drag.id) return
                const rect = handle.getBoundingClientRect()
                handle.style.setProperty('--mp-width-handle-pointer-y', `${event.clientY - rect.top}px`)
                latestX = event.clientX
                raf ??= requestAnimationFrame(applyLatest)
              })
              handle.addEventListener('pointerup', event => { if (drag?.id === event.pointerId) end(true) })
              handle.addEventListener('pointercancel', () => end(false))
              handle.addEventListener('lostpointercapture', () => end(false))
              handle.addEventListener('wheel', event => {
                if (event.ctrlKey || event.deltaY === 0) return
                const port = findTranscript()
                if (!port) return
                port.scrollBy({ top: wheelDelta(event, port) })
                port.dispatchEvent(new CustomEvent('mp-release-follow', {detail: {deltaY: event.deltaY}}))
              }, { passive: true })
            })
            const composer = shell.querySelector('.mp-composer')
            composer?.addEventListener('wheel', event => {
              if (event.ctrlKey || event.deltaY === 0) return
              if (event.target.closest('[data-draft-menu]')) return
              const area = composer.querySelector('.mth-draft-editor')
              const port = findTranscript()
              if (!area || !port) return
              const up = area.scrollTop > 0
              const down = area.scrollTop + area.clientHeight < area.scrollHeight - 1
              if ((event.deltaY < 0 && up) || (event.deltaY > 0 && down)) return
              event.preventDefault()
              port.scrollBy({ top: wheelDelta(event, port) })
              port.dispatchEvent(new CustomEvent('mp-release-follow', {detail: {deltaY: event.deltaY}}))
            }, { passive: false })
          }
          if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init)
          else init()
        })()
        </script>
        <script>
        // Sidebar chrome (DSH SidebarRoot/AppFrame parity): draggable width
        // 264-420 persisted locally, wheel over the drawer's non-list chrome
        // continues into the session list, and the build chip copies the
        // version on click instead of navigating.
        (function () {
          if (window.__mpSidebarInit) return
          window.__mpSidebarInit = true
          const PREF_KEY = 'magiplace.sidebar.width'
          const MIN = 264
          const MAX = 420
          const clamp = px => Math.min(MAX, Math.max(MIN, Math.round(px)))
          const init = () => {
            const shell = document.querySelector('.mp-shell')
            const drawer = document.querySelector('[data-drawer="sessions"]')
            if (!shell || !drawer) return
            const applyPref = () => {
              try {
                const v = Number(localStorage.getItem(PREF_KEY))
                if (Number.isFinite(v) && v > 0) {
                  shell.style.setProperty('--mp-sidebar-width', `${clamp(v)}px`)
                  return
                }
              } catch {}
              shell.style.removeProperty('--mp-sidebar-width')
            }
            applyPref()
            const handle = shell.querySelector('.mp-sidebar-handle')
            if (handle) {
              let drag = null
              let raf = null
              let latestX = 0
              const applyLatest = () => {
                raf = null
                if (!drag) return
                drag.width = clamp(drag.startWidth + (latestX - drag.originX))
                shell.style.setProperty('--mp-sidebar-width', `${drag.width}px`)
              }
              const end = commit => {
                if (!drag) return
                if (raf !== null) {
                  cancelAnimationFrame(raf)
                  applyLatest()
                }
                if (commit && latestX !== drag.originX) {
                  try { localStorage.setItem(PREF_KEY, String(drag.width)) } catch {}
                }
                drag = null
                handle.toggleAttribute('data-dragging', false)
                if (!commit) applyPref()
              }
              handle.addEventListener('pointerdown', event => {
                if (event.button !== 0) return
                event.preventDefault()
                handle.setPointerCapture(event.pointerId)
                const fromVar = parseFloat(
                  getComputedStyle(shell).getPropertyValue('--mp-sidebar-width')
                )
                const width = Number.isFinite(fromVar) ? fromVar : drawer.clientWidth || 280
                drag = { id: event.pointerId, originX: event.clientX, startWidth: width, width }
                latestX = event.clientX
                handle.toggleAttribute('data-dragging', true)
              })
              handle.addEventListener('pointermove', event => {
                if (!drag || event.pointerId !== drag.id) return
                latestX = event.clientX
                raf ??= requestAnimationFrame(applyLatest)
              })
              handle.addEventListener('pointerup', event => { if (drag?.id === event.pointerId) end(true) })
              handle.addEventListener('pointercancel', () => end(false))
              handle.addEventListener('lostpointercapture', () => end(false))
            }
            document.addEventListener('wheel', event => {
              if (event.ctrlKey || event.deltaY === 0) return
              if (!drawer.contains(event.target)) return
              const list = drawer.querySelector('.overflow-y-auto')
              if (!list || list.contains(event.target)) return
              let dy = event.deltaY
              if (event.deltaMode === 1) dy *= 16
              else if (event.deltaMode === 2) dy *= list.clientHeight
              list.scrollTop += dy
            }, { passive: true })
            document.addEventListener('click', event => {
              const badge = drawer.querySelector('span:has(> [aria-label="MAGITECH"]) + span')
              if (!badge || !(event.target === badge || badge.contains(event.target))) return
              event.stopPropagation()
              event.preventDefault()
              const version = badge.dataset.version ??= badge.textContent.trim()
              badge.title = 'Copy version'
              const feedback = text => {
                badge.textContent = text
                if (badge.dataset.timer) clearTimeout(Number(badge.dataset.timer))
                badge.dataset.timer = String(
                  setTimeout(() => { badge.textContent = version }, 1200)
                )
              }
              if (navigator.clipboard?.writeText) {
                navigator.clipboard.writeText(version)
                  .then(() => feedback('Copied'))
                  .catch(() => feedback('Copy failed'))
              } else {
                feedback('Copy failed')
              }
            }, { capture: true })
            // Tools drawer: draggable width (300px..70% of frame, persisted;
            // CSS clamps further so the center keeps 400px) and focus return
            // to the header toggle when the drawer closes from inside.
            const tools = document.querySelector('[data-drawer="tools"]')
            const TOOLS_PREF_KEY = 'magiplace.tools.width'
            const clampTools = px => Math.min(
              Math.max(Math.round(px), 300),
              Math.max(Math.round(shell.clientWidth * 0.7), 300)
            )
            const applyToolsPref = () => {
              try {
                const v = Number(localStorage.getItem(TOOLS_PREF_KEY))
                if (Number.isFinite(v) && v > 0) {
                  shell.style.setProperty('--mp-tools-width', `${clampTools(v)}px`)
                  return
                }
              } catch {}
              shell.style.removeProperty('--mp-tools-width')
            }
            applyToolsPref()
            const toolsHandle = shell.querySelector('.mp-tools-handle')
            if (tools && toolsHandle) {
              let drag = null
              let raf = null
              let latestX = 0
              const applyLatest = () => {
                raf = null
                if (!drag) return
                drag.width = clampTools(drag.startWidth - (latestX - drag.originX))
                shell.style.setProperty('--mp-tools-width', `${drag.width}px`)
              }
              const end = commit => {
                if (!drag) return
                if (raf !== null) {
                  cancelAnimationFrame(raf)
                  applyLatest()
                }
                if (commit && latestX !== drag.originX) {
                  try { localStorage.setItem(TOOLS_PREF_KEY, String(drag.width)) } catch {}
                }
                drag = null
                toolsHandle.toggleAttribute('data-dragging', false)
                if (!commit) applyToolsPref()
              }
              toolsHandle.addEventListener('pointerdown', event => {
                if (event.button !== 0) return
                event.preventDefault()
                toolsHandle.setPointerCapture(event.pointerId)
                const width = parseFloat(getComputedStyle(tools).width) || 420
                drag = { id: event.pointerId, originX: event.clientX, startWidth: width, width }
                latestX = event.clientX
                toolsHandle.toggleAttribute('data-dragging', true)
              })
              toolsHandle.addEventListener('pointermove', event => {
                if (!drag || event.pointerId !== drag.id) return
                latestX = event.clientX
                raf ??= requestAnimationFrame(applyLatest)
              })
              toolsHandle.addEventListener('pointerup', event => { if (drag?.id === event.pointerId) end(true) })
              toolsHandle.addEventListener('pointercancel', () => end(false))
              toolsHandle.addEventListener('lostpointercapture', () => end(false))
            }
            if (tools) {
              let toolsVisible = !tools.classList.contains('hidden')
              new MutationObserver(() => {
                const visible = !tools.classList.contains('hidden')
                if (toolsVisible && !visible) {
                  const active = document.activeElement
                  if (active === document.body || tools.contains(active)) {
                    document.querySelector('[aria-label="Toggle workspace tools"]')
                      ?.focus({ preventScroll: true })
                  }
                }
                toolsVisible = visible
              }).observe(tools, { attributes: true, attributeFilter: ['class'] })
            }
          }
          if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init)
          else init()
        })()
        </script>
    """)


class Transcript(ui.element, component="transcript.js"):
    """Native scrollport for the timeline shared by Web and Desktop."""


class ShellLayout:
    """Keep the user's wide-screen drawer choice separate from narrow layouts."""

    def __init__(self, app: MthApp) -> None:
        install_shell_styles(app.state.theme_mode)
        self.app = app
        self._on_retry_history: Callable[[], None] | None = None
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
        with app.conversation_body:
            for side in ("left", "right"):
                ui.element("div").classes("mp-width-handle").props(
                    f'data-side="{side}" aria-hidden="true"'
                )
        app.inline_view_container.classes("mp-page")
        app.timeline.hero_stage.classes("mp-hero")
        app.timeline.scroll_area.classes("mp-timeline")
        app.timeline.navigator.classes("mp-turns").props(
            'role="navigation" aria-label="Conversation turns"'
        )
        app.timeline.to_bottom_btn.classes("mp-latest").props(
            'aria-label="Jump to latest"'
        )
        with app.timeline.scroll_area:
            # Fixed Load-older bar above the transcript (the controller owns
            # its visibility). It must not live inside the transcript slot:
            # moving elements into that Vue slot loses the timeline DOM.
            self.older_button = (
                ui.button("Load older messages")
                .props('flat dense no-caps aria-label="Load older messages"')
                .classes("mp-older mth-ink-secondary")
            )
            self.older_button.set_visibility(False)
            # History load status hints (DSH ChatView openState hints). These
            # sit outside the transcript slot so replay clears only the turns.
            with ui.row().classes(
                "mp-history-hint w-full justify-center py-2"
            ) as self.loading_hint:
                ui.spinner(size="sm")
                ui.label("Loading conversation history...").classes(
                    "text-xs mth-ink-muted"
                )
            self.loading_hint.set_visibility(False)
            self.error_hint = ui.element("div").classes("mp-history-error w-full")
            self.error_hint.set_visibility(False)
            with self.error_hint:
                with ui.row().classes(
                    "w-full items-center gap-2 px-3 py-2 mth-recessed rounded-xl"
                ):
                    ui.icon("error_outline", size="16px").classes(
                        "mth-ink-danger shrink-0"
                    )
                    self.error_label = ui.label(
                        "Could not load conversation history."
                    ).classes("text-xs mth-ink-danger flex-grow")
                    self.retry_button = (
                        ui.button("Retry", on_click=self._request_history_retry)
                        .props("dense flat no-caps")
                        .classes("mth-ink-accent text-xs")
                    )
            self.transcript = Transcript()
            app.timeline.content_column.move(self.transcript)
        app.composer.classes("mp-composer")
        app.composer.add_btn.props('aria-label="Add files and commands"')
        app.composer.perm_btn.props('aria-label="Permissions"')
        app.composer.model_btn.props('aria-label="Choose model"')
        app.composer.stop_btn.props('aria-label="Stop response"')
        app.composer.action_btn.props('aria-label="Send message"')
        app.composer.perm_btn.classes("mp-permission")
        app.composer.model_btn.classes("mp-model")
        app.composer.action_btn.classes("mp-send")
        app.inspector_toggle_btn.props('aria-label="Toggle workspace tools"')
        # Stable host hooks for the inspector header controls (component adds
        # a More tab button, so positional selectors shift between versions).
        app.inspector_drawer.expand_btn.props(
            'aria-label="Toggle fullscreen inspector"'
        )
        for btn in (
            el
            for el in app.inspector_drawer.descendants()
            if el.__class__.__name__ == "Button" and el._props.get("icon") == "close"
        ):
            btn.props('aria-label="Close inspector"')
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
            ui.element("div").classes("mp-sidebar-handle").props('aria-hidden="true"')
            ui.element("div").classes("mp-tools-handle").props('aria-hidden="true"')
            ui.element("q-resize-observer").props("debounce=50").on(
                "resize", self._resize
            )
        app.session_drawer.on_toggle_collapsed = self._drawer_changed
        self._drawer_changed(app.session_drawer.collapsed)

    def _request_history_retry(self) -> None:
        """Delegate a history retry to the controller, if wired."""
        if self._on_retry_history is not None:
            self._on_retry_history()

    def show_history_loading(self, loading: bool) -> None:
        """Show or hide the history loading hint (DSH ChatView loading state)."""
        self.loading_hint.set_visibility(loading)
        if loading:
            self.error_hint.set_visibility(False)

    def show_history_error(self, message: str = "") -> None:
        """Surface a history load error with a retry action (DSH loadError)."""
        self.loading_hint.set_visibility(False)
        self.error_label.text = message or "Could not load conversation history."
        self.error_hint.set_visibility(True)

    def clear_history_status(self) -> None:
        """Clear both history status hints after a successful replay."""
        self.loading_hint.set_visibility(False)
        self.error_hint.set_visibility(False)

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
        self._sync_drawer_semantics()

    def _drawer_changed(self, collapsed: bool) -> None:
        self.app.state.sidebar_collapsed = collapsed
        if self.mode == "wide":
            self.wide_collapsed = collapsed
        self.app.props(f'data-collapsed="{str(collapsed).lower()}"')
        self.open_button.props(f'aria-expanded="{str(not collapsed).lower()}"')
        self._sync_drawer_semantics()

    def _sync_drawer_semantics(self) -> None:
        """Phone drawer is a modal dialog; docked drawer stays navigation."""
        dialog = self.mode == "phone" and not self.app.session_drawer.collapsed
        drawer = self.app.session_drawer
        drawer.props(f'role="{"dialog" if dialog else "navigation"}"')
        if dialog:
            drawer.props('aria-modal="true"')
        else:
            drawer._props.pop("aria-modal", None)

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
