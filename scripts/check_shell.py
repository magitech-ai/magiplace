"""Exercise the real Magiplace shell in Chromium with a disposable host profile.

Run `uv run --locked --with playwright python scripts/check_shell.py` for Web.
Add `--desktop` to exercise the frameless Qt host offscreen. Requires Chromium
on PATH or the Playwright Chromium browser installed. Add --turn to either
command for an offline model turn with a real tool, replay and cancellation.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import chdir, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

from playwright.sync_api import Page, expect, sync_playwright

from magiplace.cli import default_contract
from magiplace.contract import Principal


def seed_conversation(turn_count: int = 1) -> None:
    """Write genuine saved turns without making a model request."""
    contract = default_contract()
    if turn_count > 1:
        asyncio.run(
            contract.invoke(
                Principal("owner", "web"),
                "settings.set",
                {"key": "ui.shortcuts", "value": {"toggle-sidebar": "Ctrl+Enter"}},
            )
        )
    context = contract.transport.context
    sessions = context.sessions
    session = sessions.create("check-release")
    for turn in range(1, turn_count + 1):
        question = (
            "What changed in this release?"
            if turn == 1
            else f"Seeded turn {turn} question?"
        )
        answer = (
            "The sidebar adapts to your window."
            if turn == 1
            else f"Seeded turn {turn} answer."
        )
        session.append("turn/start", {"turn": turn})
        session.append(
            "user/message",
            {
                "content": [{"type": "text", "text": question}],
                "source": {"kind": "user"},
            },
            surface_op="append",
        )
        if turn == 1:
            context.sessionTitle.rename(session, "Release summary")
        session.append("step/start", {"turn": turn, "step": 1})
        session.append(
            "assistant/message",
            {
                "turn": turn,
                "step": 1,
                "stream": [],
                "message": {
                    "id": f"a-{turn}",
                    "role": "assistant",
                    "source": {"kind": "model", "provider": "mock", "model": "mock"},
                    "content": [{"type": "text", "text": answer}],
                },
            },
            surface_op="append",
        )
        session.append("step/end", {"turn": turn, "step": 1})
        session.append("turn/end", {"turn": turn, "reason": {"kind": "completed"}})
    asyncio.run(context.sessionTitle.drain())
    asyncio.run(sessions.flush(session))
    sessions.close(session.session_id)


@contextmanager
def host(*, desktop: bool, turn: bool = False) -> Iterator[tuple[str, Path]]:
    address = "127.0.0.1"
    with socket.socket() as sock:
        sock.bind((address, 0))
        port = sock.getsockname()[1]
    with TemporaryDirectory(prefix="magiplace-shell-") as home:
        environment = dict(
            os.environ,
            HOME=home,
            MAGIMOIRE_HOME=str(Path(home) / "profile"),
            MAGI_CREDENTIALS_FILE=str(Path(home) / "creds.yaml"),
            MAGITECH_ATTACHMENTS_DIR=str(Path(home) / "attachments"),
        )
        with patch.dict(os.environ, environment), chdir(home):
            seed_conversation(20 if turn else 1)
        if desktop:
            environment.update(
                PYWEBVIEW_GUI="qt",
                QT_QPA_PLATFORM="offscreen",
                QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --disable-dev-shm-usage",
            )
            command = ["magi-desktop", "--no-update-check"]
        else:
            command = ["magi-web", "--no-open", "--no-auth"]
        command.extend(["--host", address, "--port", str(port)])
        if turn:
            (Path(home) / "notes.md").write_text(
                "\n".join(f"Item <b>{i}</b>" for i in range(12))
            )
            command = [
                sys.executable,
                str(Path(__file__).resolve().with_name("turn_host.py")),
                *command,
            ]
        with subprocess.Popen(command, cwd=home, env=environment) as process:
            try:
                deadline = monotonic() + 30
                while process.poll() is None and monotonic() < deadline:
                    with socket.socket() as probe:
                        if probe.connect_ex((address, port)) == 0:
                            yield f"http://{address}:{port}/", Path(home)
                            if desktop:
                                # The title bar's Close action must end the standalone host.
                                process.wait(timeout=10)
                            return
                    sleep(0.1)
                raise RuntimeError(f"{command[0]} failed to start")
            finally:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()


def wait_until(page: Page, check, what: str, timeout: float = 25) -> None:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if check():
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"timed out waiting for {what}")


def drag_sidebar_handle(page: Page, dx: float) -> None:
    box = page.locator(".mp-sidebar-handle").bounding_box()
    assert box is not None
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    expect(page.locator(".mp-sidebar-handle")).to_have_attribute("data-dragging", "")
    page.mouse.move(x + dx, y, steps=5)
    page.mouse.up()


def check_layout(page: Page) -> None:
    shell = page.locator(".mp-shell")
    drawer = page.locator('[data-drawer="sessions"]')
    expect(drawer).to_have_css("width", "280px")
    expect(drawer).to_have_css("transition-duration", "0.18s")
    # Center 1280 - sidebar 280 = 1000; the width axis floors at 680px and
    # the composer card takes the content width plus 32px, as in DSH.
    expect(page.locator(".mth-composer-box")).to_have_css("width", "712px")
    # Quiet scrollbars: transparent until the pointer enters the drawer.
    page.mouse.move(900, 400)
    session_list = drawer.locator(".overflow-y-auto")

    def scrollbar_thumb() -> str:
        return session_list.evaluate("el => getComputedStyle(el).scrollbarColor")

    wait_until(
        page,
        lambda: scrollbar_thumb().startswith("rgba(0, 0, 0, 0)"),
        "quiet scrollbar",
    )
    drawer.hover()
    wait_until(
        page,
        lambda: not scrollbar_thumb().startswith("rgba(0, 0, 0, 0)"),
        "scrollbar on hover",
    )
    # The build chip copies the version instead of navigating.
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    badge = page.locator(
        '[data-drawer="sessions"] span:has(> [aria-label="MAGITECH"]) + span'
    )
    version = badge.inner_text()
    badge.click()
    expect(badge).to_have_text("Copied")
    assert page.evaluate("navigator.clipboard.readText()") == version
    expect(badge).to_have_text(version)
    expect(drawer).to_have_css("width", "280px")
    # Draggable sidebar width (264-420) persists across reload.
    expect(page.locator(".mp-sidebar-handle")).to_be_visible()
    drag_sidebar_handle(page, 40)
    expect(drawer).to_have_css("width", "320px")
    page.reload()
    expect(page.locator('[data-drawer="sessions"]')).to_have_css("width", "320px")
    drag_sidebar_handle(page, -40)
    expect(page.locator('[data-drawer="sessions"]')).to_have_css("width", "280px")
    drawer = page.locator('[data-drawer="sessions"]')
    page.set_viewport_size({"width": 768, "height": 768})
    expect(drawer).to_have_css("width", "56px")
    for width in (390, 320):
        page.set_viewport_size({"width": width, "height": 720})
        expect(shell).to_have_attribute("data-layout", "phone")
        expect(drawer).to_be_hidden()
        bounds = [
            page.locator(selector).bounding_box()
            for selector in (".mp-permission", ".mp-model", ".mp-send")
        ]
        for box in bounds:
            assert box and box["width"] > 0 and box["x"] + box["width"] <= width, bounds
        for left, right in zip(bounds, bounds[1:], strict=False):
            assert left and right and left["x"] + left["width"] <= right["x"], bounds
    page.get_by_label("Open sessions").click()
    expect(drawer).to_be_visible()
    expect(drawer).to_have_attribute("role", "dialog")
    expect(drawer).to_have_attribute("aria-modal", "true")
    page.locator(".mp-scrim").click(position={"x": 310, "y": 150})
    expect(drawer).to_be_hidden()
    expect(drawer).to_have_attribute("role", "navigation")
    page.keyboard.press("Control+k")
    expect(drawer.locator("input:visible")).to_be_focused()
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()
    expect(page.get_by_label("Open sessions")).to_be_focused()
    page.get_by_label("Open sessions").click()
    drawer.get_by_text("Plugins", exact=True).click()
    expect(drawer).to_be_hidden()
    page.get_by_label("Configure Shell").click()
    expect(page.get_by_text("Output cap per stream", exact=True)).to_be_visible()
    page.get_by_label("Close settings").click()
    page.set_viewport_size({"width": 1280, "height": 800})
    expect(drawer).to_have_css("width", "280px")
    for _ in range(2):
        drawer.get_by_text("New Session", exact=True).first.click()
        expect(page.get_by_role("textbox", name="Message", exact=True)).to_be_focused()
    expect(drawer.get_by_text("New Session", exact=True)).to_have_count(
        2, timeout=20000
    )
    # Wheel over the drawer's chrome hands off into the session list.
    session_list = drawer.locator(".overflow-y-auto")
    for i in range(25):
        if session_list.evaluate("el => el.scrollHeight > el.clientHeight + 50"):
            break
        # An untouched draft is reused; touch it so each click adds a row.
        page.get_by_role("textbox", name="Message", exact=True).click()
        page.keyboard.type(f"draft {i}")
        drawer.get_by_text("New Session", exact=True).first.click()
    page.locator('[data-drawer="sessions"] [aria-label="MAGITECH"]').hover()
    page.mouse.wheel(0, 800)
    wait_until(
        page, lambda: session_list.evaluate("el => el.scrollTop") > 0, "wheel handoff"
    )


def check_theme(page: Page) -> None:
    root = page.locator("html")
    page.emulate_media(color_scheme="dark")
    expect(root).to_have_attribute("data-ds-dark-theme", "true")
    page.keyboard.press("Control+,")
    page.locator('.mp-theme-choice[data-theme-mode="light"]').click()
    expect(root).to_have_attribute("data-ds-dark-theme", "false")
    page.get_by_label("Close settings").click()
    page.reload()
    expect(page.locator(".mp-shell")).to_be_visible()
    expect(root).to_have_attribute("data-ds-dark-theme", "false")


def check_settings(page: Page) -> None:
    """Only deliberate navigation updates the saved Settings section."""
    url = page.url
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    selected = dialog.locator('[aria-current="page"][data-settings-section]')
    page.keyboard.press("Control+,")
    expect(selected).to_have_attribute("data-settings-section", "general")
    dialog.get_by_role("button", name="Models", exact=True).click()
    expect(selected).to_have_attribute("data-settings-section", "models")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    for reload_page in (False, True):
        if reload_page:
            page.reload()
            expect(page.locator(".mp-shell")).to_be_visible()
        page.keyboard.press("Control+,")
        expect(selected).to_have_attribute("data-settings-section", "models")
        page.mouse.click(8, 8)
        expect(dialog).to_be_hidden()
    page.set_viewport_size({"width": 360, "height": 750})
    page.goto(url + "?settings=shell")
    expect(selected).to_have_attribute("data-settings-section", "shell")
    expect(dialog.get_by_text("Output cap per stream", exact=True)).to_be_visible()
    expect(selected).to_be_focused()
    expect(selected).to_be_in_viewport(ratio=0.99)
    expect(dialog.locator(".mp-settings")).to_have_css("width", "360px")
    dialog.get_by_label("Close settings").click()
    expect(dialog).to_be_hidden()
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(url)
    expect(page.locator(".mp-shell")).to_be_visible()
    page.keyboard.press("Control+,")
    expect(selected).to_have_attribute("data-settings-section", "models")
    expect(selected).to_be_focused()
    page.evaluate("""Object.defineProperty(window, 'localStorage', {
        get() { throw new DOMException('Blocked', 'SecurityError') }, configurable: true
    })""")
    dialog.get_by_role("button", name="General", exact=True).click()
    expect(selected).to_have_attribute("data-settings-section", "general")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    page.keyboard.press("Control+,")
    expect(selected).to_have_attribute("data-settings-section", "general")
    expect(selected).to_be_focused()
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    # Reload discards the temporary property override, restoring the native
    # getter for the remaining checks without changing persisted preferences.
    page.reload()
    expect(page.locator(".mp-shell")).to_be_visible()
    assert (
        page.evaluate("localStorage.getItem('magiplace.settings.section')") == "models"
    )
    # Onboarding flow: all four steps, selection persistence, completion.
    page.keyboard.press("Control+,")
    dialog.get_by_role("button", name="Onboarding", exact=True).click()
    expect(dialog.get_by_text("Welcome to Magiplace", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Get Started").click()
    expect(dialog.get_by_text("Starting Credit", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Continue Later").click()
    expect(dialog.get_by_text("How will you use Magiplace?")).to_be_visible()
    dialog.locator('[data-onboarding-purpose="development"]').click()
    dialog.get_by_role("button", name="Next").click()
    wait_until(
        page,
        lambda: dialog.get_by_text("Response Detail Level").is_visible(),
        "onboarding process step",
    )
    dialog.locator('[data-onboarding-process="detailed"]').click()
    dialog.get_by_role("button", name="Finish").click()
    wait_until(
        page,
        lambda: dialog.get_by_text("You're all set!").is_visible(),
        "onboarding completion",
    )
    dialog.get_by_role("button", name="Restart setup").click()
    wait_until(
        page,
        lambda: dialog.get_by_text("Welcome to Magiplace", exact=True).is_visible(),
        "onboarding restart",
    )
    dialog.get_by_role("button", name="Skip setup").click()
    wait_until(
        page,
        lambda: dialog.get_by_text("You're all set!").is_visible(),
        "onboarding skip",
    )
    page.keyboard.press("Escape")


def check_shortcuts(page: Page) -> None:
    """Each press reaches only its intended owner, including after reload."""
    # Press Ctrl+/ to open the shortcuts modal
    page.keyboard.press("Control+/")
    # Wait for the shortcuts modal dialog to be fully mounted
    dialog = page.locator('[role="dialog"][aria-label="Keyboard Shortcuts"]')
    expect(dialog).to_be_visible(timeout=20000)
    # Scope search to the dialog to avoid multiple matches
    search = dialog.locator('input[placeholder="Search shortcuts..."]')
    expect(search).to_be_visible(timeout=10000)
    expect(search).to_be_focused(timeout=5000)
    edit = page.get_by_role("button", name="Edit Toggle left sidebar")
    restore = page.get_by_role("button", name="Restore Toggle left sidebar")
    recorder = page.get_by_label("Press a shortcut", exact=True)
    save = page.get_by_role("button", name="Save", exact=True)
    cancel = page.get_by_role("button", name="Cancel", exact=True)
    drawer = page.locator('[data-drawer="sessions"]')

    def open_editor() -> None:
        page.keyboard.press("Control+/")
        expect(search).to_be_focused()
        expect(page.get_by_text("Fixed", exact=True)).to_be_visible()
        rows = page.locator(".mp-shortcut")
        expect(rows.first).to_be_visible()
        assert rows.evaluate_all("""rows => rows.every(row =>
            row.scrollHeight <= row.clientHeight + 1 && row.scrollWidth <= row.clientWidth + 1
        )""")
        search.fill("Toggle left")
        expect(page.get_by_text("Toggle right sidebar", exact=True)).to_be_hidden()
        edit.click()
        expect(recorder).to_be_focused()
        expect(recorder).to_have_value("Ctrl+B")

    page.set_viewport_size({"width": 360, "height": 780})
    open_editor()
    page.keyboard.press("Alt+b")
    expect(recorder).to_have_value("alt+b")
    page.keyboard.press("Tab")
    expect(cancel).to_be_focused()
    expect(recorder).to_have_value("alt+b")
    page.keyboard.press("Tab")
    expect(save).to_be_focused()
    page.keyboard.press("Enter")
    expect(recorder).to_be_hidden()
    expect(restore).to_be_visible()
    page.keyboard.press("Escape")
    expect(search).to_be_hidden()

    page.set_viewport_size({"width": 1280, "height": 800})
    page.reload()
    # The empty drawer mounts before startup has loaded saved bindings.
    # Session titles arrive after the shortcut settings in _hydrate_startup.
    expect(drawer.get_by_text("Release summary", exact=True)).to_be_visible(
        timeout=20000
    )
    expect(drawer).to_have_css("width", "280px")
    page.keyboard.press("Alt+b")
    expect(drawer).to_have_css("width", "56px")
    page.keyboard.press("Alt+b")
    expect(drawer).to_have_css("width", "280px")
    page.keyboard.press("Control+/")
    expect(search).to_be_focused()
    restore.click()
    expect(restore).to_be_hidden()
    edit.click()
    expect(recorder).to_be_focused()
    expect(recorder).to_have_value("Ctrl+B")
    # Ctrl+, opens Settings globally. It must stay inside the recorder.
    page.keyboard.press("Control+,")
    expect(recorder).to_have_value("ctrl+,")
    expect(page.get_by_role("dialog", name="Settings", exact=True)).to_have_count(0)
    page.keyboard.press("Control+Enter")
    expect(recorder).to_have_value("ctrl+enter")
    save.click()
    expect(page.get_by_text("Enter is reserved for the composer")).to_be_visible()
    expect(recorder).to_be_visible()
    recorder.focus()
    page.keyboard.press("Control+n")
    expect(recorder).to_have_value("ctrl+n")
    save.click()
    expect(page.get_by_text("That combination is already in use")).to_be_visible()
    expect(recorder).to_be_visible()
    page.keyboard.press("Escape")
    expect(recorder).to_be_hidden()
    expect(search).to_be_visible()
    page.keyboard.press("Escape")
    expect(search).to_be_hidden()
    page.keyboard.press("Control+b")
    expect(drawer).to_have_css("width", "56px")
    page.keyboard.press("Control+b")
    expect(drawer).to_have_css("width", "280px")


def drag_width_handle(page: Page, side: str, dx: float) -> None:
    box = page.locator(f'.mp-width-handle[data-side="{side}"]').bounding_box()
    assert box is not None
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    expect(page.locator(f'.mp-width-handle[data-side="{side}"]')).to_have_attribute(
        "data-dragging", ""
    )
    page.mouse.move(x + dx, y, steps=5)
    page.mouse.up()


def drag_tools_handle(page: Page, dx: float) -> None:
    wait_until(
        page,
        lambda: page.locator(".mp-tools-handle").is_visible(),
        "tools handle visible",
    )
    box = page.locator(".mp-tools-handle").bounding_box()
    assert box is not None
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    expect(page.locator(".mp-tools-handle")).to_have_attribute("data-dragging", "")
    page.mouse.move(x + dx, y, steps=5)
    page.mouse.up()


def check_conversation(page: Page) -> None:
    drawer = page.locator('[data-drawer="sessions"]')
    drawer.get_by_text("Release summary", exact=True).click()
    expect(page.locator(".mp-header").get_by_text("Release summary")).to_be_visible()
    timeline = page.locator(".mp-timeline")
    expect(timeline.get_by_text("What changed in this release?")).to_be_visible()
    expect(timeline.get_by_text("The sidebar adapts to your window.")).to_be_visible()
    expect(page.locator(".mp-hero")).to_be_hidden()
    # History status hints stay clear after a successful replay.
    expect(page.locator(".mp-history-hint")).to_be_hidden()
    expect(page.locator(".mp-history-error")).to_be_hidden()
    # The width handles flank the active transcript only; a 30px outward drag
    # moves both edges (60px), persists across reload, and drags back.
    handle = page.locator('.mp-width-handle[data-side="right"]')
    expect(handle).to_be_visible()
    composer_box = page.locator(".mth-composer-box")
    expect(composer_box).to_have_css("width", "712px")
    drag_width_handle(page, "right", 30)
    expect(composer_box).to_have_css("width", "772px")
    page.reload()
    expect(composer_box).to_have_css("width", "772px")
    drawer.get_by_text("Release summary", exact=True).click()
    expect(page.locator(".mp-hero")).to_be_hidden()
    drag_width_handle(page, "right", -30)
    expect(composer_box).to_have_css("width", "712px")
    # The left handle grows the column outward to the left.
    drag_width_handle(page, "left", -20)
    expect(composer_box).to_have_css("width", "752px")
    drag_width_handle(page, "left", 20)
    expect(composer_box).to_have_css("width", "712px")
    page.get_by_label("Toggle workspace tools").click()
    tools = page.locator('[data-drawer="tools"]')
    expect(tools).to_be_visible()
    expect(page.locator(".mp-send")).to_be_in_viewport()
    # Tools width: 45vw default (576px at 1280), drag to the 400px center
    # floor (600px), persist across reload, drag back.
    expect(tools).to_have_css("width", "576px")
    drag_tools_handle(page, -24)
    expect(tools).to_have_css("width", "600px")
    page.reload()
    drawer.get_by_text("Release summary", exact=True).click()
    page.get_by_label("Toggle workspace tools").click()
    tools = page.locator('[data-drawer="tools"]')
    expect(tools).to_have_css("width", "600px")
    drag_tools_handle(page, 24)
    expect(tools).to_have_css("width", "576px")
    # Files tab activates; inspector scrollbars stay quiet until hover.
    files_btn = tools.get_by_role("button", name="Files", exact=True)
    files_btn.click()
    wait_until(
        page,
        lambda: "mth-tab-active" in (files_btn.evaluate("el => el.className") or ""),
        "files tab active",
    )

    def tools_scrollbar() -> str:
        return page.evaluate(
            """() => {
              const root = document.querySelector('[data-drawer="tools"]');
              const el = [...root.querySelectorAll('.overflow-y-auto')]
                .find(e => e.offsetParent !== null);
              return el ? getComputedStyle(el).scrollbarColor : '';
            }"""
        )

    # Focus still inside the drawer keeps its scrollbar lit (:focus-within);
    # move focus back to the transcript, then away, for the quiet state.
    page.mouse.click(400, 400)
    page.mouse.move(400, 400)
    wait_until(
        page,
        lambda: tools_scrollbar().startswith("rgba(0, 0, 0, 0)"),
        "quiet tools scrollbar",
    )
    tools.hover()
    wait_until(
        page,
        lambda: not tools_scrollbar().startswith("rgba(0, 0, 0, 0)"),
        "tools scrollbar on hover",
    )
    # Fullscreen expand covers the shell; collapsing restores docked width.
    # Header icon buttons carry no text (SVG icons): expand is the 10th
    # button, close the 11th, after the nine labeled tab buttons.
    tools.get_by_role("button", name="Toggle fullscreen inspector").click()
    wait_until(
        page,
        lambda: (tools.bounding_box() or {"width": 0})["width"] > 1200,
        "tools fullscreen",
    )
    tools.get_by_role("button", name="Toggle fullscreen inspector").click()
    expect(tools).to_have_css("width", "576px")
    # Closing from inside returns focus to the header toggle.
    files_btn.click()
    tools.get_by_role("button", name="Close inspector").click()
    expect(tools).to_be_hidden()
    wait_until(
        page,
        lambda: (
            page.evaluate("document.activeElement?.getAttribute('aria-label')")
            == "Toggle workspace tools"
        ),
        "focus returned to tools toggle",
    )


def check_automations(page: Page) -> None:
    page.locator('[data-drawer="sessions"]').get_by_text(
        "Automation tasks", exact=True
    ).click()
    page.get_by_role("button", name="New automation task").click()
    page.get_by_placeholder("Task name", exact=False).fill("shell-probe")
    page.get_by_placeholder("Prompt instruction", exact=False).fill(
        "Test the dashboard"
    )
    page.get_by_placeholder("Cron expression").fill("0 0 29 2 *")
    page.get_by_role("button", name="Create task").click()
    task = page.get_by_text("shell-probe", exact=True)
    expect(task).to_be_visible()
    page.get_by_label("Enable automation").click()
    expect(task).to_be_hidden()
    page.get_by_role("button", name="Paused", exact=True).click()
    expect(task).to_be_visible()
    search = page.get_by_placeholder("Search automation tasks")
    search.fill("absent")
    expect(task).to_be_hidden()
    search.fill("DASHBOARD")
    expect(task).to_be_visible()
    page.get_by_label("Delete automation").click()
    expect(page.get_by_text("No matching automation tasks")).to_be_visible()


def check_draft_chips(page: Page, home: Path) -> None:
    """Use the host command catalog, workspace search, skills and session list."""
    editor = page.get_by_role("textbox", name="Message", exact=True)
    menu = page.locator("[data-draft-menu]:visible")
    # A long suggestion list owns the wheel independently of the draft.
    editor.fill("/")
    expect(menu.get_by_text("/feedback", exact=True)).to_be_visible(timeout=20000)
    menu.hover()
    page.mouse.wheel(0, 260)
    wait_until(page, lambda: menu.evaluate("el => el.scrollTop > 0"), "menu scroll")
    editor.hover()
    editor.fill("/fee")
    expect(menu.get_by_text("/feedback", exact=True)).to_be_visible(timeout=20000)
    editor.press("Tab")
    expect(editor.locator("p")).to_have_attribute("data-hint", "<text>")
    editor.press_sequentially("Review $rev")
    expect(menu.get_by_text("$review", exact=True)).to_be_visible(timeout=20000)
    editor.press("Enter")
    expect(editor.locator('[data-composer-chip="skill"]')).to_have_text("$review")
    expect(editor.locator("p")).not_to_have_attribute("data-hint", "<text>")
    editor.press_sequentially("@notes")
    expect(menu.get_by_text("notes.md", exact=True)).to_be_visible(timeout=20000)
    editor.press("Tab")
    file = editor.locator('[data-composer-chip="file"]')
    expect(file).to_have_text("@notes.md")
    expect(file).to_have_attribute("title", f"@{home}/notes.md")
    editor.press_sequentially("in @Rele")
    menu.get_by_text("@Release summary", exact=True).click()
    expect(editor.locator('[data-composer-chip="session"]')).to_have_text(
        "@Release summary"
    )
    expect(editor).to_be_focused()
    expect(menu).to_have_count(0)
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    editor.press("Control+a")
    editor.press("Control+c")
    page.wait_for_function(
        "async text => (await navigator.clipboard.readText()).trim() === text",
        arg=f'/feedback Review $review @{home}/notes.md in @"Release summary"',
    )


def check_turn(page: Page, home: Path) -> None:
    """Send through the actual composer, check live activity, then replay it."""
    timeline = page.locator(".mp-timeline")
    composer = page.get_by_role("textbox", name="Message", exact=True)
    # Paging: only the latest window renders; Load older reveals the rest
    # without moving the reader's anchor turn.
    drawer = page.locator('[data-drawer="sessions"]')
    saved = drawer.get_by_text("Release summary", exact=True)
    expect(saved).to_be_visible(timeout=90000)
    check_draft_chips(page, home)
    saved.click(timeout=90000)
    wait_until(
        page,
        lambda: not page.locator(".mp-hero").is_visible(),
        "seeded replay painted",
        timeout=90,
    )
    # The button appears only once replay delivery + windowing completed.
    older = page.get_by_role("button", name="Load older messages")
    wait_until(page, lambda: older.is_visible(), "older bar after replay", timeout=90)
    # Turn 1 keeps its original seeded question; it starts hidden.
    first_question = timeline.get_by_text("What changed in this release?", exact=True)
    expect(first_question).to_be_hidden(timeout=20000)
    anchor = timeline.get_by_text("Seeded turn 6 answer.", exact=True)
    expect(anchor).to_be_visible(timeout=20000)
    # Wheel into reading mode first: only then does Load-older engage the
    # scroll anchor (pin-to-bottom would preserve position trivially).
    port = page.get_by_role("region", name="Conversation", exact=True)
    port.hover()
    page.mouse.wheel(0, -900)
    expect(page.get_by_role("button", name="Jump to latest")).to_be_visible(
        timeout=20000
    )
    anchor_box = anchor.bounding_box()
    assert anchor_box is not None
    anchor_y = anchor_box["y"]
    older.click()
    expect(first_question).to_be_visible(timeout=20000)
    expect(older).to_be_hidden()

    def anchored() -> bool:
        box = anchor.bounding_box()
        return box is not None and abs(box["y"] - anchor_y) < 60

    wait_until(page, anchored, "scroll anchor after load older")
    # Reload back to the startup session so the live-turn flow (and its own
    # reload-replay iteration) runs exactly as before on a small DOM.
    page.reload()
    expect(page.locator(".mp-hero")).to_be_visible(timeout=20000)
    expect(page.locator(".mp-model")).to_contain_text("Mock")
    # A modified Enter belongs to the composer even with a saved shortcut
    # override in the profile. It must never also collapse the sidebar.
    expect(saved).to_be_visible(timeout=90000)
    expect(drawer).to_have_css("width", "280px")
    # Reload restored the saved draft from plain text. No chip is a DOM-only label.
    expect(composer.locator("[data-composer-chip]")).to_have_text(
        ["/feedback", "$review", "@notes.md", "@Release summary"], timeout=20000
    )
    expect(composer.locator('[data-composer-chip="file"]')).to_have_attribute(
        "title", f"@{home}/notes.md"
    )
    composer.press("Control+a")
    composer.press_sequentially("Inspect the release notes")
    expect(composer.locator("[data-composer-chip]")).to_have_count(0)
    composer.press("Control+Enter")
    live = timeline.locator(".mp-streaming")
    expect(live.locator(".mp-activity-title")).to_have_text("Thinking", timeout=20000)
    expect(drawer).to_have_css("width", "280px")
    expect(live.locator(".mp-activity-preview")).to_be_in_viewport()
    expect(live.locator(".mp-activity-preview")).to_have_text("Check t")
    live.locator(".mp-activity-title").click()
    expect(live.locator(".mp-thought-body strong")).to_have_text("Check t")
    expect(live.locator(".mp-thought-body")).to_be_in_viewport(ratio=0.99)
    (home / "continue-reasoning").touch()
    expect(timeline.locator('.mp-tool[data-status="running"]')).to_be_visible(
        timeout=20000
    )
    expect(page.get_by_label("Stop response")).to_be_visible(timeout=20000)
    expect(timeline.locator(".mp-tool-status")).to_have_text("Running")
    expect(page.locator(".mp-header")).to_contain_text("Active")
    # The live turn's assistant bubble stays hidden while its work rows run.
    expect(timeline.locator(".group > .mth-markdown").last).to_be_hidden()
    expect(timeline.locator(".mp-tool .mp-activity-preview")).to_have_text(
        "notes.md · Verify the release date."
    )
    (home / "notes-1").touch()
    expect(timeline.locator(".mp-stream-answer")).to_have_text(
        "The notes", timeout=20000
    )
    expect(page.get_by_label("Stop response")).to_be_visible()
    expect(timeline.locator(".mp-stream-answer")).to_be_in_viewport()
    (home / "continue-text").touch()
    for replay in (False, True):
        if replay:
            page.reload()
        expect(timeline.get_by_text("The notes are ready.", exact=True)).to_be_visible(
            timeout=20000
        )
        expect(
            timeline.get_by_text("Inspect the release notes", exact=True)
        ).to_have_count(1, timeout=20000)
        expect(live).to_have_count(0)
        expect(timeline.locator(".mp-tool")).to_be_hidden()
        timeline.get_by_text("Worked for ", exact=False).click()
        rows = timeline.locator(".mp-activity-title")
        expect(rows).to_have_text(["Thinking", "inspect_notes", "Thinking"])
        expect(timeline.locator(".mp-progress")).to_have_text("I’ll check.")
        expect(timeline.locator(".mp-activity-preview")).to_have_text(
            [
                "Check the notes",
                "notes.md · Verify the release date.",
                "Review the result",
            ]
        )
        expect(timeline.locator(".mp-tool-status")).to_have_text("Completed")
        if replay:
            rows.first.click()
        # The disclosure opened while streaming stays open through settlement.
        expect(timeline.locator(".mp-thought-body strong")).to_have_text(
            "Check the notes"
        )
        rows.nth(1).click()
        expect(timeline.locator(".mp-tool-reason")).to_have_text(
            "Verify the release date."
        )
        expect(timeline.locator(".mp-tool-reason")).to_be_visible()
        expect(timeline.locator(".mp-activity-data")).to_have_text(
            [
                '{ "path": "notes.md", "tool_use_reason": "Verify the release date." }',
                "Release notes verified",
            ]
        )
        expect(timeline.locator(".mp-thought-body").first).to_be_visible(timeout=20000)
        expect(page.locator(".mp-send")).to_be_in_viewport(timeout=20000)
    page.set_viewport_size({"width": 360, "height": 720})
    expect(timeline.locator(".mp-tool")).to_be_visible(timeout=20000)
    assert timeline.evaluate("el => el.scrollWidth <= el.clientWidth")
    composer.fill("Check once more")
    page.locator(".mp-send").click()
    expect(timeline.locator('.mp-tool[data-status="running"]')).to_be_visible(
        timeout=20000
    )
    page.get_by_label("Stop response").click()
    expect(timeline.get_by_text("Stopped", exact=True).first).to_be_visible(
        timeout=20000
    )
    expect(timeline.locator('.mp-tool[data-status="running"]')).to_have_count(
        0, timeout=20000
    )
    expect(timeline.locator(".mp-tool-status")).to_have_text(["Completed", "Stopped"])
    expect(timeline.get_by_text("The notes are ready.", exact=True)).to_have_count(
        1, timeout=20000
    )
    expect(page.locator(".mp-send")).to_be_in_viewport(timeout=20000)

    check_reading_position(page, home)
    # The compact label must expand to the full path on send and replay.
    composer.fill("Read the source @notes")
    menu = page.locator("[data-draft-menu]:visible")
    # Earlier tool calls also created notes-1 and notes-5 in the workspace.
    menu.get_by_text("notes.md", exact=True).click(timeout=20000)
    expect(composer.locator('[data-composer-chip="file"]')).to_have_text("@notes.md")
    composer.press("Enter")
    for replay in (False, True):
        if replay:
            page.reload()
        expect(timeline.get_by_text("The notes are ready.", exact=True)).to_have_count(
            3, timeout=20000
        )
        expect(
            timeline.get_by_text(f"Read the source @{home}/notes.md", exact=True)
        ).to_be_visible(timeout=20000)
        group = timeline.locator(".mp-activity").last
        group.locator(".q-item").first.click()
        group.get_by_text("Read file", exact=True).click()
        expect(group.locator(".mp-source-line")).to_have_count(8)
        group.get_by_role("button", name="Show 4 more lines").click()
        expect(group.locator(".mp-source-line")).to_have_count(12)
        expect(group.locator(".mp-source-line").last).to_contain_text("Item <b>11</b>")
        expect(group.locator(".mp-source-line b")).to_have_count(0, timeout=20000)
        group.locator(".mp-tool").first.get_by_text("Raw details").click()
        expect(
            group.locator(".mp-tool").first.locator(".mp-activity-data").last
        ).to_contain_text("<path>")
        group.get_by_text("Read file", exact=True).click()
        group.get_by_text("Search files", exact=True).click()
        search = group.locator(".mp-tool").filter(has_text="Search files")
        expect(search.locator(".mp-tool-reason")).to_have_text(
            "Find entries to revise."
        )
        expect(search.locator(".mp-result header")).to_contain_text(
            "Item · Found 12 matches"
        )
        expect(search.locator(".mp-result-body")).to_contain_text(
            "Line 12: Item <b>11</b>"
        )
        search.get_by_role("button", name="Show 5 more lines").click()
        expect(search.locator(".mp-result-body")).to_contain_text(
            "Line 6: Item <b>5</b>"
        )
        expect(search.locator(".mp-result-body b")).to_have_count(0)
        group.get_by_text("Search files", exact=True).click()
        group.get_by_text("Edit file", exact=True).click()
        expect(group.locator(".mp-removed")).to_have_text("-Item <b>1</b>")
        expect(group.locator(".mp-added")).to_have_text("+Revised")
        group.get_by_text("Run command", exact=True).click()
        expect(group.locator(".mp-result-body").last).to_have_text("verified")
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        group.get_by_role("button", name="Copy command").click()
        expect(group.get_by_role("button", name="Copied")).to_be_visible(timeout=20000)
        assert page.evaluate("navigator.clipboard.readText()") == "printf verified"
        assert group.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        page.set_viewport_size({"width": 360, "height": 780})
        # The whole transcript must fit narrow screens (no sideways clip
        # at the Quasar scroll container that actually clips it).
        assert page.locator(".mp-timeline .q-scrollarea__container").evaluate(
            "el => el.scrollWidth <= el.clientWidth + 1"
        )

    composer.fill("Interrupt a draft")
    page.locator(".mp-send").click()
    expect(timeline.locator(".mp-stream-answer")).to_have_text(
        "Partial answer", timeout=20000
    )
    page.get_by_label("Stop response").click()
    expect(live).to_have_count(0, timeout=20000)
    expect(page.locator(".mp-send")).to_be_visible(timeout=20000)
    for replay in (False, True):
        if replay:
            page.reload()
        expect(timeline.get_by_text("Partial answer", exact=True)).to_have_count(
            1, timeout=20000
        )
        expect(live).to_have_count(0)


def check_reading_position(page: Page, home: Path) -> None:
    """A long conversation follows new replies until the reader scrolls away."""
    # The turn rail leaves narrow containers (DSH parity); run at desktop width.
    page.set_viewport_size({"width": 1280, "height": 800})
    composer = page.get_by_role("textbox", name="Message", exact=True)
    timeline = page.locator(".mp-timeline")
    latest = page.get_by_role("button", name="Jump to latest")
    composer.fill("Write a report")
    composer.press("Enter")
    last = timeline.get_by_text("Section 59 of the report.", exact=True)
    expect(last).to_be_in_viewport(timeout=20000)
    expect(latest).to_be_hidden()
    first = page.get_by_role("button", name="Jump to turn 1", exact=True)
    first.focus()
    first.press("Enter")
    expect(
        timeline.get_by_text("Inspect the release notes", exact=True)
    ).to_be_in_viewport(timeout=20000)
    expect(first).to_have_attribute("aria-current", "true", timeout=20000)
    expect(latest).to_be_visible(timeout=20000)
    composer.fill("Verify the report")
    composer.press("Enter")
    expect(timeline.locator('.mp-tool[data-status="running"]')).to_be_in_viewport(
        timeout=20000
    )
    first.click()
    expect(latest).to_be_visible(timeout=20000)
    (home / "notes-5").touch()
    expect(timeline.get_by_text("The notes are ready.", exact=True)).to_have_count(
        2, timeout=20000
    )
    expect(
        timeline.get_by_text("Inspect the release notes", exact=True)
    ).to_be_in_viewport(timeout=20000)
    latest.click()
    expect(
        timeline.get_by_text("The notes are ready.", exact=True).last
    ).to_be_in_viewport(timeout=20000)
    expect(latest).to_be_hidden()
    expect(page.get_by_role("button", name="Jump to turn 4")).to_have_attribute(
        "aria-current", "true"
    )

    # Wheel navigation must release follow independently of the turn buttons.
    page.set_viewport_size({"width": 1280, "height": 800})
    port = page.get_by_role("region", name="Conversation", exact=True)
    port.hover()
    page.mouse.wheel(0, -900)
    expect(latest).to_be_visible(timeout=20000)
    expect(page.get_by_role("button", name="Jump to turn 3")).to_have_attribute(
        "aria-current", "true"
    )
    position = port.evaluate("el => el.scrollTop")
    drawer = page.locator('[data-drawer="sessions"]')
    drawer.get_by_text("Release summary", exact=True).click()
    # Seeded history arrives windowed: turn 1 loads via the older bar.
    older = page.get_by_role("button", name="Load older messages")
    expect(older).to_be_visible(timeout=20000)
    expect(timeline.get_by_text("The sidebar adapts to your window.")).to_be_hidden(
        timeout=20000
    )
    older.click()
    expect(timeline.get_by_text("The sidebar adapts to your window.")).to_be_visible(
        timeout=20000
    )
    expect(latest).to_be_hidden()
    drawer.get_by_text("New Session", exact=True).last.click()
    expect(timeline.get_by_text("Section 59 of the report.", exact=True)).to_be_visible(
        timeout=20000
    )
    expect(latest).to_be_visible(timeout=20000)
    page.wait_for_function(
        "top => Math.abs(document.querySelector('.mp-transcript').scrollTop - top) < 4",
        arg=position,
    )
    latest.click()
    expect(latest).to_be_hidden()

    # Wheel over the (spent) composer draft chains into the transcript.
    page.get_by_role("textbox", name="Message", exact=True).hover()
    page.mouse.wheel(0, -900)
    expect(latest).to_be_visible(timeout=20000)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument(
        "--turn",
        action="store_true",
        help="Exercise live and saved tool turns with a local model",
    )
    args = parser.parse_args()
    with (
        host(desktop=args.desktop, turn=args.turn) as (url, home),
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(
            viewport={"width": 1280, "height": 800}, color_scheme="light"
        )
        # Replaying a long seeded history patches hundreds of elements on
        # the client; allow for slow headless environments.
        page.set_default_timeout(20000)
        errors = []
        page.on("pageerror", errors.append)
        page.goto(url)
        expect(page.locator(".mp-titlebar")).to_have_count(int(args.desktop))
        if args.desktop:
            page.get_by_label("Maximize", exact=True).click()
            page.get_by_label("Restore", exact=True).click()
        if args.turn:
            check_turn(page, home)
        else:
            check_layout(page)
            check_theme(page)
            check_settings(page)
            check_shortcuts(page)
            check_conversation(page)
            check_automations(page)
        assert not errors, errors
        if args.desktop:
            page.get_by_label("Close window").click()
        browser.close()
    print("Shell checks passed")


if __name__ == "__main__":
    main()
