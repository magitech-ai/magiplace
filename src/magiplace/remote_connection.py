"""Remote-connection surfaces: anonymous pairing landing + owner console.

The landing page is what an unauthenticated browser sees instead of a bare
401 when pairing is enabled (PARITY row 171, D-051): token entry, pairing
request with countdown and polling states, and one-time QR exchange. The
owner console is an inline sidebar view (Liveshare precedent) where any
authenticated session approves/denies pairing requests, manages one-time
QR invitations, and revokes paired devices.
"""

from __future__ import annotations

import base64
import io
from datetime import UTC, datetime

import qrcode  # type: ignore[import-untyped]
from nicegui import ui

from magiplace.pairing import PairingService

_LANDING_TEMPLATE = """
<div class="w-full max-w-md mx-auto mt-16 px-4">
  <div id="qr-error" role="alert" hidden
       class="mb-4 px-3 py-2 rounded-xl border border-red-300 bg-red-50 text-red-800 text-sm">
    This QR invitation is invalid or has already been used. You can still
    sign in with a token or request pairing below.
  </div>
  <div id="pair-panel" class="hidden">
    <div id="pair-code" class="font-mono text-3xl tracking-widest text-center"></div>
    <div id="pair-countdown" class="text-center text-sm opacity-70"></div>
    <div id="pair-status" role="status" class="text-center text-sm mt-2"></div>
    <div class="flex gap-2 justify-center mt-3">
      <button id="pair-again" type="button" hidden>Request again</button>
      <button id="pair-cancel" type="button">Cancel</button>
    </div>
  </div>
  <div id="pair-start" class="text-center">
    <button id="pair-request" type="button">Request pairing</button>
  </div>
</div>
"""

_LANDING_SCRIPT = """
<script>
function __pairingInit() {
  const root = "__ROOT__";
  const panel = document.getElementById("pair-panel");
  const start = document.getElementById("pair-start");
  const codeEl = document.getElementById("pair-code");
  const countdownEl = document.getElementById("pair-countdown");
  const statusEl = document.getElementById("pair-status");
  const againBtn = document.getElementById("pair-again");
  const cancelBtn = document.getElementById("pair-cancel");
  const requestBtn = document.getElementById("pair-request");
  const qrError = document.getElementById("qr-error");
  let ticket = null;
  let timer = null;
  let deadline = 0;

  function group(code) { return code.slice(0, 4) + " " + code.slice(4); }
  function post(path, body) {
    return fetch(root + path, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      credentials: "same-origin",
      body: JSON.stringify(body || {})
    });
  }
  function stopPolling() { if (timer !== null) { clearInterval(timer); timer = null; } }
  function showTerminal(message) {
    stopPolling();
    statusEl.textContent = message;
    againBtn.hidden = false;
    cancelBtn.hidden = true;
  }
  function tickCountdown() {
    const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
    countdownEl.textContent = Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
  }
  async function poll() {
    if (!ticket) return;
    try {
      const resp = await post("/pairing/status", {id: ticket.id, secret: ticket.secret});
      if (!resp.ok) throw new Error("status " + resp.status);
      const data = await resp.json();
      tickCountdown();
      if (data.state === "approved") { stopPolling(); window.location.href = root || "/"; }
      else if (data.state === "denied") showTerminal("Pairing was denied. Ask the owner to approve a new request.");
      else if (data.state === "expired") showTerminal("This pairing code expired. Request a new one.");
      else if (data.state === "unknown") showTerminal("This pairing request is no longer active. Request a new one.");
      else statusEl.textContent = "Waiting for approval on an already signed-in device…";
    } catch (err) {
      statusEl.textContent = "Connection problem — retrying automatically…";
    }
  }
  async function requestPairing() {
    qrError.hidden = true;
    panel.classList.remove("hidden");
    start.classList.add("hidden");
    againBtn.hidden = true;
    cancelBtn.hidden = false;
    statusEl.textContent = "Requesting a pairing code…";
    try {
      const resp = await post("/pairing/request", {});
      if (resp.status === 403) {
        showTerminal("Pairing is only available from a private network (VPN, tailnet or LAN).");
        return;
      }
      if (!resp.ok) throw new Error("request " + resp.status);
      ticket = await resp.json();
      deadline = Date.now() + ticket.expiresInSeconds * 1000;
      codeEl.textContent = group(ticket.code);
      tickCountdown();
      statusEl.textContent = "Waiting for approval on an already signed-in device…";
      stopPolling();
      timer = setInterval(poll, 2000);
    } catch (err) {
      statusEl.textContent = "Connection problem — retrying automatically…";
      setTimeout(requestPairing, 3000);
    }
  }
  requestBtn.addEventListener("click", requestPairing);
  againBtn.addEventListener("click", requestPairing);
  cancelBtn.addEventListener("click", async () => {
    stopPolling();
    if (ticket) { try { await post("/pairing/cancel", {id: ticket.id, secret: ticket.secret}); } catch (err) {} }
    ticket = null;
    panel.classList.add("hidden");
    start.classList.remove("hidden");
  });
  if (window.location.hash.length > 1) {
    const secret = window.location.hash.slice(1);
    history.replaceState(null, "", window.location.pathname + window.location.search);
    post("/pairing/qr-exchange", {secret: secret}).then((resp) => {
      if (resp.ok) window.location.href = root || "/";
      else qrError.hidden = false;
    }).catch(() => { qrError.hidden = false; });
  }
}
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", __pairingInit);
} else {
  __pairingInit();
}
</script>
"""


