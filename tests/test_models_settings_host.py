"""Comprehensive tests for DSH-parity Settings -> Models provider/model config."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest
from nicegui import app, background_tasks, ui
from nicegui.testing import User

from magiplace import cli
from magiplace.contract import HostContract, HostError, InProcessTransport, Principal
from magiplace.events import EventProjector
from magiplace.models_settings import (
    CONFLICT_MESSAGE,
    CredentialStatus,
    EditorDraft,
    ModelPickerState,
    ModelsHostOperations,
    ModelsSectionView,
    ModelsSnapshot,
    ProviderRow,
    _adopt_candidate,
    _effective_key_meta,
    _lookup_cred_status,
    _parse_row_capacity,
    _stored_clear_ref,
    build_provider_profile,
    derive_key_ref,
    extract_error_message,
    format_capacity,
    is_conflict_error,
    is_http_url,
    normalize_model_rows,
    open_model_picker_dialog,
    parse_capacity,
    protocol_label,
    protocol_needs_key,
    provider_target_label,
    validate_api_key,
    validate_model_rows,
    validate_route_id,
)
from magiplace.settings_modal import SettingsModal, UiSettingsState
from magiplace.shell_controller import ShellController

if not app.config.has_run_config:
    app.config.add_run_config(
        reload=False,
        title="models-probe",
        viewport="width=device-width",
        favicon=None,
        dark=True,
        language=None,
        binding_refresh_interval=0.1,
        reconnect_timeout=3.0,
        message_history_length=100,
        tailwind=True,
        unocss="mini",
        prod_js=True,
        show_welcome_message=False,
        markdown=False,
    )


@pytest.fixture
async def models_gui() -> AsyncIterator[User]:
    """Provide an isolated NiceGUI User session for Settings -> Models tests."""

    @ui.page("/models-probe")
    def _probe_page() -> None:
        ui.label("models-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _elements_of(root: Any, type_name: str) -> list[Any]:
    return [el for el in root.descendants() if el.__class__.__name__ == type_name]


def _all_buttons(root: Any | None = None, user: User | None = None) -> list[Any]:
    if root is not None:
        return _elements_of(root, "Button")
    assert user is not None
    return list(user.find(ui.button).elements)


def _find_button(
    root: Any | None = None,
    *,
    text: str | None = None,
    aria_label: str | None = None,
    icon: str | None = None,
    user: User | None = None,
) -> Any:
    for btn in _all_buttons(root=root, user=user):
        if text is not None and btn.text == text:
            return btn
        props = getattr(btn, "_props", {})
        if aria_label is not None and props.get("aria-label") == aria_label:
            return btn
        if icon is not None and props.get("icon") == icon:
            return btn
    raise AssertionError(
        f"Button not found: text={text!r} aria_label={aria_label!r} icon={icon!r}"
    )


def _find_input(
    root: Any, *, aria_label: str | None = None, placeholder: str | None = None
) -> Any:
    for el in _elements_of(root, "Input"):
        props = getattr(el, "_props", {})
        if aria_label is not None and props.get("aria-label") == aria_label:
            return el
        if placeholder is not None and props.get("placeholder") == placeholder:
            return el
    raise AssertionError(
        f"Input not found: aria_label={aria_label!r} placeholder={placeholder!r}"
    )


def _find_select(root: Any, *, aria_label: str) -> Any:
    for el in _elements_of(root, "Select"):
        props = getattr(el, "_props", {})
        if props.get("aria-label") == aria_label:
            return el
    raise AssertionError(f"Select not found: aria_label={aria_label!r}")


def _find_labels(root: Any) -> list[str]:
    return [str(el.text) for el in _elements_of(root, "Label")]


async def _fire_click(btn: Any) -> None:
    before = set(background_tasks.running_tasks)
    for listener in list(btn._event_listeners.values()):
        res = listener.handler(None)
        if inspect.isawaitable(res):
            await res
    for _ in range(5):
        pending = [
            t
            for t in background_tasks.running_tasks
            if t not in before and not t.done()
        ]
        if not pending:
            break
        await asyncio.gather(*pending, return_exceptions=True)
    await asyncio.sleep(0)


def _fire_value_change(el: Any, value: Any) -> None:
    el.set_value(value)


class _ModelsTransport:
    """Controllable in-process transport stub for Settings -> Models RPC tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.providers_result: Any = {"providers": []}
        self.dir_result: Any = {
            "providers": [],
            "configured": {},
            "revision": 0,
            "protocols": [
                "openai-completions",
                "anthropic-messages",
                "google-generative-ai",
            ],
            "writable": True,
        }
        self.credentials: dict[str, dict[str, Any]] = {}
        self.models_by_provider: dict[str, Any] = {}
        self.discovered: list[dict[str, Any]] | Any = []
        self.fail_on: dict[str, Exception] = {}
        self.fail_unset: Exception | None = None
        self.fail_set: Exception | None = None
        self.configure_response: Any = None
        self.describe_override: Any = None

    async def call(self, method: str, params: object) -> Any:
        payload = dict(params) if isinstance(params, Mapping) else {}
        self.calls.append((method, payload))
        if method in self.fail_on:
            raise self.fail_on[method]

        if method == "llm/providers/list":
            return self.providers_result
        if method == "llm/models/list":
            return self.models_by_provider.get(
                str(payload.get("provider", "")), {"models": []}
            )
        if method == "llm/configurable-providers/list":
            return self.dir_result
        if method == "credentials/describe":
            if self.describe_override is not None:
                return self.describe_override
            out: dict[str, Any] = {}
            for ref in payload.get("refs", []):
                if ref in self.credentials:
                    out[ref] = self.credentials[ref]
            return {"credentials": out}
        if method == "credentials/set":
            if self.fail_set is not None:
                raise self.fail_set
            ref = str(payload["ref"])
            val = str(payload["value"])
            self.credentials[ref] = {
                "configured": True,
                "source": "stored",
                "writable": True,
                "masked": f"{val[:2]}...{val[-2:]}" if len(val) > 4 else "***",
            }
            return {"ref": ref, "credential": self.credentials[ref]}
        if method == "credentials/unset":
            if self.fail_unset is not None:
                raise self.fail_unset
            ref = str(payload["ref"])
            self.credentials.pop(ref, None)
            return {"ref": ref, "credential": {"configured": False, "writable": True}}
        if method == "llm/providers/configure":
            if self.configure_response is not None:
                return self.configure_response
            if isinstance(self.dir_result, dict):
                self.dir_result["revision"] = (
                    int(self.dir_result.get("revision", 0)) + 1
                )
                configured = self.dir_result.setdefault("configured", {})
                configured[payload["provider"]] = {
                    k: v
                    for k, v in payload.items()
                    if k
                    not in ("principal", "provider", "expectedRevision", "createOnly")
                }
                return {
                    "provider": payload["provider"],
                    "configured": True,
                    "revision": self.dir_result["revision"],
                    "providers": self.providers_result.get("providers", [])
                    if isinstance(self.providers_result, Mapping)
                    else [],
                }
            return {"ok": True}
        if method == "llm/providers/remove":
            if isinstance(self.dir_result, dict):
                configured = self.dir_result.get("configured", {})
                removed = configured.pop(payload["provider"], None) is not None
                if removed:
                    self.dir_result["revision"] = (
                        int(self.dir_result.get("revision", 0)) + 1
                    )
                return {"removed": removed, "revision": self.dir_result["revision"]}
            return {"removed": True}
        if method == "llm/discover-models":
            return (
                {"models": self.discovered}
                if isinstance(self.discovered, list)
                else self.discovered
            )
        return {"ok": True}


