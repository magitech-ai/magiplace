"""ShellController skill-catalog wiring: host skills/list -> composer."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.shell_controller import ShellController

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

ROWS = [
    {"name": "adr-cli", "description": "Write ADRs", "modelInvocable": True},
    {"name": "secret-one", "description": "Yours only", "modelInvocable": False},
]


class _SkillsTransport:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        if method == "skills/list":
            if self.fail:
                raise RuntimeError("skills unavailable")
            return {"skills": ROWS}
        if method == "permission/set":
            return {"currentValue": params["preset"]}
        if method == "permission/catalog":
            return {
                "options": [{"value": "workspace-write", "name": "workspace-write"}],
                "defaultPreset": "workspace-write",
                "current": "workspace-write",
            }
        return {"ok": True}


@pytest.fixture
async def skills_gui() -> AsyncIterator[User]:
    @ui.page("/skills-probe")
    def _probe_page() -> None:
        ui.label("skills-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _SkillsTransport) -> ShellController:
    return ShellController(
        HostContract(transport),  # type: ignore[arg-type]
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


async def test_load_skill_catalog_populates_composer(skills_gui: User) -> None:
    await skills_gui.open("/skills-probe")
    with skills_gui:
        controller = _controller(_SkillsTransport())
        await controller.load_skill_catalog()
    assert controller.app.composer.skill_catalog == ROWS


async def test_load_skill_catalog_swallows_host_errors(skills_gui: User) -> None:
    await skills_gui.open("/skills-probe")
    with skills_gui:
        controller = _controller(_SkillsTransport(fail=True))
        await controller.load_skill_catalog()
    assert controller.app.composer.skill_catalog == []
    await asyncio.sleep(0)  # keep async parity with sibling tests


def test_default_contract_discovers_user_skills(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The web host mounts the skills filesystem provider over ~/.agents/skills."""
    from magiplace import cli

    home = tmp_path / "home"
    skill_dir = home / ".agents" / "skills" / "probe-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: probe-skill\ndescription: Probe skill\n---\nBody.\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "magimoire"))

    contract = cli.default_contract("web", storage_dir=tmp_path / "sessions")
    result = asyncio.run(contract.invoke(Principal("owner", "probe"), "skills.list"))
    assert result == {
        "skills": [
            {
                "name": "probe-skill",
                "description": "Probe skill",
                "modelInvocable": True,
                "userInvocable": True,
            }
        ]
    }
