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
from magirunes.experimental.liveshare import read_viewer_state
from magirunes.experimental.liveshare_protocol import (
    ViewerStreamValue,
    normalize_stream_value,
)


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

    async def rpc(  # pragma: no cover
        self, share_id: str, body: dict[str, Any]
    ) -> dict[str, Any]: ...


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

    async def rpc(self, share_id: str, body: dict[str, Any]) -> dict[str, Any]:
        response = await self.client.post(
            f"{self.relay}/__liveshare/shares/{share_id}/rpc",
            json=body,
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

    async def open_stream(
        self, share_id: str, endpoint: str, payload: Any
    ) -> dict[str, Any]:
        """Open one viewer stream and return the owner's first answer."""
        answer = await self.client.rpc(
            share_id,
            {"op": "stream-open", "id": 1, "endpoint": endpoint, "payload": payload},
        )
        self.notices.append(f"stream-open {share_id}")
        return answer

    async def poll_stream(self, share_id: str, stream_id: int = 1) -> ViewerStreamValue:
        """Poll one open stream and project the answer for the page."""
        answer = await self.client.rpc(share_id, {"op": "stream-next", "id": stream_id})
        self.notices.append(f"stream-next {share_id}")
        return normalize_stream_value(answer.get("body"))


__all__ = [
    "HttpViewerRelayClient",
    "ViewerPageModel",
    "ViewerRelayClient",
    "ViewerRelayError",
]