# ---------------------------------------------------------------------------
# Pure helpers & data models
# ---------------------------------------------------------------------------


def test_pure_validation_formatting_and_profile_builders() -> None:
    assert derive_key_ref("openai") == "OPENAI_API_KEY"
    assert derive_key_ref("acme-gw") == "ACME_GW_API_KEY"
    assert protocol_label("openai-completions") == "OpenAI Chat Completions"
    assert protocol_label("unknown-proto") == "unknown-proto"
    assert protocol_needs_key("google-generative-ai") is True
    assert protocol_needs_key("openai-completions") is False
    assert protocol_needs_key(None) is False

    assert is_http_url("https://api.example.com/v1") is True
    assert is_http_url("http://localhost:11434") is True
    assert is_http_url("ftp://example.com") is False
    assert is_http_url("/relative/path") is False
    assert is_http_url("") is False

    assert validate_route_id("", {"openai"}) is None
    assert "Start with a lowercase letter" in str(validate_route_id("Acme", set()))
    assert validate_route_id("openai", {"openai"}) == "A provider already uses this ID."
    assert validate_route_id("acme-gw-2", {"openai"}) is None

    assert validate_api_key("") is None
    assert "leave the field empty" in str(validate_api_key("   "))
    assert "not in a valid format" in str(validate_api_key("OPENAI_API_KEY=sk-123"))
    assert "not in a valid format" in str(validate_api_key('"sk-123"'))
    assert "not in a valid format" in str(validate_api_key("'sk-123'"))
    assert "not in a valid format" in str(validate_api_key("`sk-123`"))
    assert "not in a valid format" in str(validate_api_key("sk 123"))
    assert validate_api_key("a") is None
    assert validate_api_key('"unclosed') is None
    assert validate_api_key("sk-live_123") is None

    assert parse_capacity("  ") is None
    assert parse_capacity("131072") == 131072
    assert parse_capacity("1.5K") == 1500
    assert parse_capacity("2m") == 2_000_000
    with pytest.raises(ValueError, match="optionally suffixed K or M"):
        parse_capacity("abc")
    with pytest.raises(ValueError, match="positive count"):
        parse_capacity("0")
    with pytest.raises(ValueError, match="positive count"):
        parse_capacity("0.0001")

    assert format_capacity(0) == "0"
    assert format_capacity(-5) == "-5"
    assert format_capacity(1_000_000) == "1M"
    assert format_capacity(128_000) == "128K"
    assert format_capacity(4096) == "4096"

    from magiplace.models_settings import _capacity_display

    assert _capacity_display(64_000) == "64K"
    assert _capacity_display(True) == ""
    assert _capacity_display("128K") == "128K"
    assert _capacity_display(None) == ""

    assert _parse_row_capacity(None) is None
    assert _parse_row_capacity("") is None
    assert _parse_row_capacity(8192) == 8192
    assert _parse_row_capacity("32K") == 32000
    with pytest.raises(ValueError, match="must be positive"):
        _parse_row_capacity(0)
    with pytest.raises(ValueError, match="invalid capacity type"):
        _parse_row_capacity(True)

    assert validate_model_rows([{"id": ""}]) == "Model 1: Model ID is required."
    assert validate_model_rows([{"id": 123}]) == "Model 1: Model ID is required."
    assert (
        validate_model_rows([{"id": "m1"}, {"id": "m1"}])
        == "Model 2: Model ID must be unique."
    )
    assert "Context window must be" in str(
        validate_model_rows([{"id": "m1", "contextWindow": "bad"}])
    )
    assert "Max output tokens must be" in str(
        validate_model_rows([{"id": "m1", "maxTokens": "0"}])
    )
    assert (
        validate_model_rows([{"id": "m1", "contextWindow": "128K", "maxTokens": 8192}])
        is None
    )

    normalized = normalize_model_rows(
        [
            {
                "id": " m1 ",
                "name": "  Model One  ",
                "contextWindow": "128K",
                "maxTokens": "8192",
                "input": ["text", "audio", "image"],
            },
            {"id": "m2", "name": "   ", "input": ["audio"]},
            {"id": "m3", "input": "not-a-seq"},
        ]
    )
    assert normalized == [
        {
            "id": "m1",
            "name": "Model One",
            "contextWindow": 128000,
            "maxTokens": 8192,
            "input": ["text", "image"],
        },
        {"id": "m2"},
        {"id": "m3"},
    ]

    full_profile = build_provider_profile(
        provider="acme",
        display_name="Acme",
        api="openai-completions",
        base_url="https://acme.example/v1",
        models=[{"id": "m1"}],
        api_key_env="ACME_API_KEY",
        retry_mode="always",
        expected_revision=4,
        create_only=True,
    )
    assert "reasoning" not in full_profile
    assert full_profile == {
        "provider": "acme",
        "displayName": "Acme",
        "api": "openai-completions",
        "baseURL": "https://acme.example/v1",
        "models": [{"id": "m1"}],
        "apiKeyEnv": "ACME_API_KEY",
        "retryPolicy": {"mode": "always"},
        "expectedRevision": 4,
        "createOnly": True,
    }
    minimal_profile = build_provider_profile(provider="openai", models=[])
    assert minimal_profile == {"provider": "openai"}
    assert "reasoning" not in minimal_profile

    assert provider_target_label("openai", "") == "openai"
    assert provider_target_label("openai", "openai") == "openai"
    assert provider_target_label("openai", "OpenAI") == "OpenAI (openai)"

    assert is_conflict_error(HostError("settings/conflict", "stale")) is True
    assert is_conflict_error(RuntimeError("settings/conflict: stale")) is True
    assert is_conflict_error(RuntimeError("provider already exists")) is True
    assert is_conflict_error(RuntimeError("boom")) is False
    assert (
        extract_error_message(HostError("settings/conflict", "stale"))
        == CONFLICT_MESSAGE
    )
    assert extract_error_message(RuntimeError("plain fail")) == "plain fail"
    assert extract_error_message(RuntimeError("")) == "RuntimeError"


