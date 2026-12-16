"""Contract, startup and Web runtime probes."""

from __future__ import annotations

import socket

import pytest

from magiplace.contract import (
    API_VERSION,
    HostContract,
    HostError,
    InProcessTransport,
    Principal,
)
from magiplace.startup import (
    StartupError,
    parse_desktop_args,
    parse_public_url,
    parse_web_args,
)
from magiplace.web_app import (
    WebApp,
    WebEntryUrl,
    _listener_accepts,
    bind_url_host,
    is_loopback_host,
    schedule_browser_open,
)


async def test_principal_and_contract() -> None:
    assert Principal("owner", "web").as_dict() == {"kind": "owner", "id": "web"}
    with pytest.raises(HostError, match="unknown principal kind"):
        Principal("anonymous")

    class _Transport:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, object]]] = []

        async def call(self, method: str, params: dict[str, object]) -> object:
            self.calls.append((method, params))
            return {"ok": True}

    transport = _Transport()
    contract = HostContract(transport)
    assert API_VERSION == "1.0"
    assert "session.prompt" in contract.methods
    with pytest.raises(HostError, match="VERSION_MISMATCH"):
        await HostContract(transport, version="0.9").invoke(
            Principal("owner"), "session.list"
        )
    with pytest.raises(HostError, match="MISSING_PRINCIPAL"):
        await contract.invoke("owner", "session.list")  # type: ignore[arg-type]
    with pytest.raises(HostError, match="UNKNOWN_METHOD"):
        await contract.invoke(Principal("owner"), "admin.wipe")

    class _Controllers:
        async def call(self, method: str, params: dict[str, object]) -> object:
            return (method, params)

    in_process = HostContract(InProcessTransport(_Controllers()))
    assert await in_process.invoke(Principal("guest", "g"), "job.list") == (
        "job/list",
        {"principal": {"kind": "guest", "id": "g"}},
    )
    assert await contract.invoke(
        Principal("service"), "settings.get", {"key": "theme"}
    ) == {"ok": True}
    assert transport.calls[-1] == (
        "settings/get",
        {"principal": {"kind": "service", "id": ""}, "key": "theme"},
    )


def test_startup_parsing() -> None:
    assert parse_public_url("https://app.example/ui") == "https://app.example/ui/"
    assert (
        parse_public_url("http://app.example/ui/?x=1") == "http://app.example/ui/?x=1"
    )
    with pytest.raises(StartupError, match="INVALID_PUBLIC_URL"):
        parse_public_url("ftp://app.example")
    with pytest.raises(StartupError, match="INVALID_PUBLIC_URL"):
        parse_public_url("https://app.example/ui#frag")

    for host in ("0.0.0.0", "::", "[::]", "*"):
        with pytest.raises(StartupError, match="WILDCARD_HOST"):
            parse_web_args(["--host", host])
    with pytest.raises(StartupError, match="INVALID_PORT"):
        parse_web_args(["--port", "abc"])
    with pytest.raises(StartupError, match="INVALID_PORT"):
        parse_web_args(["--port", "70000"])
    with pytest.raises(StartupError, match="TLS_PAIR_REQUIRED"):
        parse_web_args(["--tls-cert", "chain.pem"])
    with pytest.raises(StartupError, match="TLS_PAIR_REQUIRED"):
        parse_web_args(["--tls-key", "key.pem"])

    web = parse_web_args(
        [
            "--host",
            "10.0.0.7",
            "--port",
            "8081",
            "--no-open",
            "--public-url",
            "https://app.example/ui",
            "--trusted-host",
            "app.example",
            "--trusted-host",
            "backup.example:8443",
            "--tls-cert",
            "chain.pem",
            "--tls-key",
            "key.pem",
        ]
    )
    assert web.host == "10.0.0.7"
    assert web.port == 8081
    assert web.open_browser is False
    assert web.public_url == "https://app.example/ui/"
    assert web.protocol == "https:"
    assert web.trusted_hosts == ("app.example", "backup.example:8443")
    assert parse_web_args(["--profile", "web"]).profile == "web"
    assert parse_web_args([]).protocol == "http:"

    with pytest.raises(SystemExit):
        parse_web_args(["--help"])

    desktop = parse_desktop_args(
        [
            "--port",
            "9000",
            "--window-size",
            "1024X768",
            "--no-frameless",
            "--no-update-check",
        ]
    )
    assert desktop.port == 9000
    assert desktop.window_size == (1024, 768)
    assert desktop.frameless is False
    assert desktop.update_check is False
    with pytest.raises(StartupError, match="INVALID_WINDOW_SIZE"):
        parse_desktop_args(["--window-size", "wide"])
    with pytest.raises(StartupError, match="INVALID_WINDOW_SIZE"):
        parse_desktop_args(["--window-size", "0x800"])
    with pytest.raises(SystemExit):
        parse_desktop_args(["--help"])


