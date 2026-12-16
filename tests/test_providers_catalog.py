"""Tests for provider mounting, model catalog loading, and Settings Models view."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User
from nicegui_ai.mth.state import MthModelOption

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.providers import mount_configured_providers
from magiplace.settings_modal import SettingsModal, UiSettingsState
from magiplace.shell_controller import ShellController


class _FakeContext:
    """Minimal Animas context stub capturing ctx.use() registrations."""

    def __init__(self) -> None:
        self.uses: list[tuple[Any, Any]] = []

    def use(self, fn: Any, config: Any = None) -> None:
        self.uses.append((fn, config))


def test_mount_configured_providers_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Kilo Gateway mounts by default; pollinations and the kilo CLI do not.

    Anonymous (no KILO_API_KEY) mounts an empty kilo-gateway profile so the
    free catalog is visible; a present key upgrades the same lane to the
    keyed profile. Keyed and pi-ai routes mount only when configured.
    """
    for var in (
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "XAI_API_KEY",
        "KILO_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    ctx_min = _FakeContext()
    mounted_min = mount_configured_providers(ctx_min)
    assert mounted_min == ["credentials-local", "kilo-gateway"]
    assert "pollinations" not in mounted_min
    assert "kilo" not in mounted_min
    assert len(ctx_min.uses) == 2
    assert ctx_min.uses[1][1] == {"providers": {"kilo-gateway": {}}}

    monkeypatch.setenv("OPENROUTER_API_KEY", "or-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ant-secret")
    monkeypatch.setenv("KILO_API_KEY", "kilo-secret")

    ctx_all = _FakeContext()
    mounted_all = mount_configured_providers(ctx_all)
    assert mounted_all == [
        "credentials-local",
        "kilo-gateway",
        "openrouter",
        "anthropic",
    ]
    assert len(ctx_all.uses) == 2
    assert ctx_all.uses[1][1] == {
        "providers": {
            "kilo-gateway": {"apiKeyEnv": "KILO_API_KEY"},
            "openrouter": {"apiKeyEnv": "OPENROUTER_API_KEY"},
            "anthropic": {"apiKeyEnv": "ANTHROPIC_API_KEY"},
        }
    }


def test_mount_configured_providers_never_mounts_kilo_cli(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The kilo CLI provider is opt-in via the marketplace bundle, never here.

    Even when a profile bundle already registered a ``kilo`` route (or none
    did), magiplace mounts no CLI provider itself and carries no dead CLI
    machinery (``CLI_PROVIDERS`` / ``_APPLY`` / ``_registered_provider_routes``).
    """
    import magiplace.providers as providers_module

    assert providers_module.ANONYMOUS_PROVIDERS == ("kilo-gateway",)
    assert "pollinations" not in providers_module.ANONYMOUS_PROVIDERS
    assert not hasattr(providers_module, "CLI_PROVIDERS")
    assert not hasattr(providers_module, "_APPLY")
    assert not hasattr(providers_module, "_registered_provider_routes")

    for var in (
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "XAI_API_KEY",
        "KILO_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    class _Llm:
        def list_providers(self) -> list[dict[str, str]]:
            return [{"id": "kilo", "name": "Kilo Code"}]

    class _EmptyLoader:
        def entries(self) -> list[Any]:
            return []

    class _Context(_FakeContext):
        def get(self, key: str, default: Any = None, *, strict: bool = True) -> Any:
            del default, strict
            return _Llm() if key == "llm" else _EmptyLoader()

    ctx = _Context()
    mounted = mount_configured_providers(ctx)
    assert mounted == ["credentials-local", "kilo-gateway"]
    assert "kilo" not in mounted
    # credentials-local + conduit only: no kilo fiber is ever created here.
    assert len(ctx.uses) == 2
    assert all("kilo" not in getattr(fn, "__module__", "") for fn, _config in ctx.uses)


async def test_mount_configured_providers_updates_loader_fiber_in_running_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in (
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "XAI_API_KEY",
        "KILO_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    updates: list[dict[str, Any]] = []
    scheduled: list[Any] = []

    class _Fiber:
        async def update(self, config: dict[str, Any]) -> None:
            updates.append(config)

    class _Loader:
        def entries(self) -> list[Any]:
            return [type("Entry", (), {"id": "llm-conduit", "fiber": _Fiber()})()]

    class _Context(_FakeContext):
        def get(self, key: str, default: Any = None, *, strict: bool = True) -> Any:
            del key, default, strict
            return _Loader()

        def _schedule_task(self, coroutine: Any) -> None:
            scheduled.append(coroutine)

    ctx = _Context()
    assert mount_configured_providers(ctx) == ["credentials-local", "kilo-gateway"]
    assert len(scheduled) == 1
    await scheduled.pop()
    assert updates == [{"providers": {"kilo-gateway": {}}}]


async def test_mount_configured_providers_merges_existing_profile_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in (
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "XAI_API_KEY",
        "KILO_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "env-openai-key")

    updates: list[dict[str, Any]] = []
    scheduled: list[Any] = []

    class _Fiber:
        async def update(self, config: dict[str, Any]) -> None:
            updates.append(config)

    class _Loader:
        def entries(self) -> list[Any]:
            return [
                type(
                    "Entry",
                    (),
                    {
                        "id": "llm-conduit",
                        "fiber": _Fiber(),
                        "options": {
                            "config": {
                                "providers": {
                                    "openai": {
                                        "apiKeyEnv": "CUSTOM_OPENAI_KEY",
                                        "baseURL": "https://proxy.example/v1",
                                    },
                                    "acme-gw": {
                                        "api": "openai-completions",
                                        "baseURL": "https://acme.example/v1",
                                        "models": [{"id": "acme-1"}],
                                    },
                                    "ignored-non-mapping": "invalid",
                                }
                            }
                        },
                    },
                )()
            ]

    class _Context(_FakeContext):
        def get(self, key: str, default: Any = None, *, strict: bool = True) -> Any:
            del key, default, strict
            return _Loader()

        def _schedule_task(self, coroutine: Any) -> None:
            scheduled.append(coroutine)

    ctx = _Context()
    mounted = mount_configured_providers(ctx)
    assert mounted == ["credentials-local", "kilo-gateway", "openai"]
    assert len(scheduled) == 1
    await scheduled.pop()
    assert updates == [
        {
            "providers": {
                "kilo-gateway": {},
                "openai": {
                    "apiKeyEnv": "CUSTOM_OPENAI_KEY",
                    "baseURL": "https://proxy.example/v1",
                },
                "acme-gw": {
                    "api": "openai-completions",
                    "baseURL": "https://acme.example/v1",
                    "models": [{"id": "acme-1"}],
                },
            }
        }
    ]


@pytest.fixture
async def catalog_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean test route."""

    @ui.page("/catalog-probe")
    def _probe_page() -> None:
        ui.label("catalog-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


class _CatalogTransport:
    """In-memory transport serving configurable llm/providers/list and llm/models/list."""

    def __init__(
        self,
        *,
        providers_result: Any = None,
        models_by_provider: dict[str, Any] | None = None,
        fail_providers: bool = False,
        fail_models_for: set[str] | None = None,
        credentials_result: Any = None,
        fail_credentials: bool = False,
    ) -> None:
        self.providers_result = providers_result
        self.models_by_provider = models_by_provider or {}
        self.fail_providers = fail_providers
        self.fail_models_for = fail_models_for or set()
        self.credentials_result = credentials_result
        self.fail_credentials = fail_credentials
        self.calls: list[tuple[str, Any]] = []
        self.prompt_received = asyncio.Event()

    async def call(self, method: str, params: object) -> Any:
        self.calls.append((method, params))
        if method == "session/prompt":
            self.prompt_received.set()
        if method == "llm/providers/list":
            if self.fail_providers:
                raise RuntimeError("providers failed")
            return self.providers_result
        if method == "llm/models/list":
            assert isinstance(params, dict)
            route = str(params["provider"])
            if route in self.fail_models_for:
                raise RuntimeError(f"models failed for {route}")
            return self.models_by_provider.get(route, {"models": []})
        if method == "credentials/describe":
            if self.fail_credentials:
                raise RuntimeError("credentials failed")
            return self.credentials_result
        return {"ok": True}

    def params_for(self, method: str) -> list[Any]:
        return [params for name, params in self.calls if name == method]


async def test_shell_controller_load_model_catalog_and_settings_sync(
    catalog_gui: User,
) -> None:
    """Exercise every branch of load_model_catalog, SettingsModal models tab, and settings sync."""
    transport = _CatalogTransport(
        providers_result={
            "providers": [
                "non-dict-ignored",
                {"id": "", "name": "empty-route"},
                {"id": "broken", "name": "Broken"},
                {"id": "pollinations", "name": "Pollinations"},
                {"id": "openrouter", "name": "OpenRouter"},
            ]
        },
        models_by_provider={
            "pollinations": {
                "models": [
                    "not-a-dict",
                    {
                        "id": "openai-fast",
                        "name": "Pollinations: openai-fast",
                        "description": "Fast tier",
                        "badge": {"text": "Free", "tone": "success"},
                    },
                ]
            },
            "openrouter": {
                "models": [
                    {"id": "m1", "name": "Model 1", "badge": "Free"},
                    {"id": "m2", "name": "Model 2"},
                    {"id": "m3", "name": "Model 3"},
                ]
            },
        },
        fail_models_for={"broken"},
    )
    await catalog_gui.open("/catalog-probe")
    with catalog_gui:
        ctrl = ShellController(
            HostContract(transport),
            Principal("owner", "cat"),
            session_id="s-cat",
            projector=EventProjector(),
        )
        loaded = await ctrl.load_model_catalog()
        assert len(loaded) == 4
        assert loaded[0].badge == "Free"
        assert loaded[1].badge == "Free"
        assert ctrl.state.current_model == "openai-fast"
        assert ctrl.settings.default_model == "openai-fast"

        # SettingsModal with populated catalog (including >2 models preview & matching/fallback default)
        modal = SettingsModal(
            ctrl.settings,
            available_models=loaded,
            on_apply=ctrl.apply_settings,
        )
        modal.set_section("models")
        # Trigger default_model change callback via select
        selects = [
            el for el in modal.descendants() if el.__class__.__name__ == "Select"
        ]
        assert selects
        selects[0].set_value("m1")
        assert ctrl.state.current_model == "m1"

        # Fallback when saved default_model is not in catalog
        modal_fb = SettingsModal(
            UiSettingsState(default_model="missing-id"),
            available_models=loaded,
        )
        modal_fb.set_section("models")

        # Non-dict models / providers and failure branches
        ctrl_non_dict = ShellController(
            HostContract(
                _CatalogTransport(
                    providers_result="not-a-dict",
                )
            ),
            Principal("owner", "nd"),
            session_id="s-nd",
            projector=EventProjector(),
        )
        assert await ctrl_non_dict.load_model_catalog() == []

        ctrl_non_dict_models = ShellController(
            HostContract(
                _CatalogTransport(
                    providers_result={"providers": [{"id": "p1"}]},
                    models_by_provider={"p1": "not-a-dict"},
                )
            ),
            Principal("owner", "ndm"),
            session_id="s-ndm",
            projector=EventProjector(),
        )
        assert await ctrl_non_dict_models.load_model_catalog() == []

        ctrl_fail = ShellController(
            HostContract(_CatalogTransport(fail_providers=True)),
            Principal("owner", "fail"),
            session_id="s-fail",
            projector=EventProjector(),
        )
        assert await ctrl_fail.load_model_catalog() == []

        # _handle_mode_change must preserve other settings (e.g. default_model & theme_mode)
        ctrl.apply_settings(
            UiSettingsState(
                theme_mode="light",
                default_model="m2",
                reasoning_effort="high",
            )
        )
        ctrl._handle_mode_change("compact")
        assert ctrl.settings.work_details_mode == "compact"
        assert ctrl.settings.theme_mode == "light"
        assert ctrl.settings.default_model == "m2"
        assert ctrl.state.reasoning_effort == "high"

        # SettingsModal with empty catalog shows honest empty state
        empty_modal = SettingsModal(UiSettingsState(), available_models=[])
        empty_modal.set_section("models")
        labels = [
            el.text
            for el in empty_modal.descendants()
            if el.__class__.__name__ == "Label"
        ]
        assert "No model providers configured" in labels

        # MthModelOption fallback when provider_name is empty
        opt_only = SettingsModal(
            UiSettingsState(default_model="solo"),
            available_models=[MthModelOption(provider="custom", id="solo")],
        )
        opt_only.set_section("models")


async def test_phase_b_events_shortcuts_inline_views_and_shell_actions(
    catalog_gui: User,
) -> None:
    """Exercise rich event projection, ShortcutsRegistry dispatch, inline view upgrades, and ShellController actions."""
    import asyncio
    from types import SimpleNamespace

    from nicegui_ai.mth.state import MthGoalState

    from magiplace.events import SessionEventFeed, project_event
    from magiplace.inline_views import (
        liveshare_create_action,
        liveshare_remove_action,
        open_create_share_dialog,
    )
    from magiplace.liveshare import OwnerSharesModel
    from magiplace.shortcuts_modal import ShortcutsModal, ShortcutsRegistry

    # 1. Rich event projections (approval, question, plan, usage)
    ev_approval = project_event(
        SimpleNamespace(
            type="approval/asked",
            payload={
                "id": "r-1",
                "toolName": "bash",
                "callId": "c1",
                "reason": "run",
            },
            seq=1,
        )
    )
    assert ev_approval[0].kind == "approval-request"
    ev_decided = project_event(
        SimpleNamespace(
            type="approval/decided", payload={"id": "r-1", "outcome": "rejected"}, seq=2
        )
    )
    assert ev_decided[0].kind == "approval-decided"
    ev_question = project_event(
        SimpleNamespace(
            type="user/question",
            payload={
                "callId": "ask-1",
                "questions": [{"id": "q1", "question": "Proceed?"}],
            },
            seq=3,
        )
    )
    assert ev_question[0].kind == "user-question"
    ev_plan = project_event(
        SimpleNamespace(
            type="user/question",
            payload={
                "callId": "ask-2",
                "questions": [
                    {
                        "id": "plan-review",
                        "header": "P",
                        "detail": "S",
                        "intent": {"kind": "plan-review"},
                    }
                ],
            },
            seq=4,
        )
    )
    assert ev_plan[0].kind == "plan-review"
    ev_file = project_event(
        SimpleNamespace(
            type="file/changed",
            payload={"path": "a.py", "added": 2, "removed": 1, "diff": "+x"},
            seq=4,
        )
    )
    # file/changed has no live magimoire emitter (the host emits workspace/changes),
    # so it falls through to the raw fallback rather than a dedicated projection.
    assert ev_file[0].kind == "raw"
    ev_usage = project_event(
        SimpleNamespace(
            type="assistant/message",
            payload={
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "done"}],
                },
                "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
            },
            seq=5,
        )
    )
    assert [ev.kind for ev in ev_usage] == ["text-delta", "usage"]
    assert ev_usage[1].payload == {
        "inputTokens": 10,
        "outputTokens": 5,
        "totalTokens": 15,
    }

    # 2. ShortcutsRegistry alt + Escape + on_change modal callback
    reg = ShortcutsRegistry()
    reg.set_binding("toggle-sidebar", "Alt+B")
    assert reg.resolve_action("b", alt=True) == "toggle-sidebar"
    assert reg.resolve_action("Escape") == "abort-turn"

    class _FullTransport:
        def __init__(self, *, fail_on: set[str] | None = None) -> None:
            self.fail_on = fail_on or set()
            self.calls: list[tuple[str, Any]] = []

        async def call(self, method: str, params: object) -> Any:
            self.calls.append((method, params))
            if method in self.fail_on:
                raise RuntimeError(f"boom:{method}")
            if method == "workspace/changes":
                return {
                    "changes": [
                        "ignore-non-dict",
                        {
                            "kind": "present",
                            "absolutePath": "a.py",
                            "version": 1,
                            "seq": 1,
                        },
                        {"kind": "absent", "absolutePath": "b.py", "seq": 2},
                    ]
                }
            if method == "liveshare/shares/create":
                return {"shareId": "sh-99"}
            if method == "liveshare/shares/remove":
                return {"removed": True}
            if method == "liveshare/shares/list":
                return {"shares": []}
            return {"ok": True}

    transport = _FullTransport()
    contract = HostContract(transport)
    principal = Principal("owner", "pb")
    feed = SessionEventFeed(contract, principal, "s-1")
    feed.since_seq = 5
    feed.seen.add(4)

    await catalog_gui.open("/catalog-probe")
    with catalog_gui:
        changed: list[int] = []
        s_modal = ShortcutsModal(
            reg, on_change=lambda r: changed.append(r.override_count())
        )
        s_modal._restore_one("toggle-sidebar")
        assert changed == [0]

        ctrl = ShellController(
            contract,
            principal,
            session_id="s-1",
            projector=EventProjector(),
            event_feed=feed,
        )
        ctrl.select_session("s-2")
        assert feed.session_id == "s-2"
        assert feed.since_seq == 0

        ctrl.abort_turn()
        ctrl.toggle_plan_mode(True)
        assert ctrl.state.plan_mode is True
        ctrl.submit_feedback("t-1", "like")
        ctrl.update_goal(MthGoalState(objective="Ship", active=True))
        ctrl.handle_approval_decision("c-1", "allow")
        ctrl._pending_questions["q1"] = {"callId": "ask-1"}
        ctrl.handle_question_answer(
            {"questionId": "q1", "selected": ["Yes"], "custom": "go"}
        )
        ctrl._pending_questions["q2"] = {"callId": "ask-2"}
        ctrl.handle_question_answer({"questionId": "q2", "skipped": True})

        # interrupt_terminal with None, success, and failure
        ctrl.interrupt_terminal()
        ctrl.terminal_id = "term-1"
        ctrl.interrupt_terminal()

        # refresh_changes success + non-dict + error
        ctrl.refresh_changes()

        # All keyboard shortcuts dispatched via live ShortcutsRegistry
        assert ctrl.handle_key("k", ctrl=True) is True
        assert ctrl.handle_key("f", ctrl=True, shift=True) is True
        assert ctrl.handle_key("p", ctrl=True) is True
        assert ctrl.handle_key("`", ctrl=True) is True
        assert ctrl.handle_key("Escape") is False
        ctrl.app.composer.set_running(True)
        assert ctrl.handle_key("Escape") is True

        # Automations page without a mounted schedule shows the honest state.
        ctrl.navigate("automations")

        # Exercise _install_and_refresh button inside Plugins inline view
        ctrl.navigate("plugins")
        for btn in list(catalog_gui.find(ui.button).elements):
            if btn.text == "Install":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break

        # Liveshare dialog + on_done callbacks
        done_flags: list[str] = []
        shares_model = OwnerSharesModel(transport)
        open_create_share_dialog(
            shares_model,
            principal,
            default_session_id="s-2",
            on_done=lambda: done_flags.append("created"),
        )
        for btn in list(catalog_gui.find(ui.button).elements):
            if btn.text == "Publish Share":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
        liveshare_create_action(
            shares_model, principal, on_done=lambda: done_flags.append("c2")
        )
        liveshare_remove_action(
            shares_model, principal, "sh-99", on_done=lambda: done_flags.append("r1")
        )

        # Error branches for interrupt_terminal, refresh_changes, _persist_setting, non-dict workspace/changes
        ctrl_err = ShellController(
            HostContract(
                _FullTransport(
                    fail_on={"terminal/write", "workspace/changes", "settings/set"}
                )
            ),
            principal,
            session_id="s-err",
            projector=EventProjector(),
        )
        ctrl_err.terminal_id = "term-err"
        ctrl_err.interrupt_terminal()
        ctrl_err.refresh_changes()
        ctrl_err._persist_setting("k", "v")

        class _NonDictChanges:
            async def call(self, _method: str, _params: object) -> Any:
                return "not-a-dict"

        ctrl_nd = ShellController(
            HostContract(_NonDictChanges()),  # type: ignore[arg-type]
            principal,
            session_id="s-nd2",
            projector=EventProjector(),
        )
        ctrl_nd.refresh_changes()

    await asyncio.sleep(0.5)
    assert "created" in done_flags
    assert "r1" in done_flags


