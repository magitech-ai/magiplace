"""Tests for provider mounting, model catalog loading, and Settings Models view."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User
from nicegui_ai.mth.state import MthModelOption

from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector
from magitech_ui.providers import mount_configured_providers
from magitech_ui.settings_modal import SettingsModal, UiSettingsState
from magitech_ui.shell_controller import ShellController


class _FakeContext:
    """Minimal Animas context stub capturing ctx.use() registrations."""

    def __init__(self) -> None:
        self.uses: list[tuple[Any, Any]] = []

    def use(self, fn: Any, config: Any = None) -> None:
        self.uses.append((fn, config))


def test_mount_configured_providers_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mount anonymous always; mount keyed, CLI, and pi-ai routes only when configured."""
    for var in (
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "XAI_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("magitech_ui.providers.shutil.which", lambda _bin: None)

    ctx_min = _FakeContext()
    mounted_min = mount_configured_providers(ctx_min)
    assert mounted_min == ["pollinations"]
    assert len(ctx_min.uses) == 1

    monkeypatch.setenv("OPENROUTER_API_KEY", "or-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ant-secret")
    monkeypatch.setattr(
        "magitech_ui.providers.shutil.which", lambda _bin: "/usr/bin/kilo"
    )

    ctx_all = _FakeContext()
    mounted_all = mount_configured_providers(ctx_all)
    assert mounted_all == ["pollinations", "openrouter", "kilo", "anthropic"]
    assert len(ctx_all.uses) == 2
    assert ctx_all.uses[0][1] == {
        "providers": {
            "pollinations": {},
            "openrouter": {"apiKeyEnv": "OPENROUTER_API_KEY"},
            "anthropic": {"apiKeyEnv": "ANTHROPIC_API_KEY"},
        }
    }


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
    ):
        monkeypatch.delenv(var, raising=False)

    updates: list[dict[str, Any]] = []
    scheduled: list[Any] = []

    class _Fiber:
        async def update(self, config: dict[str, Any]) -> None:
            updates.append(config)

    class _Loader:
        def entries(self) -> list[Any]:
            return [type("Entry", (), {"id": "llm-pi-ai", "fiber": _Fiber()})()]

    class _Context(_FakeContext):
        def get(self, key: str, default: Any = None, *, strict: bool = True) -> Any:
            del key, default, strict
            return _Loader()

        def _schedule_task(self, coroutine: Any) -> None:
            scheduled.append(coroutine)

    monkeypatch.setattr("magitech_ui.providers.shutil.which", lambda _bin: None)
    ctx = _Context()
    assert mount_configured_providers(ctx) == ["pollinations"]
    assert len(scheduled) == 1
    await scheduled.pop()
    assert updates == [{"providers": {"pollinations": {}}}]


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
    ) -> None:
        self.providers_result = providers_result
        self.models_by_provider = models_by_provider or {}
        self.fail_providers = fail_providers
        self.fail_models_for = fail_models_for or set()

    async def call(self, method: str, params: object) -> Any:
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
        return {"ok": True}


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

    from magitech_ui.events import SessionEventFeed, project_event
    from magitech_ui.inline_views import (
        liveshare_create_action,
        liveshare_remove_action,
        open_create_share_dialog,
        render_automations_view,
    )
    from magitech_ui.liveshare import OwnerSharesModel
    from magitech_ui.shortcuts_modal import ShortcutsModal, ShortcutsRegistry

    # 1. Rich event projections (approval, question, plan, file-changed, usage)
    ev_approval = project_event(
        SimpleNamespace(
            type="approval/request",
            payload={
                "callId": "c1",
                "name": "bash",
                "reason": "run",
                "command": "ls",
                "digest": "sha256:abc",
            },
            seq=1,
        )
    )
    assert ev_approval[0].kind == "approval-request"
    ev_question = project_event(
        SimpleNamespace(
            type="question/ask",
            payload={"questionId": "q1", "question": "Proceed?", "options": ["Yes"]},
            seq=2,
        )
    )
    assert ev_question[0].kind == "user-question"
    ev_plan = project_event(
        SimpleNamespace(
            type="plan/review", payload={"title": "P", "summary": "S"}, seq=3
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
    assert ev_file[0].kind == "file-changed"
    ev_usage = project_event(
        SimpleNamespace(
            type="turn/usage",
            payload={"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
            seq=5,
        )
    )
    assert ev_usage[0].kind == "usage"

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
                        {"path": "a.py", "added": 3, "removed": 1, "diff": "+line"},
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
        ctrl.handle_question_answer({"selected": ["Yes"], "custom": "go"})
        ctrl.handle_question_answer({"skipped": True})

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

        # Automations: create, edit existing, persist, run with & without prompt
        persisted: list[list[dict[str, Any]]] = []
        ran: list[dict[str, Any]] = []
        tasks: list[dict[str, Any]] = [
            {
                "id": "a1",
                "title": "Sweep",
                "prompt": "Run pytest",
                "schedule": "0 9 * * *",
                "workspace": ".",
                "timezone": "UTC",
                "enabled": True,
            }
        ]
        auto_ops = render_automations_view(
            ui.column(),
            tasks,
            on_run_task=lambda t: ran.append(t),
            on_persist=lambda items: persisted.append(items),
        )
        auto_ops["open_new_task"](tasks[0])
        for btn in list(catalog_gui.find(ui.button).elements):
            if btn.text == "Save task":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
        auto_ops["toggle_task"]("a1", False)
        assert persisted

        # Exercise ShellController._run_automation (with & without prompt)
        ctrl.automations = [
            {
                "id": "t1",
                "title": "WithPrompt",
                "prompt": "Check CI",
                "schedule": "0 * * * *",
                "workspace": ".",
                "enabled": True,
            },
            {
                "id": "t2",
                "title": "NoPrompt",
                "prompt": "",
                "schedule": "0 * * * *",
                "workspace": ".",
                "enabled": True,
            },
        ]
        ctrl.navigate("automations")
        for btn in list(catalog_gui.find(ui.button).elements):
            if btn.text == "Run now":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)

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
                    fail_on={"terminal/write", "workspace/changes", "settings_set"}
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

    await asyncio.sleep(0.15)
    assert "created" in done_flags
    assert "r1" in done_flags