def test_credential_status_row_clear_ref_and_effective_key_meta() -> None:
    assert CredentialStatus.from_mapping("bad") is None
    stored = CredentialStatus.from_mapping(
        {"configured": True, "source": "stored", "writable": True, "masked": "sk...12"}
    )
    assert stored is not None and stored.is_stored is True
    env_cred = CredentialStatus.from_mapping(
        {"configured": True, "source": "env", "writable": False}
    )
    assert env_cred is not None and env_cred.is_stored is False
    missing_cred = CredentialStatus(configured=False, source=None, writable=True)

    managed_row = ProviderRow(
        provider="openai",
        display_name="OpenAI",
        configured=True,
        active=True,
        removable=True,
        native_auth_env=("OPENAI_API_KEY",),
        api_key_env="OPENAI_API_KEY",
        credential=stored,
    )
    assert managed_row.has_managed_credential is True
    assert managed_row.key_status_dot == "configured"

    missing_row = ProviderRow(
        provider="anthropic",
        display_name="Anthropic",
        configured=True,
        active=True,
        removable=True,
        api_key_env="ANTHROPIC_API_KEY",
        credential=missing_cred,
    )
    assert missing_row.has_managed_credential is False
    assert missing_row.key_status_dot == "missing"

    unconfigured_row = ProviderRow(
        provider="pollinations",
        display_name="Pollinations",
        configured=True,
        active=True,
        removable=False,
    )
    assert unconfigured_row.key_status_dot == "none"

    # _lookup_cred_status and _stored_clear_ref branches
    assert _lookup_cred_status(None, "OPENAI_API_KEY", None) is None
    draft_none = EditorDraft.custom_blank(
        revision=0, default_protocol="openai-completions"
    )
    assert _stored_clear_ref(draft_none, None) is None

    # Native auth clear ref matches stored writable credential (e.g. GEMINI_API_KEY)
    google_row = ProviderRow(
        provider="google",
        display_name="Google",
        configured=False,
        active=False,
        removable=False,
        native_auth_env=("GOOGLE_OAUTH_TOKEN", "GEMINI_API_KEY"),
        credential_checks={"GEMINI_API_KEY": stored},
    )
    google_draft = EditorDraft.from_row(
        google_row, revision=1, default_protocol="openai-completions"
    )
    assert _stored_clear_ref(google_draft, google_row) == "GEMINI_API_KEY"

    # Stored but read-only credential cannot be cleared
    ro_stored = CredentialStatus(
        configured=True, source="stored", writable=False, masked="xx"
    )
    ro_row = ProviderRow(
        provider="openai",
        display_name="OpenAI",
        configured=True,
        active=True,
        removable=True,
        api_key_env="OPENAI_API_KEY",
        credential=ro_stored,
    )
    ro_draft = EditorDraft.from_row(
        ro_row, revision=1, default_protocol="openai-completions"
    )
    assert _stored_clear_ref(ro_draft, ro_row) is None

    # _effective_key_meta message branches
    draft = EditorDraft.from_row(
        managed_row, revision=1, default_protocol="openai-completions"
    )
    hint, masked, can_clear, auth_help, kh = _effective_key_meta(draft, managed_row)
    assert hint == "Use the existing saved API key."
    assert masked == "sk...12"
    assert can_clear is True
    assert auth_help is not None and "OPENAI_API_KEY" in auth_help
    assert kh == "OPENAI_API_KEY"

    draft.key_draft = "sk-replacement"
    assert (
        _effective_key_meta(draft, managed_row)[0]
        == "Apply to replace the saved API key."
    )
    draft.key_draft = ""
    draft.clear_staged = True
    assert (
        "Apply to clear the saved API key. Environment authentication will be used"
        in str(_effective_key_meta(draft, managed_row)[0])
    )
    draft.credential_removed = True
    assert "Key cleared. Apply again" in str(_effective_key_meta(draft, managed_row)[0])

    # Clear staged when there is no key hint at all
    keyless_draft = EditorDraft.from_row(
        unconfigured_row, revision=1, default_protocol="openai-completions"
    )
    keyless_draft.clear_staged = True
    assert (
        _effective_key_meta(keyless_draft, unconfigured_row)[0]
        == "Apply to clear the saved API key and use environment authentication."
    )
    keyless_draft.clear_staged = False
    keyless_draft.key_draft = "sk-new"
    assert _effective_key_meta(keyless_draft, unconfigured_row)[0] is None

    # OAuth env detected vs visible env detected vs all missing vs unconfirmed
    oauth_row = ProviderRow(
        provider="anthropic",
        display_name="Anthropic",
        configured=False,
        active=False,
        removable=False,
        native_auth_env=("ANTHROPIC_OAUTH_TOKEN", "ANTHROPIC_API_KEY"),
        credential_checks={"ANTHROPIC_OAUTH_TOKEN": env_cred},
    )
    oauth_draft = EditorDraft.from_row(
        oauth_row, revision=1, default_protocol="openai-completions"
    )
    assert _effective_key_meta(oauth_draft, oauth_row)[0] == "Env var detected."

    vis_row = ProviderRow(
        provider="openai",
        display_name="OpenAI",
        configured=False,
        active=False,
        removable=False,
        native_auth_env=("OPENAI_API_KEY",),
        credential_checks={"OPENAI_API_KEY": env_cred},
    )
    assert (
        _effective_key_meta(
            EditorDraft.from_row(
                vis_row, revision=1, default_protocol="openai-completions"
            ),
            vis_row,
        )[0]
        == "Env var detected. (OPENAI_API_KEY)"
    )

    miss_row = ProviderRow(
        provider="openai",
        display_name="OpenAI",
        configured=False,
        active=False,
        removable=False,
        native_auth_env=("OPENAI_API_KEY",),
        credential_checks={"OPENAI_API_KEY": missing_cred},
    )
    assert "Env var not detected." in str(
        _effective_key_meta(
            EditorDraft.from_row(
                miss_row, revision=1, default_protocol="openai-completions"
            ),
            miss_row,
        )[0]
    )

    unconf_row = ProviderRow(
        provider="openai",
        display_name="OpenAI",
        configured=False,
        active=False,
        removable=False,
        native_auth_env=("OPENAI_API_KEY",),
    )
    assert (
        _effective_key_meta(
            EditorDraft.from_row(
                unconf_row, revision=1, default_protocol="openai-completions"
            ),
            unconf_row,
        )[0]
        == "Environment credential status has not been confirmed."
    )


def test_model_picker_state_behaviors() -> None:
    assert _adopt_candidate({"id": "bare"}) == {"id": "bare"}
    assert _adopt_candidate(
        {
            "id": "rich",
            "name": "Rich Model",
            "contextWindow": 200_000,
            "maxTokens": 16_000,
            "inputModalities": ["text", "image", "audio"],
        }
    ) == {
        "id": "rich",
        "name": "Rich Model",
        "contextWindow": 200_000,
        "maxTokens": 16_000,
        "input": ["text", "image"],
    }
    assert _adopt_candidate(
        {
            "id": "bools",
            "contextWindow": True,
            "maxTokens": -1,
            "inputModalities": "text",
        }
    ) == {"id": "bools"}
    assert _adopt_candidate({"id": "empty-mod", "inputModalities": ["audio"]}) == {
        "id": "empty-mod"
    }

    candidates = [
        {"id": ""},
        {"id": "gpt-4o", "name": "GPT-4o", "contextWindow": 128000},
        {"id": "gpt-4o", "name": "Duplicate ignored"},
        {"id": "o3-mini", "name": "Reasoning Mini"},
    ]
    # Current models empty -> everything picked by default
    picker_empty = ModelPickerState([], candidates)
    assert [c["id"] for c in picker_empty.candidates] == ["gpt-4o", "o3-mini"]
    assert picker_empty.is_picked("gpt-4o") is True
    assert picker_empty.empties_list() is False

    # Existing tuned fields preserved + unlisted kept
    picker = ModelPickerState(
        [
            {"id": "gpt-4o", "name": "My Tuned 4o", "contextWindow": 64000},
            {"id": "unlisted-custom"},
        ],
        candidates,
    )
    assert picker.is_picked("gpt-4o") is True
    assert picker.is_picked("o3-mini") is False

    picker.query = "reasoning"
    assert [c["id"] for c in picker.visible_candidates()] == ["o3-mini"]
    picker.toggle_visible()  # selects only o3-mini without disturbing gpt-4o
    assert picker.is_picked("o3-mini") is True
    assert picker.is_picked("gpt-4o") is True

    picker.query = "o3"
    picker.toggle_visible()  # deselects o3-mini via picked_by_default == target branch
    assert picker.is_picked("o3-mini") is False

    picker.query = ""
    picker.toggle("o3-mini")  # picked via _flipped
    assert picker.is_picked("o3-mini") is True
    adopted = picker.adopted_models()
    assert adopted == [
        {"id": "gpt-4o", "name": "My Tuned 4o", "contextWindow": 64000},
        {"id": "unlisted-custom"},
        {"id": "o3-mini", "name": "Reasoning Mini"},
    ]
    picker.toggle("o3-mini")  # unflip

    # Keep-one guard triggers when every configured model is removed
    picker_listed_only = ModelPickerState([{"id": "gpt-4o"}], candidates)
    picker_listed_only.toggle("gpt-4o")
    assert picker_listed_only.empties_list() is True


