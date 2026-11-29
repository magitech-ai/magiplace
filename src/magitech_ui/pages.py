"""NiceGUI page tree: the chat shell, boot page and Plugins page."""

from __future__ import annotations

from collections.abc import Callable

from nicegui import ui
from nicegui_ai.mth.app import MthApp

from magitech_ui.boot import BootPage
from magitech_ui.contract import HostContract, Principal
from magitech_ui.marketplace import Marketplace, MarketplaceError, PluginsPageModel


def prompt_sender(
    contract: HostContract,
    principal: Principal,
    session_id: str,
) -> Callable[[str], object]:
    """Build the composer callback that sends a prompt through the contract."""

    async def _send(text: str) -> object:
        return await contract.invoke(
            principal, "session.prompt", {"sessionId": session_id, "text": text}
        )

    return _send


def _install(model: PluginsPageModel, component_id: str) -> None:
    try:
        result = model.install(component_id)
    except MarketplaceError as exc:
        ui.notify(exc.code, type="negative")
    else:
        ui.notify(f"installed {result['id']}", type="positive")


def register_pages(
    contract: HostContract,
    *,
    principal: Principal,
    marketplace: Marketplace,
    boot_page: BootPage | None = None,
    prefix: str = "",
    session_id: str = "web-session",
) -> None:
    """Register the Web frontend routes on the active NiceGUI app."""
    root = prefix.rstrip("/")

    @ui.page(root or "/")
    def _shell() -> None:
        MthApp(on_send_prompt=prompt_sender(contract, principal, session_id))

    @ui.page(f"{root}/plugins")
    def _plugins() -> None:
        model = PluginsPageModel(marketplace)
        ui.label("Plugins")
        for row in model.rows():
            with ui.card():
                ui.label(f"{row['name']} {row['version']}")
                if not row["installed"]:
                    ui.button(
                        "Install",
                        on_click=lambda component_id=str(row["id"]): _install(
                            model, component_id
                        ),
                    )

    @ui.page(f"{root}/boot")
    def _boot() -> None:
        page = boot_page or BootPage()
        ui.label("Loading")
        ui.label(f"{len(page.states)}/{page.total}")
        if page.failure is not None:
            ui.label(page.failure)
