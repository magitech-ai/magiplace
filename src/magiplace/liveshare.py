"""Liveshare viewer page model and owner share management.

ADR 0025: Liveshare is the only experimental bundle promoted to the product surface.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class LiveshareError(Exception):
    """Liveshare operation failed with a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class HostTransport(Protocol):
    """Transport boundary for the contract."""

    async def call(
        self, method: str, params: Mapping[str, Any]
    ) -> Any: ...  # pragma: no cover


@dataclass(frozen=True)
class ShareRecord:
    """One share as the UI renders it."""

    share_id: str
    session_ids: tuple[str, ...]
    session_title: str
    access_mode: str
    session_mode: str
    allows_fork: bool
    expires_at: str | None
    revision: int
    online: bool


class OwnerSharesTransport:
    """Transport for owner share management calls."""

    def __init__(self, transport: HostTransport) -> None:
        self._transport = transport

    async def list(self, principal: dict[str, str]) -> tuple[ShareRecord, ...]:
        result = await self._transport.call(
            "liveshare/shares/list", {"principal": principal}
        )
        return tuple(
            ShareRecord(
                share_id=item["shareId"],
                session_ids=tuple(item["sessionIds"]),
                session_title=item["sessionTitle"],
                access_mode=item["accessMode"],
                session_mode=item["sessionMode"],
                allows_fork=item["allowsFork"],
                expires_at=item["expiresAt"],
                revision=item["revision"],
                online=item["online"],
            )
            for item in result.get("shares", [])
        )

    async def create(
        self, principal: dict[str, str], body: Mapping[str, Any]
    ) -> dict[str, Any]:
        result: Any = await self._transport.call(
            "liveshare/shares/create", {**body, "principal": principal}
        )
        return dict(result)

    async def update(
        self, principal: dict[str, str], share_id: str, body: Mapping[str, Any]
    ) -> dict[str, Any]:
        result: Any = await self._transport.call(
            "liveshare/shares/update",
            {**body, "shareId": share_id, "principal": principal},
        )
        return dict(result)

    async def remove(self, principal: dict[str, str], share_id: str) -> dict[str, Any]:
        result: Any = await self._transport.call(
            "liveshare/shares/remove", {"principal": principal, "shareId": share_id}
        )
        return dict(result)

    async def access(self, principal: dict[str, str], share_id: str) -> dict[str, Any]:
        result: Any = await self._transport.call(
            "liveshare/shares/access", {"principal": principal, "shareId": share_id}
        )
        return dict(result)


class OwnerSharesModel:
    """Owner share management for the Liveshare page."""

    def __init__(self, transport: HostTransport) -> None:
        self._transport = OwnerSharesTransport(transport)
        self.notices: list[str] = []

    async def list(self, principal: dict[str, str]) -> tuple[ShareRecord, ...]:
        return await self._transport.list(principal)

    async def create(
        self, principal: dict[str, str], body: Mapping[str, Any]
    ) -> dict[str, Any]:
        result = await self._transport.create(principal, body)
        self.notices.append(f"created share {result.get('shareId', '?')}")
        return result

    async def update(
        self, principal: dict[str, str], share_id: str, body: Mapping[str, Any]
    ) -> dict[str, Any]:
        result = await self._transport.update(principal, share_id, body)
        self.notices.append(f"updated share {share_id}")
        return result

    async def remove(self, principal: dict[str, str], share_id: str) -> dict[str, Any]:
        result = await self._transport.remove(principal, share_id)
        self.notices.append(f"removed share {share_id}")
        return result

    async def access(self, principal: dict[str, str], share_id: str) -> dict[str, Any]:
        return await self._transport.access(principal, share_id)


__all__ = [
    "HostTransport",
    "LiveshareError",
    "OwnerSharesModel",
    "OwnerSharesTransport",
    "ShareRecord",
]