# ---------------------------------------------------------------------------
# ModelsHostOperations RPC contract tests
# ---------------------------------------------------------------------------


async def test_host_operations_load_snapshot_edges_and_batching() -> None:
    transport = _ModelsTransport()
    dir_entries: list[Any] = [
        "non-mapping-ignored",
        {"provider": ""},
        {
            "provider": "openai",
            "displayName": "OpenAI",
            "declared": False,
            "defaultBaseURL": "https://api.openai.com/v1",
            "nativeAuth": {"env": ["OPENAI_API_KEY"]},
        },
        {
            "provider": "openai",  # duplicate skipped
            "displayName": "Dup OpenAI",
        },
        {
            "provider": "azure",
            "displayName": "Azure",
            "declared": True,
            "baseURLEnv": ["AZURE_OPENAI_BASE_URL"],
            "nativeAuth": {"env": ["AZURE_OPENAI_API_KEY"]},
            "error": "needs base URL",
        },
        {
            "provider": "bad-types",
            "displayName": "Bad Types",
            "baseURLEnv": "not-a-seq",
            "nativeAuth": "not-a-map",
        },
    ]
    # Add >64 refs so credentials.describe batches into 2 calls + verify invalid ref ignored
    extra_refs = [f"BULK_{i}_KEY" for i in range(66)]
    dir_entries.append(
        {
            "provider": "bulk",
            "displayName": "Bulk",
            "nativeAuth": {"env": ["bad-ref-ignored!", *extra_refs]},
        }
    )
    transport.providers_result = {
        "providers": [
            "bad-prov-entry",
            {"id": ""},
            {"id": "openai", "name": "OpenAI"},
            {"id": "kilo", "name": "Kilo CLI"},
        ]
    }
    transport.dir_result = {
        "providers": dir_entries,
        "configured": {
            "openai": {
                "apiKeyEnv": "OPENAI_API_KEY",
                "models": [{"id": "gpt-4o"}],
                "retryPolicy": {"mode": "always"},
                "credentialStatus": {
                    "configured": True,
                    "source": "stored",
                    "writable": True,
                    "masked": "sk...in",
                },
            },
            "bad-types": {
                "apiKeyEnv": "",
                "models": "not-a-list",
                "retryPolicy": "not-a-map",
            },
        },
        "revision": 7,
        "protocols": ["anthropic-messages"],
        "writable": False,
    }
    transport.credentials["BULK_0_KEY"] = {
        "configured": True,
        "source": "env",
        "writable": False,
    }

    ops = ModelsHostOperations(HostContract(transport), Principal("owner", "test"))
    snap = await ops.load_snapshot()
    assert snap.revision == 7
    assert snap.protocols == ["anthropic-messages"]
    assert snap.writable is False
    assert snap.credential_error is None

    describe_calls = [c for c in transport.calls if c[0] == "credentials/describe"]
    assert len(describe_calls) == 2
    assert len(describe_calls[0][1]["refs"]) == 64

    by_id = {r.provider: r for r in snap.rows}
    assert by_id["openai"].credential is not None
    assert by_id["openai"].credential.masked == "sk...in"  # inline fallback used
    assert by_id["openai"].retry_mode == "always"
    assert by_id["azure"].error == "needs base URL"
    assert by_id["kilo"].removable is False
    assert by_id["bad-types"].models is None

    # Non-mapping responses + credentials.describe failure + invalid credential response
    transport.providers_result = "bad"
    transport.dir_result = {
        "providers": "not-a-list",
        "configured": "not-a-dict",
        "revision": True,
        "protocols": [],
    }
    transport.fail_on["credentials/describe"] = RuntimeError("vault offline")
    # Need at least 1 ref to trigger credentials/describe failure
    transport.providers_result = {"providers": [{"id": "solo", "name": "Solo"}]}
    snap_err = await ops.load_snapshot()
    assert snap_err.credential_error == "vault offline"
    assert snap_err.revision == 0
    assert "openai-completions" in snap_err.protocols

    # Non-mapping dir_result + invalid credentials payload from describe
    transport.fail_on.clear()
    transport.dir_result = "bad-dir"
    transport.describe_override = {"credentials": {"SOLO_API_KEY": "bad-entry"}}
    snap_nm = await ops.load_snapshot()
    assert snap_nm.credential_error is None
    assert snap_nm.rows[0].derived_credential is None

    transport.describe_override = "bad-root"
    snap_nm2 = await ops.load_snapshot()
    assert snap_nm2.credential_error is None


async def test_host_operations_save_remove_and_discover() -> None:
    transport = _ModelsTransport()
    ops = ModelsHostOperations(HostContract(transport), Principal("owner", "test"))

    # 1. Clear key fails before configure
    transport.fail_unset = RuntimeError("unset denied")
    out1 = await ops.save_provider(
        {"provider": "openai"}, clear_credential_ref="OPENAI_API_KEY"
    )
    assert (
        out1.ok is False
        and out1.committed is False
        and out1.credential_removed is False
    )
    assert out1.error == "unset denied"

    # 2. Clear succeeds, configure fails with conflict
    transport.fail_unset = None
    transport.fail_on["llm/providers/configure"] = HostError(
        "settings/conflict", "stale"
    )
    out2 = await ops.save_provider(
        {"provider": "openai"}, clear_credential_ref="OPENAI_API_KEY"
    )
    assert (
        out2.ok is False and out2.committed is False and out2.credential_removed is True
    )
    assert out2.error == CONFLICT_MESSAGE

    # 3. Configure succeeds with non-int revision, set-key fails, then retry skips configure
    transport.fail_on.pop("llm/providers/configure")
    transport.configure_response = {"revision": True}
    transport.fail_set = RuntimeError("vault read-only")
    out3 = await ops.save_provider(
        {"provider": "openai", "apiKeyEnv": "OPENAI_API_KEY"},
        api_key="sk-retry",
    )
    assert out3.ok is False and out3.committed is True and out3.revision is None
    assert out3.error == "vault read-only"

    transport.fail_set = None
    transport.configure_response = "non-mapping"
    transport.calls.clear()
    out4 = await ops.save_provider(
        {"provider": "openai"},
        api_key="sk-retry",
        already_committed=True,
        credential_already_removed=True,
    )
    assert (
        out4.ok is True and out4.committed is True and out4.credential_removed is True
    )
    assert [m for m, _p in transport.calls] == ["credentials/set"]

    # Configure without api_key
    transport.calls.clear()
    out5 = await ops.save_provider({"provider": "openai"})
    assert out5.ok is True and out5.revision is None
    assert [m for m, _p in transport.calls] == ["llm/providers/configure"]

    # 4. remove_provider branches
    stored = CredentialStatus(configured=True, source="stored", writable=True)
    managed_row = ProviderRow(
        provider="acme",
        display_name="Acme",
        configured=True,
        active=True,
        removable=True,
        api_key_env="ACME_API_KEY",
        credential=stored,
    )
    transport.fail_unset = RuntimeError("cannot unset")
    transport.calls.clear()
    assert await ops.remove_provider(managed_row, expected_revision=2) == "cannot unset"
    assert [m for m, _p in transport.calls] == ["credentials/unset"]

    transport.fail_unset = None
    transport.calls.clear()
    assert await ops.remove_provider(managed_row, expected_revision=2) is None
    assert [m for m, _p in transport.calls] == [
        "credentials/unset",
        "llm/providers/remove",
    ]

    external_row = ProviderRow(
        provider="custom-ext",
        display_name="Ext",
        configured=True,
        active=True,
        removable=True,
        api_key_env="SHARED_KEY",
        credential=stored,
    )
    transport.fail_on["llm/providers/remove"] = HostError("settings/conflict", "stale")
    transport.calls.clear()
    assert await ops.remove_provider(external_row) == CONFLICT_MESSAGE
    assert [m for m, _p in transport.calls] == ["llm/providers/remove"]

    # 5. discover_models dedup and non-mapping root
    transport.discovered = "bad-root"
    assert await ops.discover_models({"provider": "openai"}) == []
    transport.discovered = [
        "bad",
        {"id": ""},
        {"id": "m1", "name": "M1"},
        {"id": "m1", "name": "Dup"},
    ]
    assert await ops.discover_models({"provider": "openai"}) == [
        {"id": "m1", "name": "M1"}
    ]


