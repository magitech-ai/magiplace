"""Regression tests for magiplace stack audit cleanup items."""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import pytest
from animas import Context

from magiplace import __version__
from magiplace.boot import BootPage
from magiplace.cli import serve_web
from magiplace.inline_views import EXPERIMENTAL_TOGGLES
from magiplace.pages import _check_web_auth
from magiplace.providers import CONDUIT_PROVIDERS, mount_configured_providers


def test_trusted_hosts_enforced_by_check_web_auth() -> None:
    """_check_web_auth rejects untrusted Host headers with 400 and allows trusted hosts."""
    bad_req = SimpleNamespace(
        headers={"host": "evil.example:8080"}, query_params={}, cookies={}
    )
    resp = _check_web_auth(
        bad_req,  # type: ignore[arg-type]
        None,
        "/",
        trusted_hosts=("localhost", "127.0.0.1"),
    )
    assert resp is not None
    assert resp.status_code == 400

    good_req = SimpleNamespace(
        headers={"host": "localhost:8080"}, query_params={}, cookies={}
    )
    assert (
        _check_web_auth(
            good_req,  # type: ignore[arg-type]
            None,
            "/",
            trusted_hosts=("localhost", "127.0.0.1"),
        )
        is None
    )


def test_conduit_providers_includes_opencode_and_liveshare_owner_mounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CONDUIT_PROVIDERS includes opencode; MAGI_LIVESHARE_RELAY_URL mounts liveshare-owner."""
    assert CONDUIT_PROVIDERS["opencode"] == "OPENCODE_API_KEY"
    monkeypatch.setenv("OPENCODE_API_KEY", "test-key")
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_URL", "https://relay.magitech.test")

    ctx = Context()
    mounted = mount_configured_providers(ctx)
    assert "opencode" in mounted
    assert "liveshare-owner" in mounted


def test_experimental_toggles_only_include_persisted_knobs() -> None:
    """No closure-local no-op toggles remain in EXPERIMENTAL_TOGGLES."""
    keys = [key for key, _title, _desc in EXPERIMENTAL_TOGGLES]
    assert keys == ["coding_tools"]
    assert isinstance(__version__, str) and bool(__version__)
    page = BootPage()
    page.set_total(2)
    page.set_state("a", "active")
    page.fail("boom")
    assert page.total == 2 and page.failure == "boom"
    page.dispose()
    assert page.states == {}


def test_serve_web_injects_magi_web_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """serve_web exports WebApp.shell_variables() into os.environ['MAGI_WEB_URL']."""
    monkeypatch.delenv("MAGI_WEB_URL", raising=False)
    captured: list[dict[str, Any]] = []

    def _fake_run(**kwargs: Any) -> None:
        captured.append(kwargs)

    fake_contract = SimpleNamespace(
        transport=SimpleNamespace(controllers=None),
        invoke=lambda *_a, **_k: None,
    )
    serve_web(
        ["--port", "8791", "--no-auth", "--no-open", "--trusted-host", "127.0.0.1"],
        contract=fake_contract,  # type: ignore[arg-type]
        run=_fake_run,
    )
    assert ":8791" in os.environ.get("MAGI_WEB_URL", "")
    assert len(captured) == 1
