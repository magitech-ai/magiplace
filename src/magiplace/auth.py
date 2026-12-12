"""Desktop and Web credential verification helpers for magiplace."""

from __future__ import annotations

import hmac
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from hashlib import sha256

COOKIE_NAME = "magi-desktop-session"
WEB_COOKIE_NAME = "magi-web-session"
SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")


def make_secret() -> str:
    """Create one 43-character urlsafe startup credential."""
    return secrets.token_urlsafe(32)


class DesktopAuth:
    """Verify the owner credential supplied on a host request."""

    def __init__(self, read_secret: Callable[[], str]) -> None:
        self.read_secret = read_secret

    def authenticate(self, cookie_header: str | None) -> bool:
        """Return True only for one well-formed, matching owner cookie."""
        if not isinstance(cookie_header, str):
            return False
        value: str | None = None
        for part in cookie_header.split(";"):
            key, separator, raw = part.partition("=")
            if not separator or key.strip() != COOKIE_NAME:
                continue
            if value is not None:
                return False
            value = raw.strip()
        if value is None or not SECRET_RE.fullmatch(value):
            return False
        return hmac.compare_digest(value, self.read_secret())

    def public_view(self) -> dict[str, str]:
        """Renderer-safe descriptor that never carries the credential."""
        return {
            "kind": "desktop-owner",
            "cookie": COOKIE_NAME,
            "credential": "<redacted>",
        }


@dataclass(frozen=True)
class WebAuth:
    """Tokenized startup authentication gate matching `dsh web` security model."""

    token: str = field(default_factory=make_secret)

    def is_valid_token(self, candidate: str | None) -> bool:
        """Verify an incoming query or form startup token."""
        if not candidate:
            return False
        return hmac.compare_digest(candidate, self.token)

    def cookie_value(self) -> str:
        """Return the HttpOnly cookie digest exchanged for a valid token."""
        return self.cookie_value_for(self.token)

    def cookie_value_for(self, token: str) -> str:
        """Derive the HttpOnly cookie digest for any issued credential.

        Pairing mints per-device tokens through the same derivation, so the
        owner cookie and paired-device cookies share one wire shape while
        staying independently revocable.
        """
        return sha256(f"web-cookie:{token}".encode()).hexdigest()

    def is_authorized(self, cookies: Mapping[str, str]) -> bool:
        """Validate the active browser session cookie."""
        presented = cookies.get(WEB_COOKIE_NAME)
        if not presented:
            return False
        return hmac.compare_digest(presented, self.cookie_value())

    def entry_url(self, base_url: str) -> str:
        """Attach the startup `?token=...` query parameter to a root URL."""
        sep = "&" if "?" in base_url else "?"
        return f"{base_url}{sep}token={self.token}"
