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


def seed_conversation() -> None:
    """Write one genuine saved turn without making a model request."""
    context = default_contract().transport.context
    sessions = context.sessions
    session = sessions.create("check-release")
    session.append("turn/start", {"turn": 1})
    session.append(
        "user/message",
        {
            "content": [{"type": "text", "text": "What changed in this release?"}],
            "source": {"kind": "user"},
        },
        surface_op="append",
    )
    context.sessionTitle.rename(session, "Release summary")
    session.append("step/start", {"turn": 1, "step": 1})
    session.append(
        "assistant/message",
        {
            "turn": 1,
            "step": 1,
            "stream": [],
            "message": {
                "id": "a-1",
                "role": "assistant",
                "source": {"kind": "model", "provider": "mock", "model": "mock"},
                "content": [
                    {"type": "text", "text": "The sidebar adapts to your window."}
                ],
            },
        },
        surface_op="append",
    )
    session.append("step/end", {"turn": 1, "step": 1})
    session.append("turn/end", {"turn": 1, "reason": {"kind": "completed"}})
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
            seed_conversation()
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


def wait_until(page: Page, check, what: str) -> None:
    deadline = monotonic() + 6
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
        expect(page.locator(".mp-composer textarea")).to_be_focused()
    expect(drawer.get_by_text("New Session", exact=True)).to_have_count(2)
    # Wheel over the drawer's chrome hands off into the session list.
    session_list = drawer.locator(".overflow-y-auto")
    for i in range(25):
        if session_list.evaluate("el => el.scrollHeight > el.clientHeight + 50"):
            break
        # An untouched draft is reused; touch it so each click adds a row.
        page.locator(".mp-composer textarea").click()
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


def check_conversation(page: Page) -> None:
    drawer = page.locator('[data-drawer="sessions"]')
    drawer.get_by_text("Release summary", exact=True).click()
    expect(page.locator(".mp-header").get_by_text("Release summary")).to_be_visible()
    timeline = page.locator(".mp-timeline")
    expect(timeline.get_by_text("What changed in this release?")).to_be_visible()
    expect(timeline.get_by_text("The sidebar adapts to your window.")).to_be_visible()
    expect(page.locator(".mp-hero")).to_be_hidden()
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
    expect(page.locator('[data-drawer="tools"]')).to_be_visible()
    expect(page.locator(".mp-send")).to_be_in_viewport()
    page.get_by_label("Toggle workspace tools").click()
    expect(page.locator('[data-drawer="tools"]')).to_be_hidden()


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


def check_turn(page: Page, home: Path) -> None:
    """Send through the actual composer, check live activity, then replay it."""
    timeline = page.locator(".mp-timeline")
    composer = page.locator(".mp-composer textarea")
    expect(page.locator(".mp-model")).to_contain_text("Mock")
    composer.fill("Inspect the release notes")
    composer.press("Enter")
    expect(timeline.locator('.mp-tool[data-status="running"]')).to_be_visible()
    expect(page.get_by_label("Stop response")).to_be_visible()
    expect(timeline.locator(".mp-tool-status")).to_have_text("Running")
    expect(page.locator(".mp-header")).to_contain_text("Active")
    expect(timeline.locator(".group > .mth-markdown")).to_be_hidden()
    (home / "notes-1").touch()
    for replay in (False, True):
        if replay:
            page.reload()
        expect(timeline.get_by_text("The notes are ready.", exact=True)).to_be_visible()
        expect(
            timeline.get_by_text("Inspect the release notes", exact=True)
        ).to_have_count(1)
        expect(timeline.locator(".mp-tool")).to_be_hidden()
        timeline.get_by_text("Worked for ", exact=False).click()
        rows = timeline.locator(".mp-activity-title")
        expect(rows).to_have_text(["Thinking", "inspect_notes", "Thinking"])
        expect(timeline.locator(".mp-progress")).to_have_text("I’ll check.")
        expect(timeline.locator(".mp-activity-preview")).to_have_text(
            ["Check the notes", "notes.md", "Review the result"]
        )
        expect(timeline.locator(".mp-tool-status")).to_have_text("Completed")
        rows.first.click()
        expect(timeline.locator(".mp-thought-body strong")).to_have_text(
            "Check the notes"
        )
        rows.nth(1).click()
        expect(timeline.locator(".mp-activity-data")).to_have_text(
            ['{ "path": "notes.md" }', "Release notes verified"]
        )
        expect(timeline.locator(".mp-thought-body").first).to_be_visible()
        expect(page.locator(".mp-send")).to_be_in_viewport()
    page.set_viewport_size({"width": 360, "height": 720})
    expect(timeline.locator(".mp-tool")).to_be_visible()
    assert timeline.evaluate("el => el.scrollWidth <= el.clientWidth")
    composer.fill("Check once more")
    page.locator(".mp-send").click()
    expect(timeline.locator('.mp-tool[data-status="running"]')).to_be_visible()
    page.get_by_label("Stop response").click()
    expect(timeline.get_by_text("Stopped", exact=True).first).to_be_visible()
    expect(timeline.locator('.mp-tool[data-status="running"]')).to_have_count(0)
    expect(timeline.locator(".mp-tool-status")).to_have_text(["Completed", "Stopped"])
    expect(timeline.get_by_text("The notes are ready.", exact=True)).to_have_count(1)
    expect(page.locator(".mp-send")).to_be_in_viewport()

    check_reading_position(page, home)
    composer.fill("Read the source")
    composer.press("Enter")
    for replay in (False, True):
        if replay:
            page.reload()
        expect(timeline.get_by_text("The notes are ready.", exact=True)).to_have_count(
            3
        )
        group = timeline.locator(".mp-activity").last
        group.locator(".q-item").first.click()
        group.get_by_text("read_file", exact=True).click()
        expect(group.locator(".mp-source-line")).to_have_count(8)
        group.get_by_role("button", name="Show 4 more lines").click()
        expect(group.locator(".mp-source-line")).to_have_count(12)
        expect(group.locator(".mp-source-line").last).to_contain_text("Item <b>11</b>")
        expect(group.locator(".mp-source-line b")).to_have_count(0)
        group.locator(".mp-tool").first.get_by_text("Raw details").click()
        expect(
            group.locator(".mp-tool").first.locator(".mp-activity-data").last
        ).to_contain_text("<path>")
        group.get_by_text("read_file", exact=True).click()
        group.get_by_text("edit_file", exact=True).click()
        expect(group.locator(".mp-removed")).to_have_text("-Item <b>1</b>")
        expect(group.locator(".mp-added")).to_have_text("+Revised")
        group.get_by_text("bash", exact=True).click()
        expect(group.locator(".mp-result-body").last).to_have_text("verified")
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        group.get_by_role("button", name="Copy command").click()
        expect(group.get_by_role("button", name="Copied")).to_be_visible()
        assert page.evaluate("navigator.clipboard.readText()") == "printf verified"
        assert group.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        page.set_viewport_size({"width": 360, "height": 780})


