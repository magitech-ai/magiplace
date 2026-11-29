"""Desktop's private in-memory credential verifier.

The credential travels only between the Desktop entry point and its owned
host process; the renderer never receives it.
"""

from __future__ import annotations

import hmac
import re
import secrets
from collections.abc import Callable

COOKIE_NAME = "mth-desktop-session"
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