def test_web_app_service() -> None:
    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("::1") is True
    assert is_loopback_host("localhost") is True
    assert is_loopback_host("10.0.0.7") is False
    assert bind_url_host("::1") == "[::1]"
    assert bind_url_host("127.0.0.1") == "127.0.0.1"
    with pytest.raises(StartupError, match="ZONE_ID_HOST"):
        bind_url_host("fe80::1%eth0")

    web = WebApp(parse_web_args([]))
    assert web.listener_origin == "http://127.0.0.1:8080/"
    assert web.get_advertised_url() == "http://127.0.0.1:8080/"
    assert web.exposure_warning() is None
    assert web.shell_variables() == {"MAGI_WEB_URL": "http://127.0.0.1:8080/"}

    exposed = WebApp(parse_web_args(["--host", "10.0.0.7"]))
    assert "plain HTTP" in (exposed.exposure_warning() or "")
    secure = WebApp(
        parse_web_args(
            ["--host", "10.0.0.7", "--tls-cert", "c.pem", "--tls-key", "k.pem"]
        )
    )
    assert secure.exposure_warning() is None
    assert secure.listener_origin == "https://10.0.0.7:8080/"

    ipv6 = WebApp(parse_web_args(["--host", "::1", "--port", "0"]))
    assert ipv6.listener_origin == "http://[::1]:0/"

    def _provider(base: str, entries: list[WebEntryUrl]) -> None:
        entries.append(WebEntryUrl("trusted", f"{base}trusted/", False))

    published = WebApp(
        parse_web_args(["--public-url", "https://app.example/ui"]),
        entry_providers=[_provider],
    )
    assert published.get_advertised_url() == "https://app.example/ui/"
    entries = published.collect_entry_urls()
    assert entries[0] == WebEntryUrl("magi web", "https://app.example/ui/", True)
    assert entries[1].open is False


def test_schedule_browser_open_opens_exact_entry_url() -> None:
    opened: list[str] = []
    delays: list[float] = []
    probes = iter([False, True])

    thread = schedule_browser_open(
        "https://app.example/ui/?token=abc",
        "127.0.0.1",
        8080,
        open_url=opened.append,
        probe=lambda host, port: next(probes),
        delay=delays.append,
    )
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert opened == ["https://app.example/ui/?token=abc"]
    assert delays == [0.1]


def test_listener_accepts_reports_open_and_closed_ports() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert _listener_accepts("127.0.0.1", port) is True
    assert _listener_accepts("127.0.0.1", 0) is False


async def test_session_listing_limits_optional_titles_to_the_dispatched_ids() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from animas import Context

    dispatch = SimpleNamespace(
        call=AsyncMock(return_value={"sessions": ["seen", "new"]})
    )
    context = Context()
    owner = Principal("owner")
    contract = HostContract(InProcessTransport(dispatch, context))
    assert (await contract.invoke(owner, "session.list"))["titles"] == {}
    backend = Mock()
    cache = Mock()
    context.provide("sessionPersistence", SimpleNamespace(backend=backend))
    context.provide("sessionProjectionCache", SimpleNamespace(cache=cache))
    backend.list.return_value = [
        SimpleNamespace(header={"id": key}) for key in ("other", "seen", "new")
    ]
    cache.cached_snapshot.side_effect = [{"values": {"title": "Saved"}}, None]
    assert (await contract.invoke(owner, "session.list"))["titles"] == {"seen": "Saved"}
    assert cache.cached_snapshot.call_count == 2
    backend.list.side_effect = OSError("directory disappeared")
    assert await contract.invoke(owner, "session.list") == {
        "sessions": ["seen", "new"],
        "titles": {},
    }
    from magimoire.session import SessionPersistenceCorruptionError

    backend.list.side_effect = SessionPersistenceCorruptionError("corrupt header")
    assert await contract.invoke(owner, "session.list") == {
        "sessions": ["seen", "new"],
        "titles": {},
    }
    backend.list.side_effect = None
    backend.list.return_value = [
        SimpleNamespace(header={"id": key}) for key in ("seen", "new")
    ]
    cache.cached_snapshot.side_effect = [
        KeyError("stale row"),
        {"values": {"title": "Saved"}},
    ]
    assert (await contract.invoke(owner, "session.list"))["titles"] == {"new": "Saved"}
