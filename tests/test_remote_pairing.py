"""Remote pairing integration: landing, endpoints, owner console (row 171)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User
from starlette.testclient import TestClient

from magiplace.auth import WEB_COOKIE_NAME, WebAuth
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.pages import _json_payload, _request_source_ip, register_pages
from magiplace.pairing import PairingService, group_code
from magiplace.remote_connection import (
    _qr_png_data_uri,
    render_pairing_landing,
    render_remote_connection_view,
)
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

TOKEN = "pairing-test-token"


class _Transport:
    async def call(self, method: str, params: Any) -> Any:
        normalized = method.replace("_", "/")
        if normalized == "settings/get":
            return {"value": {}}
        if normalized == "llm/providers/list":
            return {"providers": []}
        return {}


def _make_service() -> PairingService:
    auth = WebAuth(token=TOKEN)
    return PairingService(issue_cookie=auth.cookie_value_for)


PAIRING = _make_service()
register_pages(
    HostContract(_Transport()),  # type: ignore[arg-type]
    principal=Principal("owner", "pairing-test"),
    prefix="/pairing-gated",
    session_id="pairing-session",
    web_auth=WebAuth(token=TOKEN),
    pairing=PAIRING,
)
register_pages(
    HostContract(_Transport()),  # type: ignore[arg-type]
    principal=Principal("owner", "pairing-off"),
    prefix="/pairing-off",
    session_id="pairing-off-session",
    web_auth=WebAuth(token=TOKEN),
)
register_pages(
    HostContract(_Transport()),  # type: ignore[arg-type]
    principal=Principal("owner", "pairing-open"),
    prefix="/pairing-open",
    session_id="pairing-open-session",
    pairing=_make_service(),
)


@ui.page("/pairing-probe")
def _probe_page() -> None:
    ui.label("pairing-probe")


@pytest.fixture
async def pairing_gui() -> AsyncIterator[tuple[User, httpx.AsyncClient]]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client), client


def _all_text(user: User) -> str:
    parts: list[str] = []
    for query in (ui.label, ui.button, ui.html, ui.code):
        try:
            elements = list(user.find(query).elements)
        except AssertionError:
            continue
        for element in elements:
            for attr in ("text", "content"):
                value = getattr(element, attr, None)
                if isinstance(value, str):
                    parts.append(value)
            props = getattr(element, "_props", {})
            if isinstance(props, dict) and isinstance(props.get("text"), str):
                parts.append(props["text"])
    return "\n".join(parts)


def _owner_client() -> httpx.AsyncClient:
    value = WebAuth(token=TOKEN).cookie_value()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Cookie": f"{WEB_COOKIE_NAME}={value}"},
    )


async def test_landing_renders_instead_of_bare_401(pairing_gui: Any) -> None:
    user, client = pairing_gui
    await user.open("/pairing-gated")
    content = _all_text(user)
    assert "pair-request" in content
    assert "Sign in with token" in content
    response = await client.get("/pairing-off")
    assert response.status_code == 401


async def test_token_exchange_redirects_with_pairing_enabled(
    pairing_gui: Any,
) -> None:
    _user, client = pairing_gui
    response = await client.get(f"/pairing-gated?token={TOKEN}", follow_redirects=False)
    assert response.status_code == 303
    assert WEB_COOKIE_NAME in response.cookies


async def test_full_pairing_flow_and_spoofed_ip_ignored(pairing_gui: Any) -> None:
    _user, applicant = pairing_gui
    ticket_response = await applicant.post(
        "/pairing-gated/pairing/request",
        json={},
        headers={"x-forwarded-for": "198.51.100.42", "x-real-ip": "198.51.100.42"},
    )
    assert ticket_response.status_code == 200
    ticket = ticket_response.json()
    assert ticket["sourceIp"] == "127.0.0.1"
    assert len(ticket["code"]) == 8

    async with _owner_client() as owner:
        listing = await owner.get("/pairing-gated/pairing/requests")
        assert listing.status_code == 200
        rows = listing.json()["requests"]
        assert any(
            row["code"] == group_code(ticket["code"]) and row["sourceIp"] == "127.0.0.1"
            for row in rows
        )
        decided = await owner.post(
            "/pairing-gated/pairing/decide",
            json={"code": ticket["code"], "approve": True},
        )
        assert decided.json() == {"result": "approved"}

    status = await applicant.post(
        "/pairing-gated/pairing/status",
        json={"id": ticket["id"], "secret": ticket["secret"]},
    )
    assert status.json() == {"state": "approved"}
    assert WEB_COOKIE_NAME in status.cookies

    shell = await applicant.get("/pairing-gated")
    assert shell.status_code == 200

    devices = await applicant.get("/pairing-gated/pairing/devices")
    assert devices.status_code == 200
    [device] = devices.json()["devices"]
    assert device["sourceIp"] == "127.0.0.1"

    async with _owner_client() as owner:
        revoked = await owner.post(
            "/pairing-gated/pairing/revoke", json={"id": device["id"]}
        )
        assert revoked.status_code == 204
    assert (await applicant.get("/pairing-gated/pairing/requests")).status_code == 401


async def test_deny_and_cancel_flows(pairing_gui: Any) -> None:
    _user, applicant = pairing_gui
    ticket = (await applicant.post("/pairing-gated/pairing/request", json={})).json()
    async with _owner_client() as owner:
        denied = await owner.post(
            "/pairing-gated/pairing/decide",
            json={"code": ticket["code"], "approve": False},
        )
        assert denied.json() == {"result": "denied"}
        unknown = await owner.post(
            "/pairing-gated/pairing/decide",
            json={"code": "ZZZZZZZZ", "approve": True},
        )
        assert unknown.status_code == 404
    status = await applicant.post(
        "/pairing-gated/pairing/status",
        json={"id": ticket["id"], "secret": ticket["secret"]},
    )
    assert status.json() == {"state": "denied"}
    assert WEB_COOKIE_NAME not in status.cookies

    second = (await applicant.post("/pairing-gated/pairing/request", json={})).json()
    wrong = await applicant.post(
        "/pairing-gated/pairing/cancel",
        json={"id": second["id"], "secret": "wrong"},
    )
    assert wrong.status_code == 404
    cancelled = await applicant.post(
        "/pairing-gated/pairing/cancel",
        json={"id": second["id"], "secret": second["secret"]},
    )
    assert cancelled.status_code == 204


async def test_status_tolerates_malformed_payloads(pairing_gui: Any) -> None:
    _user, client = pairing_gui
    malformed = await client.post("/pairing-gated/pairing/status", content=b"not-json")
    assert malformed.json() == {"state": "unknown"}
    non_dict = await client.post("/pairing-gated/pairing/status", json=[1, 2])
    assert non_dict.json() == {"state": "unknown"}


async def test_owner_endpoints_open_without_web_auth(pairing_gui: Any) -> None:
    _user, client = pairing_gui
    response = await client.get("/pairing-open/pairing/requests")
    assert response.status_code == 200
    assert response.json() == {"requests": []}


async def test_owner_endpoints_require_auth(pairing_gui: Any) -> None:
    _user, client = pairing_gui
    assert (await client.get("/pairing-gated/pairing/requests")).status_code == 401
    assert (
        await client.post(
            "/pairing-gated/pairing/decide", json={"code": "AAAAAAAA", "approve": True}
        )
    ).status_code == 401
    assert (await client.post("/pairing-gated/pairing/login-qr")).status_code == 401
    assert (await client.get("/pairing-gated/pairing/devices")).status_code == 401
    assert (
        await client.post("/pairing-gated/pairing/revoke", json={"id": "x"})
    ).status_code == 401


async def test_qr_invitation_is_one_time(pairing_gui: Any) -> None:
    _user, applicant = pairing_gui
    async with _owner_client() as owner:
        created = await owner.post("/pairing-gated/pairing/login-qr")
        assert created.status_code == 200
        assert "?login=qr#" in created.json()["url"]
        secret = created.json()["url"].split("#", 1)[1]
    exchanged = await applicant.post(
        "/pairing-gated/pairing/qr-exchange", json={"secret": secret}
    )
    assert exchanged.status_code == 204
    assert WEB_COOKIE_NAME in exchanged.cookies
    reused = await applicant.post(
        "/pairing-gated/pairing/qr-exchange", json={"secret": secret}
    )
    assert reused.status_code == 410


def test_public_source_refused_at_endpoints() -> None:
    with TestClient(app, client=("8.8.8.8", 50000)) as public:
        assert public.post("/pairing-gated/pairing/request", json={}).status_code == 403
        assert (
            public.post(
                "/pairing-gated/pairing/qr-exchange", json={"secret": "x"}
            ).status_code
            == 403
        )


def test_source_ip_helper_without_client() -> None:
    assert _request_source_ip(SimpleNamespace(client=None)) == ""  # type: ignore[arg-type]
    fake = SimpleNamespace(client=SimpleNamespace(host="10.0.0.3"))
    assert _request_source_ip(fake) == "10.0.0.3"  # type: ignore[arg-type]


class _FakeRequest:
    def __init__(self, payload: Any, *, raises: bool = False) -> None:
        self._payload = payload
        self._raises = raises

    async def json(self) -> Any:
        if self._raises:
            raise ValueError("bad json")
        return self._payload


async def test_json_payload_helper_variants() -> None:
    assert await _json_payload(_FakeRequest({"a": 1})) == {"a": 1}  # type: ignore[arg-type]
    assert await _json_payload(_FakeRequest([1, 2])) == {}  # type: ignore[arg-type]
    assert await _json_payload(_FakeRequest(None, raises=True)) == {}  # type: ignore[arg-type]


def test_qr_png_renders() -> None:
    uri = _qr_png_data_uri("http://127.0.0.1/?login=qr#secret")
    assert uri.startswith("data:image/png;base64,")


async def test_landing_token_button_branches(pairing_gui: Any) -> None:
    user, _client = pairing_gui
    await user.open("/pairing-gated")
    user.find("Sign in with token").click()
    inputs = list(user.find(ui.input).elements)
    assert inputs
    inputs[0].set_value("wrong-token")
    user.find("Sign in with token").click()
    await user.open("/pairing-gated")
    assert "pair-request" in _all_text(user)


async def test_owner_view_approve_and_stale_click(pairing_gui: Any) -> None:
    user, _client = pairing_gui
    await user.open("/pairing-probe")
    ticket = PAIRING.request_pairing("10.9.9.1")
    with user:
        render_remote_connection_view(
            ui.column(), PAIRING, access_url="http://test/pairing-gated"
        )
    assert group_code(ticket.code) in _all_text(user)
    user.find("Approve").click()
    assert PAIRING.poll(ticket.ticket_id, ticket.secret).state == "approved"

    stale = PAIRING.request_pairing("10.9.9.2")
    with user:
        render_remote_connection_view(
            ui.column(), PAIRING, access_url="http://test/pairing-gated"
        )
    PAIRING.decide(stale.code, False)
    user.find("Approve").click()  # stale row: decide returns None, no crash
    assert "No pending pairing requests." in _all_text(user)


async def test_owner_view_qr_generate_and_used_notice(pairing_gui: Any) -> None:
    user, _client = pairing_gui
    await user.open("/pairing-probe")
    with user:
        render_remote_connection_view(
            ui.column(), PAIRING, access_url="http://test/pairing-gated"
        )
    user.find("Generate QR").click()
    assert "?login=qr#" in _all_text(user)
    user.find("Cancel invitation").click()
    assert "?login=qr#" not in _all_text(user)
    secret = PAIRING.create_invitation()
    assert PAIRING.exchange_invitation(secret, "10.9.9.3") is not None
    with user:
        render_remote_connection_view(
            ui.column(), PAIRING, access_url="http://test/pairing-gated"
        )
    assert "already used" in _all_text(user)


async def test_owner_view_without_pairing_service(pairing_gui: Any) -> None:
    user, _client = pairing_gui
    await user.open("/pairing-probe")
    with user:
        render_remote_connection_view(ui.column(), None, access_url="")
    assert "not available" in _all_text(user)


async def test_owner_view_revoke_and_stale_revoke(pairing_gui: Any) -> None:
    user, _client = pairing_gui
    await user.open("/pairing-probe")
    fresh = _make_service()
    ticket = fresh.request_pairing("10.9.9.4")
    fresh.decide(ticket.code, True)
    cookie = fresh.poll(ticket.ticket_id, ticket.secret).cookie_value
    assert cookie is not None and fresh.is_device_cookie(cookie)
    with user:
        render_remote_connection_view(
            ui.column(), fresh, access_url="http://test/pairing-gated"
        )
    user.find("Revoke").click()
    assert not fresh.is_device_cookie(cookie)

    second = fresh.request_pairing("10.9.9.6")
    fresh.decide(second.code, True)
    cookie_two = fresh.poll(second.ticket_id, second.secret).cookie_value
    assert cookie_two is not None
    with user:
        render_remote_connection_view(
            ui.column(), fresh, access_url="http://test/pairing-gated"
        )
    [device] = fresh.devices()
    fresh.revoke(device.device_id)
    user.find("Revoke").click()  # stale row: revoke returns False, no crash
    assert not fresh.is_device_cookie(cookie_two)
    assert "No paired devices yet." in _all_text(user)


async def test_owner_view_empty_state(pairing_gui: Any) -> None:
    user, _client = pairing_gui
    await user.open("/pairing-probe")
    with user:
        render_remote_connection_view(
            ui.column(), _make_service(), access_url="http://test/pairing-gated"
        )
    content = _all_text(user)
    assert "No paired devices yet." in content
    assert "No pending pairing requests." in content


async def test_settings_remote_connection_section(pairing_gui: Any) -> None:
    user, _client = pairing_gui
    await user.open("/pairing-probe")
    ticket = PAIRING.request_pairing("10.9.9.5")
    with user:
        controller = ShellController(
            HostContract(_Transport()),  # type: ignore[arg-type]
            Principal("owner", "pairing-nav"),
            session_id="pairing-nav-session",
            projector=EventProjector(),
            pairing=PAIRING,
            access_url="http://test/pairing-gated",
        )
        # Placement parity: the console lives in Settings (dsh), not the
        # sidebar More menu.
        assert "remote-connection" not in [
            plugin.id for plugin in controller.app.ui_plugins.navigation()
        ]
        modal = controller.open_settings()
        modal.set_section("remote-connection")
    content = _all_text(user)
    assert "Remote connection" in content
    assert group_code(ticket.code) in content


async def test_landing_renderer_direct(pairing_gui: Any) -> None:
    user, _client = pairing_gui
    await user.open("/pairing-probe")
    with user:
        render_pairing_landing("/pairing-gated")
    assert "pair-request" in _all_text(user)