async def test_default_contract_flush_in_running_loop_and_pending_loader_branches(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """default_contract inside an active loop reconciles llm-conduit after flush without double registration."""
    from magiplace import cli
    from magiplace.contract import InProcessTransport

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "magimoire"))
    contract = cli.default_contract("web", storage_dir=Path(tmp_path / "sessions"))
    assert isinstance(contract.transport, InProcessTransport)
    ctx = contract.transport.context
    assert ctx is not None
    await ctx.flush()
    await asyncio.sleep(0)
    providers = ctx.llm.list_providers()
    assert any(p["id"] == "kilo-gateway" for p in providers)
    assert all(p["id"] != "pollinations" for p in providers)
    loader = ctx.get("loader", None, strict=False)
    conduit = next(e for e in loader.entries() if e.id == "llm-conduit")
    assert conduit.fiber.error is None

    # Exercise fallback when flush settles without an llm-conduit entry (standalone bundle).
    scheduled: list[Any] = []

    class _EmptyLoader:
        def entries(self) -> list[Any]:
            return []

    class _PendingStandaloneCtx(_FakeContext):
        def get(self, key: str, default: Any = None, *, strict: bool = True) -> Any:
            del key, default, strict
            return _EmptyLoader()

        async def flush(self) -> None:
            return None

        def _schedule_task(self, coroutine: Any) -> None:
            scheduled.append(coroutine)

    standalone_ctx = _PendingStandaloneCtx()
    mount_configured_providers(standalone_ctx)
    assert len(scheduled) == 1
    await scheduled.pop()
    assert len(standalone_ctx.uses) == 2

    # Exercise synchronous fallback when flush-capable loader has no running loop.
    sync_ctx = _PendingStandaloneCtx()
    orig_get_loop = __import__("asyncio").get_running_loop
    monkeypatch.setattr(
        "magiplace.providers.asyncio.get_running_loop",
        lambda: (_ for _ in ()).throw(RuntimeError("no loop")),
    )
    mount_configured_providers(sync_ctx)
    assert len(sync_ctx.uses) == 2
    monkeypatch.setattr("magiplace.providers.asyncio.get_running_loop", orig_get_loop)