# ---------------------------------------------------------------------------
# NiceGUI User UI interactions
# ---------------------------------------------------------------------------


async def test_models_section_view_load_states_and_picker_modal(
    models_gui: User,
) -> None:
    transport = _ModelsTransport()
    transport.fail_on["llm/providers/list"] = RuntimeError("host down")
    ops = ModelsHostOperations(HostContract(transport), Principal("owner", "ui"))

    await models_gui.open("/models-probe")
    with models_gui:
        container = ui.column()
        ModelsSectionView(container, ops, auto_load=True)
        assert "Loading providers…" in _find_labels(container)
        await asyncio.sleep(0.05)  # auto_load timer fires
        assert any(
            "Loading the provider directory failed: host down" in t
            for t in _find_labels(container)
        )

        # Recover on Retry button click (read-only snapshot, empty configured)
        transport.fail_on.clear()
        transport.dir_result = {
            "providers": [
                {
                    "provider": "openai",
                    "displayName": "OpenAI",
                    "declared": False,
                    "defaultBaseURL": "https://api.openai.com/v1",
                    "nativeAuth": {"env": ["OPENAI_API_KEY"]},
                }
            ],
            "configured": {},
            "revision": 1,
            "protocols": [],
            "writable": False,
        }
        transport.fail_on["credentials/describe"] = RuntimeError("describe degraded")
        await _fire_click(_find_button(container, text="Retry"))
        labels = _find_labels(container)
        assert "The settings document is read-only in this deployment." in labels
        assert "Could not read credential status: describe degraded" in labels
        assert "No model providers configured" in labels
        add_btn = _find_button(container, text="Add model provider")
        assert add_btn.enabled is False
        transport.fail_on.pop("credentials/describe")

        # Open picker modal and test search, toggle, Select all/Deselect all, empty guard, Update list
        adopted_box: list[list[dict[str, Any]]] = []
        dlg = open_model_picker_dialog(
            [{"id": "gpt-4o"}],
            [{"id": "gpt-4o", "name": "GPT 4o"}, {"id": "o3", "name": "Reasoner"}],
            on_adopt=lambda items: adopted_box.append(items),
        )
        assert dlg.value is True
        search_in = _find_input(dlg, aria_label="Search models")
        _fire_value_change(search_in, "nomatch")
        assert "No matching models." in _find_labels(dlg)
        toggle_btn = _find_button(dlg, text="Select all")
        assert toggle_btn.enabled is False

        _fire_value_change(search_in, "")
        await _fire_click(_find_button(dlg, text="Select all"))
        await _fire_click(_find_button(dlg, text="Deselect all"))
        adopt_btn = _find_button(dlg, text="Update list")
        assert adopt_btn.enabled is False
        assert "Keep at least one model checked." in _find_labels(dlg)

        checkboxes = _elements_of(dlg, "Checkbox")
        _fire_value_change(checkboxes[1], True)  # check o3
        assert adopt_btn.enabled is True
        await _fire_click(adopt_btn)
        assert adopted_box == [[{"id": "o3", "name": "Reasoner"}]]