def _qr_png_data_uri(url: str) -> str:
    """Render a login-invitation URL as a PNG data-URI QR code."""
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    buffer = io.BytesIO()
    image = qr.make_image()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def render_pairing_landing(root: str) -> None:
    """Anonymous landing: token entry, pairing request panel, QR exchange."""
    with ui.column().classes("w-full h-screen mth-canvas items-center"):
        with ui.column().classes("w-full max-w-md mt-24 px-4 gap-3"):
            ui.label("Magimoire").classes("text-2xl font-semibold mth-ink-primary")
            ui.label("Sign in with the startup token, or pair this browser.").classes(
                "text-sm mth-ink-secondary"
            )
            token_input = ui.input("Startup token", password=True).classes("w-full")
            ui.button(
                "Sign in with token",
                on_click=lambda: (
                    ui.notify("Enter the startup token first", type="warning")
                    if not token_input.value
                    else ui.navigate.to(f"{root}/?token={token_input.value}")
                ),
            ).classes("w-full mth-btn-primary")
            ui.separator()
            ui.label("Pair this browser").classes(
                "text-base font-semibold mth-ink-primary"
            )
            ui.label(
                "Request a code, then approve it from a signed-in session "
                "on your private network."
            ).classes("text-sm mth-ink-secondary")
        ui.html(_LANDING_TEMPLATE.replace("__ROOT__", root)).classes("w-full")
        ui.add_body_html(_LANDING_SCRIPT.replace("__ROOT__", root))


