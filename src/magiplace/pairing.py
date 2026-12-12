"""Remote device pairing service (PARITY row 171, D-051).

Credential issuance for second browsers on a private mesh: an
unauthenticated applicant requests a short pairing code, an authenticated
session approves or denies it, and approval mints a per-device HttpOnly
cookie. One-time QR login invitations coexist with pairing requests.
Paired-device credentials (key hashes only, never raw tokens) persist to
``state_path`` when configured so pairings survive restarts; pending
tickets and invitations stay in-memory (their TTLs are minutes).

Security invariants (D-048 behaviors, now required probes):

- Code replacement never inherits approval: re-requesting from a source
  address discards its waiting/denied records, and each ticket carries its
  own secret; a replaced ticket polls as unknown.
- Observed source IP is the socket address supplied by the caller;
  forwarded headers are never consulted anywhere in this module.
- Pairing is offered on private mesh only: requests and QR exchanges from
  non-mesh source addresses are refused outright.
- Approval is single-use: the first poll with the ticket secret mints the
  device credential and consumes the ticket.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from magiplace.auth import make_secret

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_LENGTH = 8
_MESH_V4 = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "127.0.0.0/8",
        "169.254.0.0/16",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
    )
)
_MESH_V6 = tuple(
    ipaddress.ip_network(cidr) for cidr in ("::1/128", "fe80::/10", "fd00::/8")
)


def is_mesh_address(candidate: str) -> bool:
    """True for loopback/link-local/RFC1918/CGNAT/ULA source addresses."""
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    networks = _MESH_V4 if address.version == 4 else _MESH_V6
    return any(address in network for network in networks)


def group_code(raw_code: str) -> str:
    """Display form of a pairing code: two groups of four (``ABCD EFGH``)."""
    return f"{raw_code[:4]} {raw_code[4:]}"


@dataclass(frozen=True)
class PairingTicket:
    """Applicant-facing record returned by :meth:`PairingService.request_pairing`."""

    ticket_id: str
    secret: str
    code: str
    source_ip: str
    expires_in_seconds: int


@dataclass(frozen=True)
class PollResult:
    """Outcome of polling a ticket: waiting/approved/denied/expired/unknown."""

    state: str
    cookie_value: str | None = None


@dataclass(frozen=True)
class PendingView:
    """Owner-facing summary of one waiting request (never carries secrets)."""

    code: str
    source_ip: str
    expires_in_seconds: int


@dataclass(frozen=True)
class DeviceView:
    """One paired device credential (id is a short hash prefix, not a secret)."""

    device_id: str
    source_ip: str
    created_at: float


class PairingRefused(ValueError):
    """Raised when a pairing request originates outside the private mesh."""


@dataclass
class _Record:
    secret: str
    code: str
    source_ip: str
    expires_at: float
    state: str = "waiting"  # waiting | approved | denied


@dataclass
class _Device:
    source_ip: str
    created_at: float


@dataclass
class _Invitation:
    secret_hash: str
    expires_at: float
    used: bool = False


@dataclass(eq=False)
class PairingService:
    """Pairing tickets and QR invitations in memory; devices optionally persisted."""

    issue_cookie: Callable[[str], str]
    ttl_seconds: float = 180.0
    clock: Callable[[], float] = time.time
    state_path: Path | None = None
    _pending: dict[str, _Record] = field(default_factory=dict)
    _by_code: dict[str, str] = field(default_factory=dict)
    _devices: dict[str, _Device] = field(default_factory=dict)
    _invitation: _Invitation | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        if self.state_path is not None:
            self._load_devices()

    # -- applicant side -----------------------------------------------------

    def request_pairing(self, source_ip: str) -> PairingTicket:
        """Create a ticket for ``source_ip``, replacing its prior requests."""
        if not is_mesh_address(source_ip):
            raise PairingRefused(f"source {source_ip!r} is outside the private mesh")
        with self._lock:
            self._sweep_locked()
            for ticket_id, record in list(self._pending.items()):
                if record.source_ip == source_ip:
                    self._drop_locked(ticket_id)
            code = self._fresh_code_locked()
            ticket_id = secrets.token_urlsafe(16)
            secret = make_secret()
            self._pending[ticket_id] = _Record(
                secret=secret,
                code=code,
                source_ip=source_ip,
                expires_at=self.clock() + self.ttl_seconds,
            )
            self._by_code[code] = ticket_id
            return PairingTicket(
                ticket_id=ticket_id,
                secret=secret,
                code=code,
                source_ip=source_ip,
                expires_in_seconds=int(self.ttl_seconds),
            )

    def poll(self, ticket_id: str, secret: str) -> PollResult:
        """Report a ticket's state; approval mints its device cookie once."""
        with self._lock:
            record = self._pending.get(ticket_id)
            if record is None or not hmac.compare_digest(secret, record.secret):
                return PollResult("unknown")
            if self.clock() >= record.expires_at:
                return PollResult("expired")
            if record.state == "denied":
                return PollResult("denied")
            if record.state == "waiting":
                return PollResult("waiting")
            cookie = self._mint_device_locked(record.source_ip)
            self._drop_locked(ticket_id)
            return PollResult("approved", cookie)

    def cancel(self, ticket_id: str, secret: str) -> bool:
        """Withdraw a ticket so it leaves the owner's pending list."""
        with self._lock:
            record = self._pending.get(ticket_id)
            if record is None or not hmac.compare_digest(secret, record.secret):
                return False
            self._drop_locked(ticket_id)
            return True

    # -- owner side ---------------------------------------------------------

    def pending(self) -> list[PendingView]:
        """Waiting requests with grouped codes and remaining lifetimes."""
        with self._lock:
            self._sweep_locked()
            now = self.clock()
            return [
                PendingView(
                    code=group_code(record.code),
                    source_ip=record.source_ip,
                    expires_in_seconds=max(0, int(record.expires_at - now)),
                )
                for record in self._pending.values()
                if record.state == "waiting"
            ]

    def decide(self, code: str, approve: bool) -> str | None:
        """Approve/deny the waiting request with ``code``; None when absent."""
        raw = code.replace(" ", "").upper()
        with self._lock:
            self._sweep_locked()
            ticket_id = self._by_code.get(raw)
            if ticket_id is None:
                return None
            record = self._pending[ticket_id]
            if record.state != "waiting":
                return None
            record.state = "approved" if approve else "denied"
            return record.state

    def devices(self) -> list[DeviceView]:
        """Paired device credentials, oldest first."""
        with self._lock:
            return [
                DeviceView(
                    device_id=key[:12],
                    source_ip=device.source_ip,
                    created_at=device.created_at,
                )
                for key, device in self._devices.items()
            ]

    def revoke(self, device_id: str) -> bool:
        """Drop one device credential by its short id (unique prefix ok)."""
        with self._lock:
            matches = [key for key in self._devices if key.startswith(device_id)]
            if len(matches) != 1:
                return False
            del self._devices[matches[0]]
            self._save_devices_locked()
            return True

    def is_device_cookie(self, presented: str | None) -> bool:
        """True when ``presented`` is a live paired-device cookie value."""
        if not presented or len(presented) != 64:
            return False
        key = hashlib.sha256(presented.encode()).hexdigest()
        with self._lock:
            return any(hmac.compare_digest(key, known) for known in self._devices)

    # -- one-time QR login invitations --------------------------------------

    def create_invitation(self) -> str:
        """Mint a one-time login secret, replacing any prior invitation."""
        secret = make_secret()
        with self._lock:
            self._invitation = _Invitation(
                secret_hash=hashlib.sha256(secret.encode()).hexdigest(),
                expires_at=self.clock() + self.ttl_seconds,
            )
        return secret

    def exchange_invitation(self, secret: str, source_ip: str) -> str | None:
        """Exchange a one-time invitation secret for a device cookie."""
        if not is_mesh_address(source_ip):
            return None
        with self._lock:
            invitation = self._invitation
            if (
                invitation is None
                or invitation.used
                or self.clock() >= invitation.expires_at
            ):
                return None
            presented = hashlib.sha256(secret.encode()).hexdigest()
            if not hmac.compare_digest(presented, invitation.secret_hash):
                return None
            invitation.used = True
            return self._mint_device_locked(source_ip)

    def invitation_used(self) -> bool:
        """True when the current invitation was already exchanged."""
        with self._lock:
            return self._invitation is not None and self._invitation.used

    def clear_invitation(self) -> None:
        """Cancel the current invitation (owner action)."""
        with self._lock:
            self._invitation = None

    # -- internals ----------------------------------------------------------

    def _mint_device_locked(self, source_ip: str) -> str:
        cookie = self.issue_cookie(make_secret())
        key = hashlib.sha256(cookie.encode()).hexdigest()
        self._devices[key] = _Device(source_ip=source_ip, created_at=self.clock())
        self._save_devices_locked()
        return cookie

    def _load_devices(self) -> None:
        """Load persisted device key hashes; any damage starts empty."""
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))  # type: ignore[union-attr]
        except (OSError, ValueError):
            return
        devices = data.get("devices") if isinstance(data, dict) else None
        if not isinstance(devices, dict):
            return
        for key, row in devices.items():
            if not isinstance(key, str) or not isinstance(row, dict):
                continue
            source_ip = row.get("sourceIp")
            created_at = row.get("createdAt")
            if not isinstance(source_ip, str) or not isinstance(
                created_at, (int, float)
            ):
                continue
            self._devices[key] = _Device(
                source_ip=source_ip, created_at=float(created_at)
            )

    def _save_devices_locked(self) -> None:
        """Persist device key hashes atomically; failures keep memory state."""
        if self.state_path is None:
            return
        payload = {
            "devices": {
                key: {"sourceIp": device.source_ip, "createdAt": device.created_at}
                for key, device in self._devices.items()
            }
        }
        tmp_path = self.state_path.with_suffix(".tmp")
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp_path, self.state_path)
        except OSError:
            return

    def _fresh_code_locked(self) -> str:
        while True:
            code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))
            if code not in self._by_code:
                return code

    def _drop_locked(self, ticket_id: str) -> None:
        record = self._pending.pop(ticket_id)
        self._by_code.pop(record.code, None)

    def _sweep_locked(self) -> None:
        now = self.clock()
        for ticket_id, record in list(self._pending.items()):
            if now >= record.expires_at:
                self._drop_locked(ticket_id)
