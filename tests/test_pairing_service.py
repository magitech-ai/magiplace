"""PairingService probes: D-048 security behaviors as executable fixtures."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from magiplace.auth import SECRET_RE, WebAuth
from magiplace.pairing import (
    PairingRefused,
    PairingService,
    group_code,
    is_mesh_address,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def service(clock: FakeClock) -> PairingService:
    web_auth = WebAuth(token="owner-token")
    return PairingService(
        issue_cookie=web_auth.cookie_value_for, ttl_seconds=60.0, clock=clock
    )


@pytest.mark.parametrize(
    "candidate",
    [
        "127.0.0.1",
        "127.5.0.9",
        "10.1.2.3",
        "172.16.0.1",
        "172.31.255.255",
        "192.168.1.5",
        "169.254.1.1",
        "100.64.0.1",
        "100.127.255.254",
        "::1",
        "fe80::1",
        "fd00::1",
        "fd12:3456::1",
    ],
)
def test_mesh_addresses_allowed(candidate: str) -> None:
    assert is_mesh_address(candidate)


@pytest.mark.parametrize(
    "candidate",
    [
        "8.8.8.8",
        "1.1.1.1",
        "172.32.0.1",
        "100.128.0.1",
        "198.51.100.42",
        "203.0.113.9",
        "2001:db8::1",
        "2606:4700:4700::1111",
        "not-an-ip",
        "",
        "999.1.1.1",
    ],
)
def test_non_mesh_addresses_refused(candidate: str) -> None:
    assert not is_mesh_address(candidate)


def test_request_rejects_public_source(service: PairingService) -> None:
    with pytest.raises(PairingRefused):
        service.request_pairing("8.8.8.8")


def test_request_ticket_shape_and_pending_view(service: PairingService) -> None:
    ticket = service.request_pairing("192.168.1.20")
    assert len(ticket.code) == 8
    assert SECRET_RE.fullmatch(ticket.secret)
    assert ticket.source_ip == "192.168.1.20"
    assert ticket.expires_in_seconds == 60
    pending = service.pending()
    assert pending == [
        type(pending[0])(
            code=group_code(ticket.code),
            source_ip="192.168.1.20",
            expires_in_seconds=60,
        )
    ]
    assert " " in pending[0].code


def test_replacement_never_inherits_approval(service: PairingService) -> None:
    first = service.request_pairing("10.0.0.5")
    other = service.request_pairing("10.0.0.6")
    second = service.request_pairing("10.0.0.5")
    codes = [view.code for view in service.pending()]
    assert group_code(first.code) not in codes
    assert group_code(second.code) in codes
    assert group_code(other.code) in codes
    assert service.decide(first.code, True) is None
    assert service.poll(first.ticket_id, first.secret).state == "unknown"


def test_approve_mints_single_use_device_cookie(service: PairingService) -> None:
    ticket = service.request_pairing("100.64.1.2")
    assert service.poll(ticket.ticket_id, ticket.secret).state == "waiting"
    assert service.decide(group_code(ticket.code).lower(), True) == "approved"
    result = service.poll(ticket.ticket_id, ticket.secret)
    assert result.state == "approved"
    assert result.cookie_value is not None
    assert len(result.cookie_value) == 64
    assert service.is_device_cookie(result.cookie_value)
    assert service.poll(ticket.ticket_id, ticket.secret).state == "unknown"
    devices = service.devices()
    assert len(devices) == 1
    assert devices[0].source_ip == "100.64.1.2"
    assert devices[0].created_at == 1000.0


def test_deny_is_terminal_and_pollable(service: PairingService) -> None:
    ticket = service.request_pairing("10.0.0.9")
    assert service.decide(ticket.code, False) == "denied"
    result = service.poll(ticket.ticket_id, ticket.secret)
    assert result.state == "denied"
    assert result.cookie_value is None
    assert service.pending() == []
    assert service.decide(ticket.code, True) is None


def test_expired_ticket_polls_expired_and_leaves_pending(
    service: PairingService, clock: FakeClock
) -> None:
    ticket = service.request_pairing("10.0.0.11")
    clock.advance(61.0)
    assert service.poll(ticket.ticket_id, ticket.secret).state == "expired"
    assert service.pending() == []
    assert service.decide(ticket.code, True) is None


def test_poll_unknown_id_and_wrong_secret(service: PairingService) -> None:
    ticket = service.request_pairing("10.0.0.12")
    assert service.poll("no-such-id", ticket.secret).state == "unknown"
    assert service.poll(ticket.ticket_id, "wrong-secret").state == "unknown"


def test_cancel_withdraws_request(service: PairingService) -> None:
    ticket = service.request_pairing("10.0.0.13")
    assert not service.cancel(ticket.ticket_id, "wrong-secret")
    assert len(service.pending()) == 1
    assert not service.cancel("no-such-id", ticket.secret)
    assert service.cancel(ticket.ticket_id, ticket.secret)
    assert service.pending() == []
    assert service.poll(ticket.ticket_id, ticket.secret).state == "unknown"


def test_decide_unknown_code(service: PairingService) -> None:
    assert service.decide("ZZZZZZZZ", True) is None


def test_revoke_device(service: PairingService) -> None:
    first = service.request_pairing("10.0.0.21")
    second = service.request_pairing("10.0.0.22")
    service.decide(first.code, True)
    service.decide(second.code, True)
    cookie_one = service.poll(first.ticket_id, first.secret).cookie_value
    cookie_two = service.poll(second.ticket_id, second.secret).cookie_value
    assert cookie_one is not None and cookie_two is not None
    [device_one, _device_two] = service.devices()
    assert service.revoke(device_one.device_id)
    assert not service.is_device_cookie(cookie_one)
    assert service.is_device_cookie(cookie_two)
    assert not service.revoke(device_one.device_id)
    assert not service.revoke("deadbeefdead")


def test_is_device_cookie_rejects_garbage(service: PairingService) -> None:
    assert not service.is_device_cookie(None)
    assert not service.is_device_cookie("short")
    assert not service.is_device_cookie("0" * 64)


def test_invitation_exchange_is_one_time(service: PairingService) -> None:
    assert service.exchange_invitation("anything", "10.0.0.30") is None
    assert not service.invitation_used()
    secret = service.create_invitation()
    assert service.exchange_invitation("wrong-secret", "10.0.0.30") is None
    cookie = service.exchange_invitation(secret, "10.0.0.30")
    assert cookie is not None
    assert service.is_device_cookie(cookie)
    assert service.invitation_used()
    assert service.exchange_invitation(secret, "10.0.0.30") is None


def test_invitation_regenerate_and_clear(service: PairingService) -> None:
    first = service.create_invitation()
    second = service.create_invitation()
    assert service.exchange_invitation(first, "10.0.0.31") is None
    service.clear_invitation()
    assert service.exchange_invitation(second, "10.0.0.31") is None
    assert not service.invitation_used()


def test_invitation_expiry_and_mesh_gate(
    service: PairingService, clock: FakeClock
) -> None:
    secret = service.create_invitation()
    assert service.exchange_invitation(secret, "8.8.8.8") is None
    assert not service.invitation_used()
    clock.advance(61.0)
    assert service.exchange_invitation(secret, "10.0.0.32") is None


def _persistent_service(path: Path, clock: FakeClock) -> PairingService:
    web_auth = WebAuth(token="owner-token")
    return PairingService(
        issue_cookie=web_auth.cookie_value_for,
        ttl_seconds=60.0,
        clock=clock,
        state_path=path,
    )


def test_devices_persist_across_restart(tmp_path: Path, clock: FakeClock) -> None:
    state = tmp_path / "pairing-devices.json"
    service = _persistent_service(state, clock)
    ticket = service.request_pairing("10.0.0.50")
    service.decide(ticket.code, True)
    cookie = service.poll(ticket.ticket_id, ticket.secret).cookie_value
    assert cookie is not None
    reloaded = _persistent_service(state, clock)
    assert reloaded.is_device_cookie(cookie)
    assert [d.source_ip for d in reloaded.devices()] == ["10.0.0.50"]
    [device] = reloaded.devices()
    assert reloaded.revoke(device.device_id)
    third = _persistent_service(state, clock)
    assert not third.is_device_cookie(cookie)
    assert third.devices() == []


def test_corrupt_state_file_starts_empty(tmp_path: Path, clock: FakeClock) -> None:
    state = tmp_path / "pairing-devices.json"
    state.write_text("{not json", encoding="utf-8")
    service = _persistent_service(state, clock)
    assert service.devices() == []


def test_wrong_shape_state_file_starts_empty(tmp_path: Path, clock: FakeClock) -> None:
    state = tmp_path / "pairing-devices.json"
    state.write_text('{"devices": [1, 2]}', encoding="utf-8")
    service = _persistent_service(state, clock)
    assert service.devices() == []


def test_malformed_device_rows_are_skipped(tmp_path: Path, clock: FakeClock) -> None:
    state = tmp_path / "pairing-devices.json"
    state.write_text(
        '{"devices": {"abc": "not-a-dict", "def": {"sourceIp": 1, "createdAt": "x"}}}',
        encoding="utf-8",
    )
    service = _persistent_service(state, clock)
    assert service.devices() == []


def test_save_failure_keeps_in_memory_device(
    tmp_path: Path, clock: FakeClock, monkeypatch: Any
) -> None:
    import magiplace.pairing as pairing_module

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(pairing_module.os, "replace", _boom)
    service = _persistent_service(tmp_path / "pairing-devices.json", clock)
    ticket = service.request_pairing("10.0.0.51")
    service.decide(ticket.code, True)
    cookie = service.poll(ticket.ticket_id, ticket.secret).cookie_value
    assert cookie is not None
    assert service.is_device_cookie(cookie)


def test_code_collision_retries(
    service: PairingService, monkeypatch: pytest.MonkeyPatch
) -> None:
    import magiplace.pairing as pairing_module

    picks = iter(["A"] * 8 + ["A"] * 8 + ["B"] * 8)
    monkeypatch.setattr(pairing_module.secrets, "choice", lambda alphabet: next(picks))
    first = service.request_pairing("10.0.0.40")
    second = service.request_pairing("10.0.0.41")
    assert first.code == "A" * 8
    assert second.code == "B" * 8