def render_remote_connection_view(
    box: ui.column, pairing: PairingService | None, *, access_url: str
) -> None:
    """Owner console: access address, QR invitation, requests, devices."""
    with box:
        ui.label("Remote connection").classes("text-base font-semibold mth-ink-primary")
        if pairing is None:
            ui.label(
                "Remote pairing is not available: the web token gate is off "
                "for this host, so there is no credential to issue."
            ).classes("text-sm mth-ink-secondary")
            return
        ui.label(
            "Pair a second browser or phone on your private mesh. "
            "Requests show their observed source IP; forwarded headers "
            "are never trusted."
        ).classes("text-sm mth-ink-secondary")
        with ui.card().classes("w-full mth-recessed"):
            ui.label("Access address").classes("text-xs font-semibold mth-ink-primary")
            ui.code(access_url).classes("w-full text-xs")
            ui.label(
                "Open this address on the other device, then request "
                "pairing there or scan the one-time QR invitation."
            ).classes("text-xs mth-ink-secondary")

        qr_container = ui.column().classes("w-full gap-2")
        current_url: list[str] = [""]

        def _render_qr() -> None:
            qr_container.clear()
            with qr_container:
                ui.label("One-time QR invitation").classes(
                    "text-xs font-semibold mth-ink-primary"
                )
                with ui.row().classes("gap-2 items-center"):
                    ui.button(
                        "Regenerate QR" if current_url[0] else "Generate QR",
                        on_click=_generate_qr,
                    ).props("dense no-caps").classes("mth-btn-neutral")
                    if current_url[0]:
                        ui.button(
                            "Cancel invitation",
                            on_click=_cancel_qr,
                        ).props("dense flat no-caps").classes("mth-btn-neutral")
                if current_url[0]:
                    ui.image(_qr_png_data_uri(current_url[0])).classes("w-44")
                    ui.code(current_url[0]).classes("w-full text-[11px]")
                if pairing.invitation_used():
                    ui.label(
                        "QR invitation already used — generate a new one "
                        "for another device."
                    ).classes("text-xs mth-ink-secondary")

        def _generate_qr() -> None:
            secret = pairing.create_invitation()
            current_url[0] = f"{access_url.split('?')[0]}?login=qr#{secret}"
            _render_qr()

        def _cancel_qr() -> None:
            pairing.clear_invitation()
            current_url[0] = ""
            _render_qr()

        _render_qr()

        requests_container = ui.column().classes("w-full gap-2")

        def _render_requests() -> None:
            requests_container.clear()
            pending = pairing.pending()
            with requests_container:
                ui.label("Pairing requests").classes(
                    "text-xs font-semibold mth-ink-primary"
                )
                if not pending:
                    ui.label("No pending pairing requests.").classes(
                        "text-xs mth-ink-secondary"
                    )
                for view in pending:
                    with ui.row().classes(
                        "w-full items-center gap-3 px-3 py-2 rounded-xl border mth-border-seam"
                    ):
                        ui.label(view.code).classes(
                            "font-mono font-semibold mth-ink-primary"
                        )
                        ui.label(f"source IP {view.source_ip}").classes(
                            "text-xs mth-ink-secondary"
                        )
                        ui.label(f"expires in {view.expires_in_seconds}s").classes(
                            "text-xs mth-ink-muted"
                        )
                        ui.button(
                            "Approve",
                            on_click=lambda _, code=view.code: _decide(code, True),
                        ).props("dense no-caps").classes("mth-btn-primary")
                        ui.button(
                            "Deny",
                            on_click=lambda _, code=view.code: _decide(code, False),
                        ).props("dense flat no-caps").classes("mth-btn-neutral")

        def _decide(code: str, approve: bool) -> None:
            result = pairing.decide(code, approve)
            if result is not None:
                ui.notify(
                    "Pairing approved" if approve else "Pairing denied",
                    type="positive" if approve else "warning",
                )
            _render_requests()

        _render_requests()

        def _refresh() -> None:
            _render_qr()
            _render_requests()
            _render_devices()

        ui.timer(2.0, _refresh)

        devices_container = ui.column().classes("w-full gap-2")

        def _render_devices() -> None:
            devices_container.clear()
            devices = pairing.devices()
            with devices_container:
                ui.label("Paired devices").classes(
                    "text-xs font-semibold mth-ink-primary"
                )
                if not devices:
                    ui.label("No paired devices yet.").classes(
                        "text-xs mth-ink-secondary"
                    )
                for device in devices:
                    when = datetime.fromtimestamp(device.created_at, tz=UTC).strftime(
                        "%Y-%m-%d %H:%M UTC"
                    )
                    with ui.row().classes(
                        "w-full items-center gap-3 px-3 py-2 rounded-xl border mth-border-seam"
                    ):
                        ui.label(f"device {device.device_id}").classes(
                            "font-mono text-xs mth-ink-primary"
                        )
                        ui.label(f"source IP {device.source_ip}").classes(
                            "text-xs mth-ink-secondary"
                        )
                        ui.label(when).classes("text-xs mth-ink-muted")
                        ui.button(
                            "Revoke",
                            on_click=lambda _, did=device.device_id: _revoke(did),
                        ).props("dense flat no-caps").classes("mth-btn-neutral")

        def _revoke(device_id: str) -> None:
            if pairing.revoke(device_id):
                ui.notify("Device revoked", type="positive")
            _render_devices()

        _render_devices()
