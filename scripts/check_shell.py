"""Exercise the real Magiplace shell in Chromium with a disposable host profile.

Run `uv run --locked --with playwright python scripts/check_shell.py` for Web.
Add `--desktop` to exercise the frameless Qt host offscreen. Requires Chromium
on PATH or the Playwright Chromium browser installed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import socket
import subprocess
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
def host(*, desktop: bool) -> Iterator[str]:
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
        with subprocess.Popen(command, cwd=home, env=environment) as process:
            try:
                deadline = monotonic() + 30
                while process.poll() is None and monotonic() < deadline:
                    with socket.socket() as probe:
                        if probe.connect_ex((address, port)) == 0:
                            yield f"http://{address}:{port}/"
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


def check_layout(page: Page) -> None:
    shell = page.locator(".mp-shell")
    drawer = page.locator('[data-drawer="sessions"]')
    expect(drawer).to_have_css("width", "280px")
    expect(page.locator(".mth-composer-box")).to_have_css("width", "712px")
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
    page.locator(".mp-scrim").click(position={"x": 310, "y": 150})
    expect(drawer).to_be_hidden()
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


def check_conversation(page: Page) -> None:
    drawer = page.locator('[data-drawer="sessions"]')
    drawer.get_by_text("Release summary", exact=True).click()
    expect(page.locator(".mp-header").get_by_text("Release summary")).to_be_visible()
    timeline = page.locator(".mp-timeline")
    expect(timeline.get_by_text("What changed in this release?")).to_be_visible()
    expect(timeline.get_by_text("The sidebar adapts to your window.")).to_be_visible()
    expect(page.locator(".mp-hero")).to_be_hidden()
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", action="store_true")
    args = parser.parse_args()
    with host(desktop=args.desktop) as url, sync_playwright() as playwright:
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