async def test_models_section_view_add_catalog_custom_and_edit_flows(
    models_gui: User,
) -> None:
    transport = _ModelsTransport()
    transport.dir_result = {
        "providers": [
            {
                "provider": "openai",
                "displayName": "OpenAI",
                "declared": False,
                "defaultBaseURL": "https://api.openai.com/v1",
                "nativeAuth": {"env": ["OPENAI_API_KEY"]},
            },
            {
                "provider": "deepseek",
                "displayName": "DeepSeek",
                "declared": True,
                "defaultBaseURL": "https://api.deepseek.com",
                "nativeAuth": {"env": ["DEEPSEEK_API_KEY"]},
            },
            {
                "provider": "azure",
                "displayName": "Azure",
                "declared": True,
                "nativeAuth": {"env": ["AZURE_OPENAI_API_KEY"]},
            },
            {
                "provider": "google",
                "displayName": "Google",
                "declared": False,
                "nativeAuth": {"env": ["GEMINI_API_KEY"]},
            },
        ],
        "configured": {},
        "revision": 2,
        "protocols": [
            "openai-completions",
            "anthropic-messages",
            "google-generative-ai",
        ],
        "writable": True,
    }
    transport.credentials["GEMINI_API_KEY"] = {
        "configured": True,
        "source": "stored",
        "writable": True,
        "masked": "gm...99",
    }
    ops = ModelsHostOperations(HostContract(transport), Principal("owner", "ui"))

    await models_gui.open("/models-probe")
    with models_gui:
        container = ui.column()
        view = ModelsSectionView(container, ops, auto_load=False)

        # Early no-op guards before snapshot loads
        assert view._row_for("openai") is None
        assert view._addable_rows() == []
        assert view._default_protocol() == "openai-completions"
        view.open_add()
        view.set_add_mode("custom")
        view.select_catalog_provider("openai")
        view.open_edit("openai")
        assert (
            view._clear_ref_for(
                EditorDraft.custom_blank(
                    revision=0, default_protocol="openai-completions"
                ),
                None,
            )
            is None
        )

        await view.load()
        assert view._default_protocol() == "openai-completions"

        # Open Add card -> switch to Azure (declared=True, no defaultBaseURL)
        await _fire_click(_find_button(container, text="Add model provider"))
        assert view.add_open is True and view.add_mode == "catalog"
        prov_sel = _find_select(container, aria_label="Provider")
        _fire_value_change(prov_sel, "azure")
        assert view.catalog_draft is not None and view.catalog_draft.provider == "azure"
        assert view.catalog_draft.customized_open is True
        # No-op cases for select_catalog_provider
        view.select_catalog_provider("azure")
        view.select_catalog_provider("nonexistent")

        # Update Display name on declared catalog item + submit -> hits "A custom provider needs a base URL."
        _fire_value_change(
            _find_input(container, aria_label="Display name"), "Azure Prod"
        )
        _fire_value_change(
            _find_select(container, aria_label="API protocol"), "openai-completions"
        )
        await view.submit_editor(view.catalog_draft, is_custom=False)
        assert view.catalog_draft.error == "A custom provider needs a base URL."

        # Switch to DeepSeek (declared=True WITH defaultBaseURL), add model twice, submit cleanly
        _fire_value_change(_find_select(container, aria_label="Provider"), "deepseek")
        assert (
            view.catalog_draft is not None and view.catalog_draft.provider == "deepseek"
        )
        # Enter bad model -> validate_model_rows failure branch; then fix -> good
        await _fire_click(_find_button(container, text="Add model"))
        await _fire_click(_find_button(container, text="Add model"))
        assert len(view.catalog_draft.models or []) == 2
        view.remove_model_row(view.catalog_draft, 1)
        assert view.catalog_draft.models == [{"id": ""}]
        assert (
            view._draft_validation_error(view.catalog_draft, is_custom=False)
            == "Model 1: Model ID is required."
        )
        id_in = _find_input(container, aria_label="Model ID")
        name_in = _find_input(container, aria_label="Model display name")
        cw_in = _find_input(container, aria_label="Context window")
        mt_in = _find_input(container, aria_label="Max output tokens")
        _fire_value_change(id_in, "deepseek-chat")
        _fire_value_change(name_in, "DeepSeek Chat")
        _fire_value_change(cw_in, "128K")
        _fire_value_change(mt_in, "8K")
        _fire_value_change(_find_select(container, aria_label="Retry policy"), "always")
        # Fetch error & empty candidates branches
        transport.fail_on["llm/discover-models"] = RuntimeError("probe timeout")
        await _fire_click(_find_button(container, text="Fetch available models"))
        assert view.catalog_draft.discover_error == "probe timeout"
        transport.fail_on.pop("llm/discover-models")
        transport.discovered = []
        await view.fetch_available_models(view.catalog_draft, is_custom=False)
        assert (
            view.catalog_draft.discover_error
            == "The provider listed no models. Add them by hand."
        )
        await _fire_click(_find_button(container, text="Apply"))
        assert view.saved_label == "Saved DeepSeek (deepseek)."
        # Verify defaultBaseURL was sent automatically for declared catalog provider!
        cfg_call = [c for c in transport.calls if c[0] == "llm/providers/configure"][
            -1
        ][1]
        assert cfg_call["baseURL"] == "https://api.deepseek.com"
        assert cfg_call["retryPolicy"] == {"mode": "always"}

        # Switch to Custom model API mode and test validations + switch lock + fetch adopt + create
        await _fire_click(_find_button(container, text="Add model provider"))
        await _fire_click(_find_button(container, text="Custom model API"))
        assert view.add_mode == "custom" and view.custom_draft is not None
        view.custom_draft.busy = True
        assert view.switch_locked is True
        view.set_add_mode("catalog")  # blocked by switch_locked
        assert view.add_mode == "custom"
        view.custom_draft.busy = False

        # Validate missing provider id, invalid route id, bad URL, Gemini key requirement, missing api
        assert (
            view._draft_validation_error(view.custom_draft, is_custom=True)
            == "Provider ID is required."
        )
        route_in = _find_input(container, aria_label="Provider ID")
        cust_name_in = _find_input(container, aria_label="Display name")
        cust_base_in = _find_input(container, aria_label="Base URL")
        cust_proto_sel = _find_select(container, aria_label="API protocol")

        _fire_value_change(route_in, "BadRoute")
        assert "Start with a lowercase letter" in str(
            view._draft_validation_error(view.custom_draft, is_custom=True)
        )
        _fire_value_change(route_in, "acme-gw")
        _fire_value_change(cust_name_in, "Acme GW")
        _fire_value_change(cust_base_in, "not-a-url")
        assert (
            view._draft_validation_error(view.custom_draft, is_custom=True)
            == "Enter a valid HTTP or HTTPS URL."
        )
        _fire_value_change(cust_base_in, "https://acme.example/v1")
        _fire_value_change(cust_proto_sel, "google-generative-ai")
        assert (
            view._draft_validation_error(view.custom_draft, is_custom=True)
            == "Enter an API key to continue."
        )
        _fire_value_change(cust_proto_sel, "")
        _fire_value_change(_find_input(container, aria_label="API key"), "   ")
        assert "leave the field empty" in str(
            view._draft_validation_error(view.custom_draft, is_custom=True)
        )
        _fire_value_change(_find_input(container, aria_label="API key"), "sk-acme-1")
        assert (
            view._draft_validation_error(view.custom_draft, is_custom=True)
            == "Select an API protocol."
        )
        _fire_value_change(cust_proto_sel, "openai-completions")
        assert (
            view._draft_validation_error(view.custom_draft, is_custom=True)
            == "A custom provider needs at least one model."
        )

        # Fetch available models on custom provider + adopt
        transport.discovered = [{"id": "acme-1", "name": "Acme 1"}]
        await view.fetch_available_models(view.custom_draft, is_custom=True)
        # Adopt via open_model_picker_dialog "Update list"
        await _fire_click(_find_button(user=models_gui, text="Update list"))
        assert view.custom_draft.models == [{"id": "acme-1", "name": "Acme 1"}]

        # Toggle secret visibility + click Cancel on key_hint refresh check
        await _fire_click(_find_button(container, aria_label="Show secret"))
        assert view.custom_draft.reveal_key is True
        await _fire_click(_find_button(container, aria_label="Hide secret"))
        assert view.custom_draft.reveal_key is False

        # Simulate configure succeeds, credentials.set fails -> committed=True + "Close" + retry succeeds
        transport.fail_set = RuntimeError("vault error")
        await _fire_click(_find_button(container, text="Create provider"))
        assert view.custom_draft.committed is True
        assert view.custom_draft.error == "vault error"
        assert view._draft_validation_error(view.custom_draft, is_custom=True) is None
        transport.fail_set = None
        await _fire_click(_find_button(container, text="Create provider"))
        assert view.saved_label == "Saved Acme GW (acme-gw)."

        # Edit Google (native auth GEMINI_API_KEY) -> fetch with empty base/api -> Clear -> Cancel -> Apply
        await _fire_click(_find_button(container, text="Add model provider"))
        _fire_value_change(_find_select(container, aria_label="Provider"), "google")
        assert view.catalog_draft is not None
        transport.discovered = [{"id": "gemini-2.5-flash"}]
        await view.fetch_available_models(view.catalog_draft, is_custom=False)
        await _fire_click(_find_button(user=models_gui, text="Update list"))
        view.restore_default_models(view.catalog_draft)
        # Click Clear button -> stages clear of GEMINI_API_KEY
        await _fire_click(_find_button(container, text="Clear"))
        assert view.catalog_draft.clear_staged is True
        assert (
            view._clear_ref_for(view.catalog_draft, view._row_for("google"))
            == "GEMINI_API_KEY"
        )
        # Type over Clear -> clears staged flag and refreshes hint live; erase back to "" -> Clear returns
        _fire_value_change(_find_input(container, aria_label="API key"), "gm-new")
        assert view.catalog_draft.clear_staged is False
        _fire_value_change(_find_input(container, aria_label="API key"), "")
        await _fire_click(_find_button(container, aria_label="Authentication details"))
        await _fire_click(_find_button(container, text="Clear"))
        await _fire_click(_find_button(container, text="Apply"))

        # Edit existing deepseek row inline (toggle open & closed), test expansion & remove model & restore defaults
        await _fire_click(
            _find_button(container, aria_label="Edit DeepSeek (deepseek)")
        )
        assert view.editing_provider == "deepseek" and view.edit_draft is not None
        view.remove_model_row(view.edit_draft, 99)  # out-of-range noop
        await _fire_click(_find_button(container, aria_label="Delete model"))
        assert view.edit_draft.models == []
        await _fire_click(
            _find_button(container, aria_label="Edit DeepSeek (deepseek)")
        )  # toggle off
        assert view.editing_provider is None

        # Open Add -> pick openai -> expand Customized settings -> add model -> Restore defaults -> Cancel
        await _fire_click(_find_button(container, text="Add model provider"))
        _fire_value_change(_find_select(container, aria_label="Provider"), "openai")
        exp = _elements_of(container, "Expansion")[0]
        _fire_value_change(exp, True)
        assert (
            view.catalog_draft is not None
            and view.catalog_draft.customized_open is True
        )
        await _fire_click(_find_button(container, text="Add model"))
        assert view.catalog_draft.models is not None
        await _fire_click(_find_button(container, text="Restore defaults"))
        assert view.catalog_draft.models is None
        await _fire_click(_find_button(container, text="Cancel"))
        assert view.add_open is False

        # Cover Open Add when protocols == [] (custom button disabled tooltip)
        assert view.snapshot is not None
        saved_protos = list(view.snapshot.protocols)
        view.snapshot.protocols = []
        view.open_add()
        view.close_card()
        view.snapshot.protocols = saved_protos

        # Cover updated_row is None + sync on_providers_changed + non-openai-completions default protocol
        synced: list[str] = []
        view.on_providers_changed = lambda: synced.append("ok")
        view.snapshot.protocols = ["anthropic-messages"]
        assert view._default_protocol() == "anthropic-messages"
        draft_oai = EditorDraft.from_row(
            view._row_for("openai"),
            revision=view.snapshot.revision,
            default_protocol="anthropic-messages",  # type: ignore[arg-type]
        )

        async def _load_omitting() -> ModelsSnapshot:
            return ModelsSnapshot(rows=[], revision=9)

        view.host.load_snapshot = _load_omitting  # type: ignore[method-assign]
        await view.submit_editor(draft_oai, is_custom=False)
        assert synced == ["ok"]
        assert view.saved_label == "Saved OpenAI (openai)."