def check_reading_position(page: Page, home: Path) -> None:
    """A long conversation follows new replies until the reader scrolls away."""
    # The turn rail leaves narrow containers (DSH parity); run at desktop width.
    page.set_viewport_size({"width": 1280, "height": 800})
    composer = page.locator(".mp-composer textarea")
    timeline = page.locator(".mp-timeline")
    latest = page.get_by_role("button", name="Jump to latest")
    composer.fill("Write a report")
    composer.press("Enter")
    last = timeline.get_by_text("Section 59 of the report.", exact=True)
    expect(last).to_be_in_viewport()
    expect(latest).to_be_hidden()
    first = page.get_by_role("button", name="Jump to turn 1", exact=True)
    first.focus()
    first.press("Enter")
    expect(
        timeline.get_by_text("Inspect the release notes", exact=True)
    ).to_be_in_viewport()
    expect(first).to_have_attribute("aria-current", "true")
    expect(latest).to_be_visible()
    composer.fill("Verify the report")
    composer.press("Enter")
    expect(timeline.locator('.mp-tool[data-status="running"]')).to_be_in_viewport()
    first.click()
    expect(latest).to_be_visible()
    (home / "notes-5").touch()
    expect(timeline.get_by_text("The notes are ready.", exact=True)).to_have_count(2)
    expect(
        timeline.get_by_text("Inspect the release notes", exact=True)
    ).to_be_in_viewport()
    latest.click()
    expect(
        timeline.get_by_text("The notes are ready.", exact=True).last
    ).to_be_in_viewport()
    expect(latest).to_be_hidden()
    expect(page.get_by_role("button", name="Jump to turn 4")).to_have_attribute(
        "aria-current", "true"
    )

    # Wheel navigation must release follow independently of the turn buttons.
    page.set_viewport_size({"width": 1280, "height": 800})
    port = page.get_by_role("region", name="Conversation", exact=True)
    port.hover()
    page.mouse.wheel(0, -900)
    expect(latest).to_be_visible()
    expect(page.get_by_role("button", name="Jump to turn 3")).to_have_attribute(
        "aria-current", "true"
    )
    position = port.evaluate("el => el.scrollTop")
    drawer = page.locator('[data-drawer="sessions"]')
    drawer.get_by_text("Release summary", exact=True).click()
    expect(timeline.get_by_text("The sidebar adapts to your window.")).to_be_visible()
    expect(latest).to_be_hidden()
    drawer.get_by_text("New Session", exact=True).last.click()
    expect(
        timeline.get_by_text("Section 59 of the report.", exact=True)
    ).to_be_visible()
    expect(latest).to_be_visible()
    page.wait_for_function(
        "top => Math.abs(document.querySelector('.mp-transcript').scrollTop - top) < 4",
        arg=position,
    )
    latest.click()
    expect(latest).to_be_hidden()

    # Wheel over the (spent) composer draft chains into the transcript.
    page.locator(".mp-composer textarea").hover()
    page.mouse.wheel(0, -900)
    expect(latest).to_be_visible()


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
        page.set_default_timeout(6000)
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
            check_conversation(page)
            check_automations(page)
        assert not errors, errors
        if args.desktop:
            page.get_by_label("Close window").click()
        browser.close()
    print("Shell checks passed")


if __name__ == "__main__":
    main()
