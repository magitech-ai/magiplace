"""Viewer page model: read one shared session through the relay and render it.

A viewer reaches a share through the relay, not the owner's host contract: the
relay authenticates the viewer, admits them to the share, and serves the share
facts and the context answer. This module owns that read and projects it, via
``read_viewer_state``, into the state the ``/share/{id}`` page renders. The HTTP
transport is injectable so the page is probeable without a live relay.
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx
from mth_components.liveshare import read_viewer_state


class ViewerRelayError(Exception):
    """The relay refused or could not serve one viewer read."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(f"viewer relay read failed ({code}, {status})")
        self.code = code
        self.status = status


class ViewerRelayClient(Protocol):
    """The relay reads a viewer page needs."""

    async def context(self, share_id: str) -> dict[str, Any]: ...  # pragma: no cover

    async def share(self, share_id: str) -> dict[str, Any]: ...  # pragma: no cover


def _payload(response: httpx.Response) -> dict[str, Any]:
    if not 200 <= response.status_code < 300:
        try:
            body = response.json()
        except ValueError:
            body = {}
        code = (
            body.get("error", "relay-error")
            if isinstance(body, dict)
            else "relay-error"
        )
        raise ViewerRelayError(str(code), response.status_code)
    try:
        data = response.json()
    except ValueError:
        raise ViewerRelayError("invalid-response", response.status_code) from None
    if not isinstance(data, dict):
        raise ViewerRelayError("invalid-response", response.status_code)
    return data


class HttpViewerRelayClient:
    """Viewer relay client over an injectable httpx client."""

    def __init__(
        self, relay: str, viewer_token: str, client: httpx.AsyncClient | None = None
    ) -> None:
        self.relay = relay.rstrip("/")
        self.viewer_token = viewer_token
        self._client = client
        self._owns_client = client is None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(follow_redirects=False)
        return self._client

    async def close(self) -> None:
        """Close a client this instance owns."""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def context(self, share_id: str) -> dict[str, Any]:
        response = await self.client.get(
            f"{self.relay}/__liveshare/shares/{share_id}/context",
            headers={"authorization": f"Bearer {self.viewer_token}"},
        )
        result: dict[str, Any] = _payload(response)
        return result

    async def share(self, share_id: str) -> dict[str, Any]:
        response = await self.client.get(
            f"{self.relay}/__liveshare/shares/{share_id}",
            headers={"authorization": f"Bearer {self.viewer_token}"},
        )
        result: dict[str, Any] = _payload(response)
        return result


class ViewerPageModel:
    """Read one share through the relay and project it for the viewer page."""

    def __init__(self, client: ViewerRelayClient) -> None:
        self.client = client
        self.notices: list[str] = []

    async def read(self, share_id: str) -> dict[str, Any]:
        """Read the share and its context, projected into render-ready state."""
        share = await self.client.share(share_id)
        context = await self.client.context(share_id)
        state = read_viewer_state(context, share)
        self.notices.append(f"read {share_id}")
        return state


__all__ = [
    "HttpViewerRelayClient",
    "ViewerPageModel",
    "ViewerRelayClient",
    "ViewerRelayError",
]
