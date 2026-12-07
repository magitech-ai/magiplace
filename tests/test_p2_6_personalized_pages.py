"""Tests for Personalized Pages host registry/route."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx
import pytest
from animas import Context
from nicegui import app
from nicegui.testing import User

from magiplace.auth import WebAuth
from magiplace.cli import default_contract, serve_web
from magiplace.contract import HostContract, InProcessTransport, Principal
from magiplace.desktop import DesktopApplication
from magiplace.pages import register_pages
from magiplace.personalized_pages import (
    PersonalizedPagesRegistry,
    attach_personalized_pages,
    personalized_pages_from_contract,
)
from magiplace.startup import DesktopStartup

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


class _StubTransport:
    async def call(self, method: str, params: Mapping[str, Any]) -> object:
        return {"method": method, "params": dict(params)}


@pytest.mark.asyncio
async def test_personalized_pages_registry_and_context_wiring() -> None:
    ctx = Context()
    reg, dispose = attach_personalized_pages(ctx)
    assert ctx._services["personalizedPages"] is reg

    ctx.emit(
        "personalized-page/open",
        {
            "slug": "brief",
            "title": "Morning Brief",
            "content": "# Status\nAll green",
            "format": "markdown",
        },
    )
    page = reg.get_page("brief")
    assert page is not None
    assert page.to_dict()["route"] == "/pages/brief"
    assert [p.slug for p in reg.list_pages()] == ["brief"]

    dispose()
    assert "personalizedPages" not in ctx._services
    dispose()
    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_personalized_page_route_renders_markdown_html_and_404() -> None:
    reg = PersonalizedPagesRegistry()
    reg.register_page(
        {
            "slug": "md-page",
            "title": "Markdown Dashboard",
            "content": "Hello personalized markdown",
            "format": "markdown",
        }
    )
    reg.register_page(
        {
            "slug": "html-page",
            "title": "HTML Dashboard",
            "content": "<p>Safe HTML Content</p>",
            "format": "html",
        }
    )
    contract = HostContract(_StubTransport())
    principal = Principal("owner", "probe")
    register_pages(
        contract,
        principal=principal,
        personalized_pages=reg,
        prefix="/p26",
    )
    register_pages(
        contract,
        principal=principal,
        personalized_pages=reg,
        web_auth=WebAuth(token="secret-tok"),
        prefix="/p26auth",
    )

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http_client:
            gui = User(http_client)
            await gui.open("/p26/pages/md-page")
            await gui.should_see("Markdown Dashboard")
            await gui.should_see("Hello personalized markdown")

            await gui.open("/p26/pages/html-page")
            await gui.should_see("HTML Dashboard")

            await gui.open("/p26/pages/missing-slug")
            await gui.should_see("Page not found: missing-slug")

            resp = await http_client.get(
                "/p26auth/pages/md-page", follow_redirects=False
            )
            assert resp.status_code == 401


def test_personalized_pages_wired_into_default_contract_web_and_desktop(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert personalized_pages_from_contract(HostContract(_StubTransport())) is None

    bare_ctx = Context()
    bare_transport = InProcessTransport(type("_StubCtrl", (), {"ctx": bare_ctx})())
    assert personalized_pages_from_contract(HostContract(bare_transport)) is None

    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "home"))
    contract = default_contract("web", storage_dir=tmp_path / "sessions")
    reg = personalized_pages_from_contract(contract)
    assert isinstance(reg, PersonalizedPagesRegistry)

    seen_web: dict[str, Any] = {}
    monkeypatch.setattr("magiplace.cli.load_host_env", lambda: None)

    def _capture_web_register(*_args: Any, **kwargs: Any) -> None:
        seen_web["personalized_pages"] = kwargs.get("personalized_pages")

    monkeypatch.setattr("magiplace.cli.register_pages", _capture_web_register)
    serve_web(["--no-open"], contract=contract, run=lambda **_kw: None)
    assert seen_web["personalized_pages"] is reg

    seen_desktop: dict[str, Any] = {}

    def _capture_desktop_register(*_args: Any, **kwargs: Any) -> None:
        seen_desktop["personalized_pages"] = kwargs.get("personalized_pages")

    monkeypatch.setattr("magiplace.desktop.register_pages", _capture_desktop_register)
    desktop_app = DesktopApplication(
        DesktopStartup(update_check=False),
        contract,
        Principal("owner", "desktop"),
    )
    desktop_app.register()
    assert seen_desktop["personalized_pages"] is reg