def _free_of(option: MthModelOption) -> bool:
    return bool(getattr(option, "free", False))


async def test_load_model_catalog_maps_reasoning_and_free(
    catalog_gui: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reasoning efforts and free flags pass through; anonymous kilo-gateway is free-only."""
    monkeypatch.delenv("KILO_API_KEY", raising=False)
    transport = _CatalogTransport(
        providers_result={
            "providers": [
                {"id": "kilo-gateway", "name": "Kilo Gateway"},
                {"id": "openrouter", "name": "OpenRouter"},
            ]
        },
        models_by_provider={
            "kilo-gateway": {
                "models": [
                    {
                        "id": "kg-free",
                        "name": "KG Free",
                        "free": True,
                        "reasoning": {
                            "efforts": [
                                {"id": "low"},
                                {"id": "high"},
                                {"name": "no-id"},
                                "medium",
                                "",
                                42,
                            ]
                        },
                    },
                    {"id": "kg-paid", "name": "KG Paid"},
                ]
            },
            "openrouter": {
                "models": [
                    {
                        "id": "or-free",
                        "free": True,
                        "reasoning": ["high", {"id": "low"}, 7],
                    },
                    {"id": "or-paid"},
                    {"id": "or-junk", "reasoning": "junk"},
                    {"id": "or-bad-efforts", "reasoning": {"efforts": "junk"}},
                ]
            },
        },
        credentials_result={"credentials": {"KILO_API_KEY": {"configured": False}}},
    )
    await catalog_gui.open("/catalog-probe")
    with catalog_gui:
        ctrl = ShellController(
            HostContract(transport),
            Principal("owner", "kg"),
            session_id="s-kg",
            projector=EventProjector(),
        )
        loaded = await ctrl.load_model_catalog()

    by_id = {option.id: option for option in loaded}
    # Anonymous kilo-gateway lists free models only; other providers unaffected.
    assert "kg-free" in by_id
    assert "kg-paid" not in by_id
    assert set(by_id) == {"kg-free", "or-free", "or-paid", "or-junk", "or-bad-efforts"}
    assert by_id["kg-free"].reasoning_efforts == ("low", "high", "medium")
    assert _free_of(by_id["kg-free"]) is True
    assert by_id["or-free"].reasoning_efforts == ("high", "low")
    assert _free_of(by_id["or-free"]) is True
    assert by_id["or-paid"].reasoning_efforts == ()
    assert _free_of(by_id["or-paid"]) is False
    assert by_id["or-junk"].reasoning_efforts == ()
    assert by_id["or-bad-efforts"].reasoning_efforts == ()
    describe_params = transport.params_for("credentials/describe")
    assert len(describe_params) == 1
    assert describe_params[0]["refs"] == ["KILO_API_KEY"]


async def test_load_model_catalog_kilo_gateway_with_env_credential_lists_all(
    catalog_gui: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A KILO_API_KEY in env lists every kilo-gateway model without a describe call."""
    monkeypatch.setenv("KILO_API_KEY", "kilo-test-key")
    transport = _CatalogTransport(
        providers_result={
            "providers": [{"id": "kilo-gateway", "name": "Kilo Gateway"}]
        },
        models_by_provider={
            "kilo-gateway": {
                "models": [
                    {"id": "kg-free", "free": True},
                    {"id": "kg-paid"},
                ]
            }
        },
        credentials_result={"credentials": {"KILO_API_KEY": {"configured": False}}},
    )
    await catalog_gui.open("/catalog-probe")
    with catalog_gui:
        ctrl = ShellController(
            HostContract(transport),
            Principal("owner", "kg-env"),
            session_id="s-kg-env",
            projector=EventProjector(),
        )
        loaded = await ctrl.load_model_catalog()

    assert {option.id for option in loaded} == {"kg-free", "kg-paid"}
    assert transport.params_for("credentials/describe") == []


async def test_load_model_catalog_kilo_gateway_with_stored_credential_lists_all(
    catalog_gui: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stored KILO_API_KEY (describe configured) lists every kilo-gateway model."""
    monkeypatch.delenv("KILO_API_KEY", raising=False)
    transport = _CatalogTransport(
        providers_result={
            "providers": [{"id": "kilo-gateway", "name": "Kilo Gateway"}]
        },
        models_by_provider={
            "kilo-gateway": {
                "models": [
                    {"id": "kg-free", "free": True},
                    {"id": "kg-paid"},
                ]
            }
        },
        credentials_result={"credentials": {"KILO_API_KEY": {"configured": True}}},
    )
    await catalog_gui.open("/catalog-probe")
    with catalog_gui:
        ctrl = ShellController(
            HostContract(transport),
            Principal("owner", "kg-stored"),
            session_id="s-kg-stored",
            projector=EventProjector(),
        )
        loaded = await ctrl.load_model_catalog()

    assert {option.id for option in loaded} == {"kg-free", "kg-paid"}


async def test_load_model_catalog_kilo_gateway_unreadable_credential_is_free_only(
    catalog_gui: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Describe failure or junk payloads fail closed to the free-only picker."""
    monkeypatch.delenv("KILO_API_KEY", raising=False)
    variants: list[_CatalogTransport] = [
        _CatalogTransport(fail_credentials=True),
        _CatalogTransport(credentials_result="junk"),
        _CatalogTransport(credentials_result={"credentials": "junk"}),
        _CatalogTransport(credentials_result={"credentials": {"KILO_API_KEY": "junk"}}),
    ]
    providers_result = {"providers": [{"id": "kilo-gateway", "name": "Kilo Gateway"}]}
    models_by_provider = {
        "kilo-gateway": {"models": [{"id": "kg-free", "free": True}, {"id": "kg-paid"}]}
    }
    await catalog_gui.open("/catalog-probe")
    for index, transport in enumerate(variants):
        transport.providers_result = providers_result
        transport.models_by_provider = models_by_provider
        with catalog_gui:
            ctrl = ShellController(
                HostContract(transport),
                Principal("owner", f"kg-junk-{index}"),
                session_id=f"s-kg-junk-{index}",
                projector=EventProjector(),
            )
            loaded = await ctrl.load_model_catalog()
        assert {option.id for option in loaded} == {"kg-free"}


def _prompt_params(transport: _CatalogTransport) -> list[dict[str, Any]]:
    # The contract maps session.prompt to the underscore transport form.
    return [
        {k: v for k, v in params.items() if k != "principal"}
        for params in transport.params_for("session/prompt")
    ]


async def test_send_prompt_effort_and_preset_gating(
    catalog_gui: User,
) -> None:
    """Effort rides only for models declaring it; preset rides only fresh/pending."""
    await catalog_gui.open("/catalog-probe")

    async def _send(configure: Any) -> dict[str, Any]:
        transport = _CatalogTransport(providers_result={"providers": []})
        with catalog_gui:
            ctrl = ShellController(
                HostContract(transport),
                Principal("owner", "send"),
                session_id="s-send",
                projector=EventProjector(),
            )
            configure(ctrl)
            ctrl.send_prompt("hello")
        await asyncio.wait_for(transport.prompt_received.wait(), timeout=5)
        prompts = _prompt_params(transport)
        assert len(prompts) == 1
        return prompts[0]

    def _no_effort_model(ctrl: ShellController) -> None:
        ctrl.state.available_models = [
            MthModelOption(provider="kilo-gateway", id="kg-free")
        ]
        ctrl.state.current_model = "kg-free"
        ctrl.state.reasoning_effort = "high"

    prompt = await _send(_no_effort_model)
    assert prompt["provider"] == "kilo-gateway"
    assert "effort" not in prompt

    def _effort_model(ctrl: ShellController) -> None:
        ctrl.state.available_models = [
            MthModelOption(
                provider="kilo-gateway",
                id="kg-free",
                reasoning_efforts=("low", "high"),
            )
        ]
        ctrl.state.current_model = "kg-free"
        ctrl.state.reasoning_effort = "high"

    prompt = await _send(_effort_model)
    assert prompt["effort"] == "high"

    def _unknown_model(ctrl: ShellController) -> None:
        ctrl.state.available_models = []
        ctrl.state.current_model = "unknown-model"
        ctrl.state.reasoning_effort = "high"

    prompt = await _send(_unknown_model)
    assert "effort" not in prompt
    assert "provider" not in prompt

    def _started_preset(ctrl: ShellController) -> None:
        ctrl.state.agent_preset = "minimal"

    prompt = await _send(_started_preset)
    assert "preset" not in prompt

    def _fresh_preset(ctrl: ShellController) -> None:
        ctrl.state.agent_preset = "minimal"
        ctrl._fresh_sessions.add(ctrl.session_id)

    prompt = await _send(_fresh_preset)
    assert prompt["preset"] == "minimal"

    def _pending_preset(ctrl: ShellController) -> None:
        ctrl._pending_options[ctrl.session_id] = {"preset": "minimal"}

    prompt = await _send(_pending_preset)
    assert prompt["preset"] == "minimal"