async def test_models_section_view_edge_modes_and_delete_flow(models_gui: User) -> None:
    transport = _ModelsTransport()
    # Configure every catalog provider + set up managed vs external keys + error row
    transport.providers_result = {
        "providers": [
            {"id": "openai", "name": "OpenAI"},
            {"id": "anthropic", "name": "anthropic"},
            {"id": "ext", "name": "Ext"},
            {"id": "ambient-env", "name": "Ambient Env"},
        ]
    }
    transport.dir_result = {
        "providers": [
            {
                "provider": "openai",
                "displayName": "OpenAI",
                "declared": False,
                "nativeAuth": {"env": ["OPENAI_API_KEY"]},
            },
            {
                "provider": "anthropic",
                "displayName": "anthropic",
                "declared": False,
                "nativeAuth": {"env": ["ANTHROPIC_API_KEY"]},
            },
            {
                "provider": "ext",
                "displayName": "External",
                "declared": True,
                "defaultBaseURL": "https://ext.example/v1",
                "error": "transient error",
            },
        ],
        "configured": {
            "openai": {"apiKeyEnv": "OPENAI_API_KEY"},
            "anthropic": {"apiKeyEnv": "ANTHROPIC_API_KEY"},
            "ext": {
                "apiKeyEnv": "SHARED_TOKEN",
                "api": "openai-completions",
                "baseURL": "https://ext.example/v1",
                "models": [{"id": "ext-1"}],
                "retryPolicy": {"mode": "unknown-mode"},
            },
        },
        "revision": 3,
        "protocols": ["openai-completions"],
        "writable": True,
    }
    transport.credentials["OPENAI_API_KEY"] = {
        "configured": True,
        "source": "stored",
        "writable": True,
        "masked": "sk...oo",
    }
    transport.credentials["ANTHROPIC_API_KEY"] = {
        "configured": False,
        "source": None,
        "writable": True,
    }
    transport.credentials["SHARED_TOKEN"] = {
        "configured": True,
        "source": "stored",
        "writable": True,
        "masked": "sh...rd",
    }
    ops = ModelsHostOperations(HostContract(transport), Principal("owner", "ui"))
    async_notifications: list[int] = []

    async def _on_changed() -> None:
        async_notifications.append(1)

    await models_gui.open("/models-probe")
    with models_gui:
        container = ui.column()
        view = ModelsSectionView(
            container, ops, on_providers_changed=_on_changed, auto_load=False
        )
        await view.load()

        # Registered non-removable provider renders Edit without Delete
        _find_button(container, aria_label="Edit Ambient Env (ambient-env)")
        with pytest.raises(AssertionError):
            _find_button(container, aria_label="Delete Ambient Env (ambient-env)")

        # Unknown retry_mode falls back to "default" when editing ext, open nonexistent noop
        view.open_edit("missing")
        await _fire_click(_find_button(container, aria_label="Edit External (ext)"))
        assert view.editing_provider == "ext" and view.edit_draft is not None
        assert "transient error" in _find_labels(container)

        # Since all catalog providers are configured, open_add opens in custom mode
        await _fire_click(_find_button(container, text="Add model provider"))
        assert view.add_mode == "custom" and view.catalog_draft is None
        view.set_add_mode("catalog")  # rejected while no addable catalog rows

        # Delete External (external credential kept copy) with initial failure + retry + async callback
        transport.fail_on["llm/providers/remove"] = RuntimeError("remove failed")
        await _fire_click(_find_button(container, aria_label="Delete External (ext)"))
        assert view._delete_refs is not None
        dlg_labels = _find_labels(view._delete_refs.dialog)
        assert any("is managed elsewhere and will be kept" in t for t in dlg_labels)

        # Guarded while deleting=True
        view.deleting = True
        view._close_delete_dialog()
        await view.confirm_delete()
        view.deleting = False

        await view.confirm_delete()
        assert view.delete_error == "remove failed"
        await _fire_click(view._delete_refs.cancel_btn)
        assert view._delete_refs is None

        # Edit anthropic (display_name == provider) -> covers hide_title + preserved apiKeyEnv branch
        await _fire_click(_find_button(container, aria_label="Edit anthropic"))
        await _fire_click(_find_button(container, text="Apply"))

        # Edit OpenAI (declared=False, stored OPENAI_API_KEY) -> Clear -> Apply covers clears_derived
        await _fire_click(_find_button(container, aria_label="Edit OpenAI (openai)"))
        await _fire_click(_find_button(container, text="Clear"))
        await _fire_click(_find_button(container, text="Apply"))

        # Re-add OpenAI key so Delete OpenAI covers managed credential deletion too
        await _fire_click(_find_button(container, aria_label="Edit OpenAI (openai)"))
        _fire_value_change(_find_input(container, aria_label="API key"), "sk-openai-2")
        await _fire_click(_find_button(container, text="Apply"))

        # Now delete OpenAI (managed credential removed copy) -> clear active edit too!
        transport.fail_on.pop("llm/providers/remove")
        await _fire_click(_find_button(container, aria_label="Edit OpenAI (openai)"))
        await _fire_click(_find_button(container, aria_label="Delete OpenAI (openai)"))
        assert view._delete_refs is not None
        assert any(
            "removes its configuration and stored API key." in t
            for t in _find_labels(view._delete_refs.dialog)
        )
        await _fire_click(view._delete_refs.confirm_btn)
        assert view.editing_provider is None
        assert len(async_notifications) >= 1

        # Test catalog_draft lazy creation when add_mode was custom and catalog row becomes available
        view.add_open = True
        view.add_mode = "custom"
        view.catalog_draft = None
        view.custom_draft = EditorDraft.custom_blank(
            revision=4, default_protocol="openai-completions"
        )
        view.set_add_mode("catalog")
        assert view.add_mode == "catalog" and view.catalog_draft is not None

        # Test set_add_mode rejected when protocols is empty
        assert view.snapshot is not None
        view.snapshot.protocols = []
        view.set_add_mode("custom")
        assert view.add_mode == "catalog"

        # Headless _close_delete_dialog and confirm_delete branches (no target / no _delete_refs)
        view._delete_refs = None
        view._close_delete_dialog()
        await view.confirm_delete()  # delete_target is None
        ext_row = view._row_for("ext")
        assert ext_row is not None
        view.delete_target = ext_row
        view._delete_refs = None
        transport.fail_on["llm/providers/remove"] = RuntimeError("headless fail")
        await view.confirm_delete()
        assert view.delete_error == "headless fail"
        transport.fail_on.pop("llm/providers/remove")
        view._delete_refs = None
        await view.confirm_delete()
        assert view.delete_target is None


