"""NiceGUI page tree: DSH-parity chat shell, WebAuth, Plugins, Liveshare, and Viewer."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable, Sequence
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from nicegui import app as ng_app
from nicegui import ui
from nicegui.elements.timer import Timer
from nicegui_ai.mth.icons import install_coolicons
from nicegui_ai.mth.theme import setup_mth_theme

from magiplace.auth import WEB_COOKIE_NAME, WebAuth
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector, SessionEventFeed
from magiplace.inline_views import (
    install_component,
    liveshare_create_action,
    liveshare_remove_action,
    render_liveshare_cards,
    render_plugins_view,
    trigger_account_action,
)
from magiplace.liveshare import OwnerSharesModel
from magiplace.liveshare_viewer import ViewerPageModel, ViewerRelayClient
from magiplace.marketplace import (
    Marketplace,
    PluginsPageModel,
    host_marketplace_from_transport,
)
from magiplace.mcp_accounts import McpAccounts
from magiplace.pairing import PairingRefused, PairingService, is_mesh_address
from magiplace.personalized_pages import PersonalizedPagesRegistry
from magiplace.remote_connection import render_pairing_landing
from magiplace.settings_modal import UiSettingsState
from magiplace.shell_controller import ShellController
from magiplace.shell_layout import install_shell_styles, render_window_controls

BASE_UI_BUNDLE = "magimoire-base-ui"


async def _resolve_theme_mode(contract: HostContract, principal: Principal) -> str:
    """Use the same saved preference or system default on every first paint."""
    try:
        stored = await contract.invoke(
            principal, "settings.get", {"key": "ui.preferences"}
        )
    except Exception:
        stored = None
    if isinstance(stored, dict) and isinstance(stored.get("value"), dict):
        return UiSettingsState.from_dict(stored["value"]).theme_mode
    return UiSettingsState.theme_mode


async def _host_capabilities(
    contract: HostContract, principal: Principal
) -> dict[str, Any]:
    """Best-effort host capability flags for the standalone pages ({} on failure)."""
    try:
        raw = await contract.invoke(principal, "host.capabilities")
    except Exception:
        return {}
    return dict(raw) if isinstance(raw, dict) else {}


def _install(model: PluginsPageModel, component_id: str) -> None:
    install_component(model, component_id)


def _account_action(model: PluginsPageModel, action: str, server: str) -> None:
    trigger_account_action(model, action, server)


def _liveshare_create(
    model: OwnerSharesModel,
    principal: Principal,
    on_done: Callable[[], object] | None = None,
) -> None:
    liveshare_create_action(model, principal, on_done=on_done)


def _liveshare_remove(
    model: OwnerSharesModel,
    principal: Principal,
    share_id: str,
    on_done: Callable[[], object] | None = None,
) -> None:
    liveshare_remove_action(model, principal, share_id, on_done=on_done)


def _page_header(title: str, icon: str, root: str) -> ui.row:
    """Render a shared Magitech-styled top header bar for standalone routes."""
    header = ui.row().classes(
        "w-full h-14 mth-sidebar border-b mth-border-seam px-6 items-center justify-between shrink-0"
    )
    with header:
        with ui.row().classes("items-center gap-3"):
            ui.button(
                "Back",
                icon="arrow_back",
                on_click=lambda: ui.navigate.to(root or "/"),
            ).props("dense flat no-caps size=sm").classes(
                "mth-btn-neutral px-3 py-1 text-xs"
            )
            ui.icon(icon, size="20px").classes("mth-ink-accent")
            ui.label(title).classes(
                "text-base font-semibold mth-ink-primary tracking-tight"
            )
    return header


async def _json_payload(request: Request) -> dict[str, Any]:
    """Best-effort JSON object body for pairing endpoints ({} on garbage)."""
    try:
        payload = await request.json()
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _request_source_ip(request: Request) -> str:
    """Socket source address of a request; forwarded headers never trusted."""
    return request.client.host if request.client is not None else ""


def _check_web_auth(
    request: Request,
    web_auth: WebAuth | None,
    redirect_path: str,
    trusted_hosts: Sequence[str] = (),
    pairing: PairingService | None = None,
) -> Response | None:
    """Enforce trusted hosts and tokenized startup auth; return Response on block."""
    if trusted_hosts:
        raw_host = (request.headers.get("host") or "").strip().lower()
        hostname = raw_host.split(":", 1)[0]
        allowed = {
            h.strip().lower().split(":", 1)[0] for h in trusted_hosts if h.strip()
        }
        if hostname not in allowed:
            return Response(content="Untrusted Host header", status_code=400)
    if web_auth is None:
        return None
    token = request.query_params.get("token")
    if web_auth.is_valid_token(token):
        resp = RedirectResponse(url=redirect_path, status_code=303)
        resp.set_cookie(
            key=WEB_COOKIE_NAME,
            value=web_auth.cookie_value(),
            httponly=True,
            samesite="lax",
            path="/",
        )
        return resp
    if web_auth.is_authorized(request.cookies):
        return None
    if pairing is not None and pairing.is_device_cookie(
        request.cookies.get(WEB_COOKIE_NAME)
    ):
        return None
    return Response(
        content="Unauthorized: open the tokenized URL printed at startup",
        status_code=401,
    )


def _render_stream_item(item: Any, container: ui.element) -> None:
    """Render one stream event value as structured content (not a str() dump).

    Each item is a viewer stream event with a ``type`` and ``payload`` (the
    AG-UI-style projection the owner emits). Unknown or scalar items fall back
    to their string form.
    """
    if not isinstance(item, dict):
        with container:
            ui.label(str(item)).classes(
                "text-sm mth-ink-primary mth-recessed p-2.5 rounded-xl w-full"
            )
        return
    kind = str(item.get("type", ""))
    payload = item.get("payload", {})
    if not isinstance(payload, dict):
        payload = {}

    if kind == "assistant/message":
        message = payload.get("message")
        if isinstance(message, dict):
            blocks = message.get("content", [])
            if isinstance(blocks, list):
                for block in blocks:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") in ("text", "reasoning"):
                        with container:
                            ui.label(str(block.get("text", ""))).classes(
                                "text-sm mth-ink-primary mth-recessed p-2.5 rounded-xl w-full"
                            )
    elif kind == "tool/call":
        with container:
            ui.label(f"🔧 {str(payload.get('name', 'tool'))}").classes(
                "text-xs mth-font-mono mth-ink-secondary p-2 rounded-xl w-full"
            )
            ui.label(f"call {str(payload.get('callId', ''))}").classes(
                "text-[10px] mth-ink-muted p-1 rounded-xl w-full"
            )
    elif kind == "tool/result":
        with container:
            ui.label(f"✓ {str(payload.get('callId', ''))}").classes(
                "text-xs mth-font-mono mth-ink-secondary p-2 rounded-xl w-full"
            )
            content = payload.get("content", "")
            if content:
                ui.label(str(content)).classes(
                    "text-sm mth-ink-primary mth-recessed p-2.5 rounded-xl w-full"
                )
    elif kind == "turn/end":
        with container:
            ui.label("turn ended").classes("text-xs mth-font-mono mth-ink-secondary")
    elif kind == "approval/asked":
        with container:
            ui.label(f"approval: {str(payload.get('toolName', 'tool'))}").classes(
                "text-xs mth-font-mono mth-ink-warn p-2 rounded-xl w-full"
            )
    elif kind == "user/question":
        with container:
            ui.label(f"? {str(payload.get('question', ''))}").classes(
                "text-xs mth-font-mono mth-ink-warn p-2 rounded-xl w-full"
            )
    else:
        with container:
            ui.label(str(item)).classes(
                "text-sm mth-ink-primary mth-recessed p-2.5 rounded-xl w-full"
            )


def _item_hash(item: Any) -> str:
    """Stable content hash of one stream item for cross-poll dedup.

    ``normalize_stream_value`` builds fresh dict objects on every poll, so object
    identity (``id()``) cannot recognise re-delivered content. A canonical JSON
    encoding does, so identical content delivered on separate polls is rendered
    once.
    """
    return json.dumps(item, sort_keys=True, default=str)


def register_pages(
    contract: HostContract,
    *,
    principal: Principal,
    marketplace: Marketplace | None = None,
    mcp_accounts: McpAccounts | None = None,
    prefix: str = "",
    session_id: str = "web-session",
    live_feed: bool = False,
    viewer_client: ViewerRelayClient | None = None,
    web_auth: WebAuth | None = None,
    trusted_hosts: Sequence[str] = (),
    ui_profile: str | None = None,
    personalized_pages: PersonalizedPagesRegistry | None = None,
    pairing: PairingService | None = None,
    frameless: bool = False,
) -> None:
    """Register the Web frontend routes on the active NiceGUI app."""
    install_coolicons()
    root = prefix.rstrip("/")
    enabled_ui_bundles: tuple[str, ...] = (BASE_UI_BUNDLE, "magiplace-host")
    if ui_profile:
        from magimoire.profiles.launcher import (
            read_components,
        )

        enabled_ui_bundles = (
            BASE_UI_BUNDLE,
            "magiplace-host",
            *read_components(ui_profile),
        )

    async def _page_theme() -> None:
        mode = await _resolve_theme_mode(contract, principal)
        setup_mth_theme(mode)
        install_shell_styles(mode)

    @ui.page(root or "/")
    async def _shell(request: Request) -> Response | None:
        auth_response = _check_web_auth(
            request, web_auth, root or "/", trusted_hosts, pairing
        )
        if auth_response is not None:
            if pairing is not None and auth_response.status_code == 401:
                render_pairing_landing(root)
                return None
            return auth_response
        base_url = f"{request.url.scheme}://{request.url.netloc}{root}"
        # Per-client feed/projector: replay is bounded by this session's own
        # history instead of a process-wide projection whose unbounded
        # accumulation made every cold load slower (and leaked other
        # sessions' payloads into every page).
        feed = (
            SessionEventFeed(contract, principal, session_id, EventProjector())
            if live_feed
            else None
        )
        if frameless:
            render_window_controls()
        controller = ShellController(
            contract,
            principal,
            session_id=session_id,
            projector=feed.projector if feed else EventProjector(),
            marketplace=marketplace,
            mcp_accounts=mcp_accounts,
            event_feed=feed,
            root=root,
            enabled_ui_bundles=enabled_ui_bundles,
            theme_mode=await _resolve_theme_mode(contract, principal),
            pairing=pairing,
            access_url=(
                web_auth.entry_url(base_url) if web_auth is not None else base_url
            ),
        )
        # NiceGUI's global keyboard skips focused form controls. Forward
        # only shortcuts from those controls inside the shell, leaving text
        # entry and detached dialogs to their own handlers.
        controller.app.on(
            "keydown",
            lambda e: controller.handle_key(**e.args),
            js_handler="""e => {
                if (e.repeat || e.defaultPrevented || e.isComposing ||
                    !e.target.matches('input, button, textarea, select')) return
                if (e.ctrlKey || e.metaKey || e.altKey || e.key === 'Escape') {
                    emit({key: e.key, ctrl: e.ctrlKey || e.metaKey,
                          shift: e.shiftKey, alt: e.altKey})
                }
            }""",
        )
        ui.keyboard(
            repeating=False,
            on_key=lambda e: (
                controller.handle_key(
                    e.key.name,
                    ctrl=bool(e.modifiers.ctrl or e.modifiers.meta),
                    shift=bool(e.modifiers.shift),
                    alt=bool(getattr(e.modifiers, "alt", False)),
                )
                if e.action.keydown
                else None
            ),
        )
        await controller.load_model_catalog()
        await controller.load_skill_catalog()
        await controller.load_command_descriptors()
        settings_section = request.query_params.get("settings")
        if settings_section:
            modal = controller.open_settings()
            modal.set_section(
                settings_section if settings_section in modal.nav_buttons else "general"
            )
        with contextlib.suppress(ValueError):
            await controller.poll_live()
        controller.start_terminal_stream()
        if feed is not None:

            async def _poll() -> None:
                try:
                    await controller.poll_live()
                except ValueError:
                    return

            ui.timer(0.5, _poll)
        return None

    if pairing is not None:
        svc = pairing

        def _pairing_owner_ok(request: Request) -> bool:
            if web_auth is None:
                return True
            if web_auth.is_authorized(request.cookies):
                return True
            return svc.is_device_cookie(request.cookies.get(WEB_COOKIE_NAME))

        def _with_pairing_cookie(response: Response, cookie: str) -> Response:
            response.set_cookie(
                key=WEB_COOKIE_NAME,
                value=cookie,
                httponly=True,
                samesite="lax",
                path="/",
            )
            return response

        @ng_app.post(f"{root}/pairing/request")
        async def _pairing_request(request: Request) -> Response:
            try:
                ticket = svc.request_pairing(_request_source_ip(request))
            except PairingRefused:
                return JSONResponse({"error": "outside_mesh"}, status_code=403)
            return JSONResponse(
                {
                    "id": ticket.ticket_id,
                    "secret": ticket.secret,
                    "code": ticket.code,
                    "sourceIp": ticket.source_ip,
                    "expiresInSeconds": ticket.expires_in_seconds,
                }
            )

        @ng_app.post(f"{root}/pairing/status")
        async def _pairing_status(request: Request) -> Response:
            payload = await _json_payload(request)
            result = svc.poll(
                str(payload.get("id", "")), str(payload.get("secret", ""))
            )
            response = JSONResponse({"state": result.state})
            if result.cookie_value is not None:
                _with_pairing_cookie(response, result.cookie_value)
            return response

        @ng_app.post(f"{root}/pairing/cancel")
        async def _pairing_cancel(request: Request) -> Response:
            payload = await _json_payload(request)
            cancelled = svc.cancel(
                str(payload.get("id", "")), str(payload.get("secret", ""))
            )
            return Response(status_code=204 if cancelled else 404)

        @ng_app.post(f"{root}/pairing/qr-exchange")
        async def _pairing_qr_exchange(request: Request) -> Response:
            source_ip = _request_source_ip(request)
            if not is_mesh_address(source_ip):
                return Response(status_code=403)
            payload = await _json_payload(request)
            cookie = svc.exchange_invitation(str(payload.get("secret", "")), source_ip)
            if cookie is None:
                return Response(status_code=410)
            return _with_pairing_cookie(Response(status_code=204), cookie)

        @ng_app.get(f"{root}/pairing/requests")
        async def _pairing_requests(request: Request) -> Response:
            if not _pairing_owner_ok(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            return JSONResponse(
                {
                    "requests": [
                        {
                            "code": view.code,
                            "sourceIp": view.source_ip,
                            "expiresInSeconds": view.expires_in_seconds,
                        }
                        for view in svc.pending()
                    ]
                }
            )

        @ng_app.post(f"{root}/pairing/decide")
        async def _pairing_decide(request: Request) -> Response:
            if not _pairing_owner_ok(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            payload = await _json_payload(request)
            result = svc.decide(
                str(payload.get("code", "")), bool(payload.get("approve"))
            )
            if result is None:
                return JSONResponse({"error": "unknown_code"}, status_code=404)
            return JSONResponse({"result": result})

        @ng_app.post(f"{root}/pairing/login-qr")
        async def _pairing_login_qr(request: Request) -> Response:
            if not _pairing_owner_ok(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            secret = svc.create_invitation()
            base = f"{request.url.scheme}://{request.url.netloc}{root}"
            return JSONResponse({"url": f"{base}/?login=qr#{secret}"})

        @ng_app.get(f"{root}/pairing/devices")
        async def _pairing_devices(request: Request) -> Response:
            if not _pairing_owner_ok(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            return JSONResponse(
                {
                    "devices": [
                        {
                            "id": device.device_id,
                            "sourceIp": device.source_ip,
                            "createdAt": device.created_at,
                        }
                        for device in svc.devices()
                    ]
                }
            )

        @ng_app.post(f"{root}/pairing/revoke")
        async def _pairing_revoke(request: Request) -> Response:
            if not _pairing_owner_ok(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            payload = await _json_payload(request)
            revoked = svc.revoke(str(payload.get("id", "")))
            return Response(status_code=204 if revoked else 404)

    @ui.page(f"{root}/account/callback")
    async def _account_callback(request: Request) -> Response:
        """Complete the OIDC authorization-code callback and return to the shell.

        Deliberately not gated by ``WebAuth`` token auth: the browser returns
        to the registered redirect host, which may differ from the host-cookie
        scope, and the PKCE ``state`` binding is the authorization check. The
        trusted-host allowlist still applies when configured.
        """
        auth_response = _check_web_auth(
            request, None, f"{root}/account/callback", trusted_hosts
        )
        if auth_response is not None:
            return auth_response
        if request.query_params.get("error"):
            # Clerk redirects here with an OAuth error when the user denies
            # consent; return to the shell instead of showing a raw error page.
            ui.notify("Sign-in was cancelled", type="warning")
            return RedirectResponse(url=root or "/", status_code=303)
        state = request.query_params.get("state")
        code = request.query_params.get("code")
        if not state or not code:
            return Response("Invalid sign-in callback", status_code=400)
        try:
            await contract.invoke(
                principal, "account.complete", {"state": state, "code": code}
            )
        except Exception:
            return Response("Sign-in failed", status_code=400)
        return RedirectResponse(url=root or "/", status_code=303)

    @ui.page(f"{root}/plugins")
    async def _plugins(request: Request) -> Response | None:
        auth_response = _check_web_auth(
            request, web_auth, f"{root}/plugins", trusted_hosts, pairing
        )
        if auth_response is not None:
            return auth_response
        await _page_theme()
        host_market = host_marketplace_from_transport(contract, principal)
        model = PluginsPageModel(marketplace, accounts=mcp_accounts, host=host_market)

        def _open_settings(section: str) -> None:
            ui.navigate.to(f"{root or '/'}?settings={section}")

        with ui.column().classes("w-full h-screen overflow-hidden mth-canvas gap-0"):
            _page_header("Plugins", "extension", root)
            with ui.scroll_area().classes("w-full flex-grow"):
                body = ui.column().classes("w-full p-6")
                render_plugins_view(
                    body,
                    model,
                    on_install=_install,
                    on_account_action=_account_action,
                    on_open_settings=_open_settings,
                    capabilities=await _host_capabilities(contract, principal),
                )
        return None

    @ui.page(f"{root}/liveshare")
    async def _liveshare(request: Request) -> Response | None:
        auth_response = _check_web_auth(
            request, web_auth, f"{root}/liveshare", trusted_hosts, pairing
        )
        if auth_response is not None:
            return auth_response
        await _page_theme()
        model = OwnerSharesModel(contract.transport)
        with ui.column().classes("w-full h-screen overflow-hidden mth-canvas gap-0"):
            header = _page_header("Liveshare Shares", "cast", root)

            with ui.scroll_area().classes("w-full flex-grow"):
                container = ui.column().classes("w-full max-w-4xl mx-auto p-6 gap-3")

            async def _refresh_shares() -> None:
                container.clear()
                await render_liveshare_cards(
                    container,
                    model,
                    principal,
                    on_remove=lambda m, p, sid: _liveshare_remove(
                        m, p, sid, on_done=_refresh_shares
                    ),
                )

            with header:
                ui.button(
                    "Create Share",
                    icon="add",
                    on_click=lambda: _liveshare_create(
                        model, principal, on_done=_refresh_shares
                    ),
                ).props("dense unelevated no-caps size=sm").classes(
                    "mth-btn-accent px-4 py-1 text-xs"
                )

            await _refresh_shares()
        return None

    @ui.page(f"{root}/share/{{share_id}}")
    async def _share(share_id: str, request: Request) -> Response | None:
        # Public viewer route: no token auth (the share id is the capability),
        # but the trusted-host allowlist still applies when configured.
        auth_response = _check_web_auth(
            request, None, f"{root}/share/{share_id}", trusted_hosts
        )
        if auth_response is not None:
            return auth_response
        await _page_theme()
        with ui.column().classes("w-full h-screen overflow-hidden mth-canvas gap-0"):
            _page_header("Shared Session", "share", root)
            with ui.scroll_area().classes("w-full flex-grow"):
                body = ui.column().classes("w-full max-w-3xl mx-auto p-6 gap-4")
                with body:
                    if viewer_client is None:
                        ui.label("No relay is configured for viewer access.").classes(
                            "text-sm mth-ink-secondary"
                        )
                        return None
                    model = ViewerPageModel(viewer_client)
                    try:
                        state: dict[str, Any] = await model.read(share_id)
                    except Exception as exc:
                        ui.label(f"Could not read this share: {exc}").classes(
                            "text-sm mth-ink-danger"
                        )
                        return None
                    with ui.card().classes(
                        "w-full mth-elevated rounded-2xl p-4 gap-1.5 shadow-none"
                    ):
                        title = state.get("sessionTitle") or share_id
                        ui.label(str(title)).classes(
                            "text-base font-semibold mth-ink-primary"
                        )
                        ui.label(f"Mode: {state['mode']}").classes(
                            "text-xs mth-font-mono mth-ink-primary"
                        )
                        if state.get("reason"):
                            ui.label(f"Reason: {state['reason']}").classes(
                                "text-xs mth-ink-warn"
                            )
                        if state.get("unconfirmed"):
                            ui.label("This share's state is unconfirmed.").classes(
                                "text-xs mth-ink-warn"
                            )
                        ui.label(
                            f"Fork: {'on' if state.get('forkAllowed') else 'off'}"
                        ).classes("text-xs mth-font-mono mth-ink-secondary")
                        if state.get("owner"):
                            ui.label(f"Owner: {state['owner']}").classes(
                                "text-xs mth-font-mono mth-ink-secondary"
                            )
                        sessions = state.get("sessionIds") or []
                        if sessions:
                            ui.label(
                                f"Sessions: {', '.join(str(s) for s in sessions)}"
                            ).classes("text-xs mth-font-mono mth-ink-secondary")

                    feed = ui.card().classes(
                        "w-full mth-elevated rounded-2xl p-4 gap-2 shadow-none"
                    )
                    with feed:
                        ui.label("Live turns:").classes(
                            "font-bold text-xs mth-font-mono uppercase mth-ink-muted"
                        )
                    try:
                        await model.open_stream(
                            share_id,
                            "session/events",
                            {"sessionId": sessions[0] if sessions else share_id},
                        )
                    except Exception as exc:
                        with feed:
                            ui.label(f"Stream unavailable: {exc}").classes(
                                "text-xs mth-ink-danger"
                            )
                        return None

                    poll_timer: Timer | None = None
                    stream_closed = [False]
                    rendered_empty = [False]
                    # Polls return DELTA values: the owner's stream queue consumes
                    # each value when a poll drains it, so a value is not
                    # re-delivered across polls. Dedup below is therefore a
                    # safeguard against identical re-delivery (same content as a
                    # fresh dict per poll), keyed on content hash, not id().
                    rendered_hashes: set[str] = set()

                    async def _poll_stream() -> None:
                        if stream_closed[0]:
                            return
                        try:
                            value = await model.poll_stream(share_id)
                        except Exception as exc:
                            with feed:
                                ui.label(f"Stream unavailable: {exc}").classes(
                                    "text-xs mth-ink-danger"
                                )
                            stream_closed[0] = True
                            if poll_timer is not None:
                                poll_timer.cancel()
                            return
                        if value.get("end"):
                            with feed:
                                ui.label("(stream ended)").classes(
                                    "text-xs mth-font-mono mth-ink-secondary"
                                )
                            stream_closed[0] = True
                            if poll_timer is not None:
                                poll_timer.cancel()
                            return
                        if value.get("failure"):
                            with feed:
                                ui.label(
                                    f"Stream failed: {value['failure']['code']}"
                                ).classes("text-xs mth-font-mono mth-ink-danger")
                            stream_closed[0] = True
                            if poll_timer is not None:
                                poll_timer.cancel()
                            return
                        if value.get("pending"):
                            with feed:
                                ui.label("(waiting for the next turn…)").classes(
                                    "text-xs mth-font-mono mth-ink-secondary"
                                )
                            rendered_empty[0] = False
                            return
                        values = value.get("values", [])
                        if values:
                            for item in values:
                                item_hash = _item_hash(item)
                                if item_hash in rendered_hashes:
                                    continue
                                rendered_hashes.add(item_hash)
                                _render_stream_item(item, feed)
                            rendered_empty[0] = False
                        elif "value" in value:
                            item = value["value"]
                            item_hash = _item_hash(item)
                            if item_hash not in rendered_hashes:
                                rendered_hashes.add(item_hash)
                                with feed:
                                    _render_stream_item(item, feed)
                            rendered_empty[0] = False
                        elif not rendered_empty[0]:
                            with feed:
                                ui.label("(no turn yet)").classes(
                                    "text-xs mth-font-mono mth-ink-secondary"
                                )
                            rendered_empty[0] = True

                    await _poll_stream()
                    poll_timer = ui.timer(0.5, _poll_stream, immediate=False)
        return None

    @ui.page(f"{root}/pages/{{slug}}")
    async def _personalized_page(slug: str, request: Request) -> Response | None:
        auth_response = _check_web_auth(
            request, web_auth, f"{root}/pages/{slug}", trusted_hosts, pairing
        )
        if auth_response is not None:
            return auth_response
        await _page_theme()
        registry = personalized_pages or PersonalizedPagesRegistry()
        entry = registry.get_page(slug)
        with ui.column().classes("w-full min-h-screen mth-canvas p-6 items-center"):
            with ui.card().classes(
                "w-[780px] max-w-[96vw] mth-elevated rounded-[24px] p-6 gap-4 shadow-none"
            ):
                if entry is None:
                    ui.label(f"Page not found: {slug}").classes(
                        "text-base font-semibold mth-ink-primary"
                    )
                    return None
                ui.label(entry.title).classes("text-xl font-semibold mth-ink-primary")
                if entry.format == "html":
                    ui.html(entry.content, sanitize=True).classes("w-full")
                else:
                    ui.markdown(entry.content).classes("w-full")
        return None