async def test_settings_modal_and_shell_controller_models_integration(
    models_gui: User,
) -> None:
    transport = _ModelsTransport()
    transport.providers_result = {
        "providers": [{"id": "openai", "name": "OpenAI"}],
    }
    transport.models_by_provider = {
        "openai": {"models": [{"id": "gpt-4o", "name": "GPT-4o"}]}
    }
    transport.dir_result = {
        "providers": [
            {
                "provider": "openai",
                "displayName": "OpenAI",
                "declared": False,
                "nativeAuth": {"env": ["OPENAI_API_KEY"]},
            }
        ],
        "configured": {},
        "revision": 0,
        "protocols": ["openai-completions"],
        "writable": True,
    }
    contract = HostContract(transport)
    principal = Principal("owner", "ctrl")

    await models_gui.open("/models-probe")
    with models_gui:
        # 1. SettingsModal before switching to "models" -> refresh_default_model early return
        modal_host = ModelsHostOperations(contract, principal)
        modal = SettingsModal(
            UiSettingsState(), available_models=[], models_host=modal_host
        )
        modal.refresh_default_model()
        modal.set_section("models")
        assert modal.models_view is not None
        assert "No model providers configured" not in _find_labels(modal)

        # 2. ShellController.open_settings wires ModelsHostOperations and _refresh_providers
        ctrl = ShellController(
            contract,
            principal,
            session_id="s-m",
            projector=EventProjector(),
        )
        ctrl_modal = ctrl.open_settings()
        ctrl_modal.set_section("models")
        assert ctrl_modal.models_view is not None
        await ctrl_modal.models_view.load()
        assert ctrl_modal.on_providers_changed is not None
        await ctrl_modal.on_providers_changed()
        assert [m.id for m in ctrl_modal.available_models] == ["gpt-4o"]
        ctrl_modal.close()


# ---------------------------------------------------------------------------
# Live end-to-end integration against real magimoire harness
# ---------------------------------------------------------------------------


async def test_live_end_to_end_magimoire_models_lifecycle(
    models_gui: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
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
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path / "magimoire_home"))
    creds_file = tmp_path / "credentials.yaml"
    monkeypatch.setenv("MAGI_CREDENTIALS_FILE", str(creds_file))

    contract = await asyncio.to_thread(cli.default_contract, "web")
    principal = Principal("owner", "live-owner")

    await models_gui.open("/models-probe")
    with models_gui:
        ctrl = ShellController(
            contract,
            principal,
            session_id="s-live",
            projector=EventProjector(),
        )
        modal = ctrl.open_settings()
        modal.set_section("models")
        assert modal.models_view is not None
        view = modal.models_view
        await view.load()

        assert view.snapshot is not None
        assert view.snapshot.writable is True
        initial_rev = view.snapshot.revision

        # 1. Discover built-in OpenAI models via offline lane catalog
        discovered_openai = await view.host.discover_models({"provider": "openai"})
        assert len(discovered_openai) > 0

        # 2. Configure catalog OpenAI with stored key
        openai_row = view._row_for("openai")
        assert openai_row is not None
        openai_draft = EditorDraft.from_row(
            openai_row,
            revision=view.snapshot.revision,
            default_protocol="openai-completions",
        )
        openai_draft.key_draft = "sk-live-openai-9999"
        await view.submit_editor(openai_draft, is_custom=False)
        assert view.saved_label == "Saved openai."
        assert [m for m in ctrl.state.available_models if m.provider == "openai"]

        # Verify key is stored & masked, never disclosed
        desc = await contract.invoke(
            principal, "credentials.describe", {"refs": ["OPENAI_API_KEY"]}
        )
        assert desc["credentials"]["OPENAI_API_KEY"]["configured"] is True
        assert desc["credentials"]["OPENAI_API_KEY"]["source"] == "stored"
        assert "sk-live-openai-9999" not in str(desc)

        # 3. Configure declared=True catalog DeepSeek leaving Base URL blank (uses defaultBaseURL)
        deepseek_row = view._row_for("deepseek")
        assert deepseek_row is not None
        assert deepseek_row.declared is True
        ds_draft = EditorDraft.from_row(
            deepseek_row,
            revision=view.snapshot.revision,
            default_protocol="openai-completions",
        )
        ds_draft.key_draft = "sk-deepseek-1234"
        ds_draft.models = [{"id": "deepseek-chat", "contextWindow": "128K"}]
        await view.submit_editor(ds_draft, is_custom=False)
        assert view.saved_label == "Saved deepseek."

        # 4. Create custom provider "acme-gw" with createOnly=True
        custom_draft = EditorDraft.custom_blank(
            revision=view.snapshot.revision,
            default_protocol="openai-completions",
        )
        custom_draft.provider = "acme-gw"
        custom_draft.display_name = "Acme Gateway"
        custom_draft.base_url = "https://acme.example/v1"
        custom_draft.key_draft = "sk-acme-5555"
        custom_draft.models = [
            {"id": "acme-1", "contextWindow": "256K", "maxTokens": "8K"}
        ]
        await view.submit_editor(custom_draft, is_custom=True)
        assert view.saved_label == "Saved Acme Gateway (acme-gw)."

        # Verify profile YAML persisted without reasoning
        assert isinstance(contract.transport, InProcessTransport)
        profile_ctx = contract.transport.context.get("profileContext")
        profile_text = Path(profile_ctx["profileFile"]).read_text(encoding="utf-8")
        assert "acme-gw" in profile_text
        assert "https://api.deepseek.com" in profile_text
        assert "reasoning" not in profile_text

        # 5. Stale revision triggers HostError("settings/conflict") -> CONFLICT_MESSAGE
        stale_out = await view.host.save_provider(
            build_provider_profile(
                provider="openai",
                api_key_env="OPENAI_API_KEY",
                expected_revision=initial_rev,
            )
        )
        assert stale_out.ok is False and stale_out.error == CONFLICT_MESSAGE

        # 6. Delete managed custom provider "acme-gw" -> unsets ACME_GW_API_KEY too
        acme_row = view._row_for("acme-gw")
        assert acme_row is not None and acme_row.has_managed_credential is True
        assert (
            await view.host.remove_provider(
                acme_row, expected_revision=view.snapshot.revision
            )
            is None
        )
        after_acme = await contract.invoke(
            principal, "credentials.describe", {"refs": ["ACME_GW_API_KEY"]}
        )
        assert after_acme["credentials"]["ACME_GW_API_KEY"]["configured"] is False

        # 7. External credential ref != derive_key_ref is preserved on provider deletion
        await contract.invoke(
            principal,
            "credentials.set",
            {"ref": "SHARED_EXT_KEY", "value": "sk-shared-keep-me"},
        )
        await view.load()
        ext_draft = EditorDraft.custom_blank(
            revision=view.snapshot.revision,
            default_protocol="openai-completions",
        )
        ext_draft.provider = "relay-ext"
        ext_draft.display_name = "Relay Ext"
        ext_draft.base_url = "https://relay.example/v1"
        ext_draft.api_key_env = "SHARED_EXT_KEY"
        ext_draft.models = [{"id": "relay-1"}]
        await view.submit_editor(ext_draft, is_custom=True)

        relay_row = view._row_for("relay-ext")
        assert relay_row is not None and relay_row.has_managed_credential is False
        assert (
            await view.host.remove_provider(
                relay_row, expected_revision=view.snapshot.revision
            )
            is None
        )
        after_relay = await contract.invoke(
            principal, "credentials.describe", {"refs": ["SHARED_EXT_KEY"]}
        )
        assert after_relay["credentials"]["SHARED_EXT_KEY"]["configured"] is True

        modal.close()
