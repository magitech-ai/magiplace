"""DSH-parity Models provider & model configuration surface for Magiplace.

Mirrors DeepSeek Harness's ``packages/client/ui-settings-models``:
- Joined directory of live adapters, configured profiles, and dormant catalog routes
- Two-mode Add model provider card (Third-party catalog + Custom model API)
- Write-only password API key fields with masked server previews & clear flow
- Searchable "Choose models" discovery modal over ``llm.discoverModels``
- Revision-fenced configure/remove with ``settings/conflict`` reporting
- Managed-credential-first deletion with DSH confirmation copy
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

from nicegui import ui

from magiplace.contract import HostContract, Principal
from magiplace.scheduling import schedule_once

PROTOCOL_LABELS: dict[str, str] = {
    "openai-completions": "OpenAI Chat Completions",
    "openai-responses": "OpenAI Responses",
    "anthropic-messages": "Anthropic Messages",
    "google-generative-ai": "Gemini API",
}
BASE_URL_PLACEHOLDERS: dict[str, str] = {
    "anthropic-messages": "https://gateway.example",
    "google-generative-ai": "https://gateway.example/v1beta",
}
DEFAULT_BASE_URL_PLACEHOLDER = "https://gateway.example/v1"
CONFLICT_MESSAGE = (
    "Someone else changed these settings while this card was open. "
    "Close it and reopen to edit the current values."
)

_ROUTE_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
_REF_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CAPACITY_RE = re.compile(r"^(\d+(?:\.\d+)?)([km])?$", re.IGNORECASE)
_LEGAL_API_KEY_RE = re.compile(r"^[\x21-\x7E]+$")
_ENV_LINE_RE = re.compile(r"^[A-Z][A-Z0-9_]*=[^=]")


def derive_key_ref(provider: str) -> str:
    """Derive the conventional POSIX shell credential ref for a provider route."""
    stem = re.sub(r"[^A-Z0-9]+", "_", provider.upper())
    return f"{stem}_API_KEY"


def protocol_label(protocol: str) -> str:
    """Return the human-facing label for a wire protocol identifier."""
    return PROTOCOL_LABELS.get(protocol, protocol)


def protocol_needs_key(protocol: str | None) -> bool:
    """Return True when the wire protocol cannot authenticate without an API key."""
    return protocol == "google-generative-ai"


def is_http_url(value: str) -> bool:
    """Return True when *value* is a syntactically valid HTTP or HTTPS URL."""
    parts = urlsplit(value.strip())
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def validate_route_id(route: str, taken: set[str]) -> str | None:
    """Validate a new custom provider route id against format and collisions."""
    if not route:
        return None
    if not _ROUTE_RE.fullmatch(route):
        return (
            "Start with a lowercase letter; then lowercase letters, digits, and dashes."
        )
    if route in taken:
        return "A provider already uses this ID."
    return None


def _is_quoted(value: str) -> bool:
    return len(value) > 1 and value[0] in ('"', "'", "`") and value.endswith(value[0])


def validate_api_key(raw: str) -> str | None:
    """Validate a typed API key draft; an empty string means keep/omit."""
    if not raw:
        return None
    trimmed = raw.strip()
    if not trimmed:
        return "Enter the API key, or leave the field empty to keep the stored one."
    if (
        _ENV_LINE_RE.match(trimmed)
        or _is_quoted(trimmed)
        or not _LEGAL_API_KEY_RE.fullmatch(trimmed)
    ):
        return "This API key is not in a valid format. Please check it."
    return None


def parse_capacity(text: str) -> int | None:
    """Parse a positive integer capacity with optional decimal K/M suffix."""
    trimmed = text.strip()
    if not trimmed:
        return None
    match = _CAPACITY_RE.fullmatch(trimmed)
    if match is None:
        raise ValueError("A capacity must be a number, optionally suffixed K or M.")
    num_str, suffix = match.group(1), (match.group(2) or "").lower()
    scale = 1_000_000 if suffix == "m" else 1_000 if suffix == "k" else 1
    scaled = float(num_str) * scale
    rounded = round(scaled)
    if abs(scaled - rounded) >= 1e-6 or rounded <= 0:
        raise ValueError("Capacity must be a positive count, like 131072, 256K, or 1M.")
    return int(rounded)


def format_capacity(value: int) -> str:
    """Format an integer capacity in compact decimal K/M notation."""
    if value <= 0:
        return str(value)
    if value % 1_000_000 == 0:
        return f"{value // 1_000_000}M"
    if value % 1_000 == 0:
        return f"{value // 1_000}K"
    return str(value)


def _capacity_display(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return format_capacity(value)
    if isinstance(value, str):
        return value
    return ""


def _parse_row_capacity(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        if value <= 0:
            raise ValueError("must be positive")
        return value
    if isinstance(value, str):
        return parse_capacity(value)
    raise ValueError("invalid capacity type")


def validate_model_rows(rows: Sequence[Mapping[str, Any]]) -> str | None:
    """Validate draft model rows, returning the first localized error or None."""
    seen: set[str] = set()
    for index, row in enumerate(rows, start=1):
        raw_id = row.get("id")
        model_id = raw_id.strip() if isinstance(raw_id, str) else ""
        if not model_id:
            return f"Model {index}: Model ID is required."
        if model_id in seen:
            return f"Model {index}: Model ID must be unique."
        seen.add(model_id)
        try:
            _parse_row_capacity(row.get("contextWindow"))
        except ValueError:
            return (
                f"Model {index}: Context window must be a positive count, "
                "like 131072, 256K, or 1M."
            )
        try:
            _parse_row_capacity(row.get("maxTokens"))
        except ValueError:
            return (
                f"Model {index}: Max output tokens must be a positive count, "
                "like 8192, 64K, or 1M."
            )
    return None


def normalize_model_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Normalize validated draft model rows into host-ready model objects."""
    normalized: list[dict[str, Any]] = []
    for row in rows:
        item: dict[str, Any] = {"id": str(row.get("id", "")).strip()}
        raw_name = row.get("name")
        if isinstance(raw_name, str) and raw_name.strip():
            item["name"] = raw_name.strip()
        cw = _parse_row_capacity(row.get("contextWindow"))
        if cw is not None:
            item["contextWindow"] = cw
        mt = _parse_row_capacity(row.get("maxTokens"))
        if mt is not None:
            item["maxTokens"] = mt
        raw_input = row.get("input")
        if isinstance(raw_input, Sequence) and not isinstance(raw_input, (str, bytes)):
            modalities = [m for m in raw_input if m in ("text", "image")]
            if modalities:
                item["input"] = modalities
        normalized.append(item)
    return normalized


def build_provider_profile(
    *,
    provider: str,
    display_name: str = "",
    api: str = "",
    base_url: str = "",
    models: Sequence[Mapping[str, Any]] | None = None,
    api_key_env: str | None = None,
    retry_mode: str = "default",
    expected_revision: int | None = None,
    create_only: bool = False,
) -> dict[str, Any]:
    """Build a ``llm.providers.configure`` payload without provider-level reasoning."""
    payload: dict[str, Any] = {"provider": provider}
    if display_name.strip():
        payload["displayName"] = display_name.strip()
    if api.strip():
        payload["api"] = api.strip()
    if base_url.strip():
        payload["baseURL"] = base_url.strip()
    if models is not None and len(models) > 0:
        payload["models"] = normalize_model_rows(models)
    if api_key_env:
        payload["apiKeyEnv"] = api_key_env
    if retry_mode in ("normal", "always"):
        payload["retryPolicy"] = {"mode": retry_mode}
    if expected_revision is not None:
        payload["expectedRevision"] = expected_revision
    if create_only:
        payload["createOnly"] = True
    return payload


def provider_target_label(provider: str, display_name: str) -> str:
    """Return the visible/accessible label for a provider target."""
    if not display_name or display_name == provider:
        return provider
    return f"{display_name} ({provider})"


def is_conflict_error(exc: Exception) -> bool:
    """Return True when *exc* represents a settings revision or create conflict."""
    if getattr(exc, "code", None) == "settings/conflict":
        return True
    lowered = str(exc).lower()
    return "settings/conflict" in lowered or "already exists" in lowered


def extract_error_message(exc: Exception) -> str:
    """Render an exception into user-facing error text."""
    if is_conflict_error(exc):
        return CONFLICT_MESSAGE
    message = str(exc).strip()
    return message or type(exc).__name__


@dataclass(frozen=True)
class CredentialStatus:
    """UI-safe credential description returned by the host."""

    configured: bool = False
    source: str | None = None
    writable: bool = True
    masked: str | None = None

    @classmethod
    def from_mapping(cls, raw: Any) -> CredentialStatus | None:
        if not isinstance(raw, Mapping):
            return None
        source = raw.get("source")
        masked = raw.get("masked")
        return cls(
            configured=bool(raw.get("configured", False)),
            source=str(source) if isinstance(source, str) else None,
            writable=bool(raw.get("writable", True)),
            masked=str(masked) if isinstance(masked, str) else None,
        )

    @property
    def is_stored(self) -> bool:
        return self.configured and self.source in ("stored", "file")


@dataclass
class ProviderRow:
    """Joined view of one provider directory entry, profile, and credential status."""

    provider: str
    display_name: str
    configured: bool
    active: bool
    removable: bool
    declared: bool = False
    default_base_url: str = ""
    base_url_env: tuple[str, ...] = ()
    native_auth_env: tuple[str, ...] = ()
    api_key_env: str | None = None
    api: str = ""
    base_url: str = ""
    models: list[dict[str, Any]] | None = None
    retry_mode: str = "default"
    error: str | None = None
    credential: CredentialStatus | None = None
    derived_credential: CredentialStatus | None = None
    credential_checks: dict[str, CredentialStatus] = field(default_factory=dict)

    @property
    def has_managed_credential(self) -> bool:
        """True only when the profile uses the page-derived writable stored ref."""
        return (
            self.api_key_env == derive_key_ref(self.provider)
            and self.credential is not None
            and self.credential.is_stored
            and self.credential.writable
        )

    @property
    def key_status_dot(self) -> Literal["configured", "missing", "none"]:
        """Status indicator matching DSH: green/red only when explicitly confirmed."""
        if self.credential is not None and self.credential.configured:
            return "configured"
        if (
            self.api_key_env is not None
            and self.credential is not None
            and not self.credential.configured
        ):
            return "missing"
        return "none"


@dataclass
class ModelsSnapshot:
    """Whole Models settings page snapshot."""

    rows: list[ProviderRow]
    revision: int = 0
    protocols: list[str] = field(default_factory=lambda: sorted(PROTOCOL_LABELS))
    writable: bool = True
    credential_error: str | None = None


@dataclass(frozen=True)
class SaveOutcome:
    """Outcome of the two-step settings + credential save operation."""

    ok: bool
    committed: bool = False
    credential_removed: bool = False
    revision: int | None = None
    error: str | None = None


@dataclass
class EditorDraft:
    """Mutable draft for editing an existing provider, adding a catalog one, or creating custom."""

    provider: str
    display_name: str
    api: str
    base_url: str
    default_base_url: str
    base_url_env: tuple[str, ...]
    declared: bool
    api_key_env: str | None
    native_auth_env: tuple[str, ...]
    opened_revision: int
    retry_mode: str = "default"
    models: list[dict[str, Any]] | None = None
    key_draft: str = ""
    reveal_key: bool = False
    clear_staged: bool = False
    credential_removed: bool = False
    committed: bool = False
    customized_open: bool = False
    busy: bool = False
    discovering: bool = False
    error: str | None = None
    discover_error: str | None = None

    @classmethod
    def from_row(
        cls,
        row: ProviderRow,
        *,
        revision: int,
        default_protocol: str,
    ) -> EditorDraft:
        """Create an editor draft initialized from a directory/configured row."""
        copied_models = (
            [dict(model) for model in row.models] if row.models is not None else None
        )
        return cls(
            provider=row.provider,
            display_name=row.display_name,
            api=row.api or (default_protocol if row.declared else ""),
            base_url=row.base_url,
            default_base_url=row.default_base_url,
            base_url_env=row.base_url_env,
            declared=row.declared,
            api_key_env=row.api_key_env,
            native_auth_env=row.native_auth_env,
            opened_revision=revision,
            retry_mode=row.retry_mode,
            models=copied_models,
            customized_open=row.declared and not copied_models,
        )

    @classmethod
    def custom_blank(
        cls,
        *,
        revision: int,
        default_protocol: str,
    ) -> EditorDraft:
        """Create an empty draft for a new Custom model API provider."""
        return cls(
            provider="",
            display_name="",
            api=default_protocol,
            base_url="",
            default_base_url="",
            base_url_env=(),
            declared=True,
            api_key_env=None,
            native_auth_env=(),
            opened_revision=revision,
            models=[],
            customized_open=True,
        )


def _adopt_candidate(candidate: Mapping[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {"id": str(candidate["id"])}
    name = candidate.get("name")
    if isinstance(name, str) and name:
        item["name"] = name
    for field_name in ("contextWindow", "maxTokens"):
        val = candidate.get(field_name)
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            item[field_name] = val
    modalities = candidate.get("inputModalities")
    if isinstance(modalities, Sequence) and not isinstance(modalities, (str, bytes)):
        cleaned = [m for m in modalities if m in ("text", "image")]
        if cleaned:
            item["input"] = cleaned
    return item


class ModelPickerState:
    """In-memory selection state for the searchable 'Choose models' modal."""

    def __init__(
        self,
        current_models: Sequence[Mapping[str, Any]],
        candidates: Sequence[Mapping[str, Any]],
    ) -> None:
        self.current_models = [dict(m) for m in current_models]
        seen: set[str] = set()
        deduped: list[dict[str, Any]] = []
        for candidate in candidates:
            raw_id = candidate.get("id")
            if not isinstance(raw_id, str) or not raw_id or raw_id in seen:
                continue
            seen.add(raw_id)
            deduped.append(dict(candidate))
        self.candidates = deduped
        self.query = ""
        self._configured_ids = {
            str(m.get("id", "")).strip()
            for m in self.current_models
            if str(m.get("id", "")).strip()
        }
        self._flipped: set[str] = set()

    def picked_by_default(self, model_id: str) -> bool:
        return not self._configured_ids or model_id in self._configured_ids

    def is_picked(self, model_id: str) -> bool:
        return self.picked_by_default(model_id) != (model_id in self._flipped)

    def toggle(self, model_id: str) -> None:
        if model_id in self._flipped:
            self._flipped.remove(model_id)
        else:
            self._flipped.add(model_id)

    def visible_candidates(self) -> list[dict[str, Any]]:
        needle = self.query.strip().lower()
        if not needle:
            return list(self.candidates)
        return [
            c
            for c in self.candidates
            if needle in str(c.get("id", "")).lower()
            or needle in str(c.get("name", "")).lower()
        ]

    def all_visible_picked(self) -> bool:
        visible = self.visible_candidates()
        return bool(visible) and all(self.is_picked(str(c["id"])) for c in visible)

    def toggle_visible(self) -> None:
        target = not self.all_visible_picked()
        for candidate in self.visible_candidates():
            mid = str(candidate["id"])
            if self.picked_by_default(mid) == target:
                self._flipped.discard(mid)
            else:
                self._flipped.add(mid)

    def adopted_models(self) -> list[dict[str, Any]]:
        listed = {str(c["id"]) for c in self.candidates}
        kept = [
            dict(m)
            for m in self.current_models
            if not (
                str(m.get("id", "")).strip() in listed
                and not self.is_picked(str(m.get("id", "")).strip())
            )
        ]
        kept_ids = {str(m.get("id", "")).strip() for m in kept}
        added = [
            _adopt_candidate(c)
            for c in self.candidates
            if self.is_picked(str(c["id"])) and str(c["id"]) not in kept_ids
        ]
        return kept + added

    def empties_list(self) -> bool:
        return bool(self.current_models) and not self.adopted_models()


class ModelsHostOperations:
    """Host-backed operations behind the Models settings section."""

    def __init__(self, contract: HostContract, principal: Principal) -> None:
        self.contract = contract
        self.principal = principal

    async def load_snapshot(self) -> ModelsSnapshot:
        """Load and join active routes, configurable directory, and credential status."""
        raw_providers = await self.contract.invoke(self.principal, "llm.providers.list")
        raw_dir = await self.contract.invoke(
            self.principal, "llm.configurableProviders.list"
        )
        registered_raw = (
            raw_providers.get("providers", [])
            if isinstance(raw_providers, Mapping)
            else []
        )
        active_ids: set[str] = set()
        registered_names: dict[str, str] = {}
        for entry in registered_raw:
            if not isinstance(entry, Mapping):
                continue
            pid = str(entry.get("id", "") or "")
            if pid:
                active_ids.add(pid)
                registered_names[pid] = str(entry.get("name", pid) or pid)

        dir_map = raw_dir if isinstance(raw_dir, Mapping) else {}
        dir_entries = dir_map.get("providers", [])
        configured_raw = dir_map.get("configured", {})
        configured_map = configured_raw if isinstance(configured_raw, Mapping) else {}
        revision_raw = dir_map.get("revision", 0)
        revision = (
            revision_raw
            if isinstance(revision_raw, int) and not isinstance(revision_raw, bool)
            else 0
        )
        protocols_raw = dir_map.get("protocols")
        protocols = (
            [str(p) for p in protocols_raw if isinstance(p, str) and p]
            if isinstance(protocols_raw, list) and protocols_raw
            else sorted(PROTOCOL_LABELS)
        )
        writable = bool(dir_map.get("writable", True))

        rows: list[ProviderRow] = []
        seen_ids: set[str] = set()
        inline_creds: dict[str, CredentialStatus] = {}

        if isinstance(dir_entries, list):
            for entry in dir_entries:
                if not isinstance(entry, Mapping):
                    continue
                pid = str(entry.get("provider", "") or "")
                if not pid or pid in seen_ids:
                    continue
                seen_ids.add(pid)
                cfg_raw = configured_map.get(pid)
                cfg = cfg_raw if isinstance(cfg_raw, Mapping) else None
                is_configured = cfg is not None
                api_key_env = (
                    str(cfg["apiKeyEnv"])
                    if cfg
                    and isinstance(cfg.get("apiKeyEnv"), str)
                    and cfg["apiKeyEnv"]
                    else None
                )
                if cfg and api_key_env:
                    inline = CredentialStatus.from_mapping(cfg.get("credentialStatus"))
                    if inline is not None:
                        inline_creds[api_key_env] = inline

                native_raw = entry.get("nativeAuth")
                native_env_raw = (
                    native_raw.get("env", ()) if isinstance(native_raw, Mapping) else ()
                )
                native_env = tuple(
                    str(v) for v in native_env_raw if isinstance(v, str) and v
                )
                base_env_raw = entry.get("baseURLEnv", ())
                base_env = (
                    tuple(str(v) for v in base_env_raw if isinstance(v, str) and v)
                    if isinstance(base_env_raw, Sequence)
                    and not isinstance(base_env_raw, (str, bytes))
                    else ()
                )
                models_raw = cfg.get("models") if cfg else None
                models_copy = (
                    [dict(m) for m in models_raw if isinstance(m, Mapping)]
                    if isinstance(models_raw, list)
                    else None
                )
                policy_raw = cfg.get("retryPolicy") if cfg else None
                retry_mode = (
                    str(policy_raw.get("mode", "default"))
                    if isinstance(policy_raw, Mapping)
                    else "default"
                )
                rows.append(
                    ProviderRow(
                        provider=pid,
                        display_name=str(entry.get("displayName", pid) or pid),
                        configured=is_configured,
                        active=pid in active_ids,
                        removable=is_configured,
                        declared=bool(entry.get("declared", False)),
                        default_base_url=str(entry.get("defaultBaseURL", "") or ""),
                        base_url_env=base_env,
                        native_auth_env=native_env,
                        api_key_env=api_key_env,
                        api=str(cfg.get("api", "") or "") if cfg else "",
                        base_url=str(cfg.get("baseURL", "") or "") if cfg else "",
                        models=models_copy,
                        retry_mode=retry_mode,
                        error=(
                            str(entry["error"])
                            if isinstance(entry.get("error"), str)
                            else None
                        ),
                    )
                )

        for pid, display_name in registered_names.items():
            if pid in seen_ids:
                continue
            rows.append(
                ProviderRow(
                    provider=pid,
                    display_name=display_name,
                    configured=True,
                    active=True,
                    removable=False,
                )
            )

        refs = _collect_describe_refs(rows)
        described, credential_error = await self._describe_credentials(refs)
        for ref, status in inline_creds.items():
            described.setdefault(ref, status)

        for row in rows:
            if row.api_key_env is not None:
                row.credential = described.get(row.api_key_env)
                check_refs: Sequence[str] = (row.api_key_env,)
            else:
                row.derived_credential = described.get(derive_key_ref(row.provider))
                check_refs = row.native_auth_env
            row.credential_checks = {
                ref: described[ref] for ref in check_refs if ref in described
            }

        return ModelsSnapshot(
            rows=rows,
            revision=revision,
            protocols=protocols,
            writable=writable,
            credential_error=credential_error,
        )

    async def _describe_credentials(
        self, refs: list[str]
    ) -> tuple[dict[str, CredentialStatus], str | None]:
        described: dict[str, CredentialStatus] = {}
        credential_error: str | None = None
        for idx in range(0, len(refs), 64):
            chunk = refs[idx : idx + 64]
            try:
                raw = await self.contract.invoke(
                    self.principal, "credentials.describe", {"refs": chunk}
                )
            except Exception as exc:  # noqa: BLE001 - degrades credential badges only
                credential_error = extract_error_message(exc)
                break
            creds_map = raw.get("credentials") if isinstance(raw, Mapping) else None
            if isinstance(creds_map, Mapping):
                for ref, info in creds_map.items():
                    parsed = CredentialStatus.from_mapping(info)
                    if parsed is not None:
                        described[str(ref)] = parsed
        return described, credential_error

    async def save_provider(
        self,
        payload: Mapping[str, Any],
        *,
        api_key: str = "",
        clear_credential_ref: str | None = None,
        already_committed: bool = False,
        credential_already_removed: bool = False,
    ) -> SaveOutcome:
        """Persist profile and credential changes with DSH retryable ordering."""
        credential_removed = credential_already_removed
        committed = already_committed
        new_revision: int | None = None

        if clear_credential_ref and not credential_removed:
            try:
                await self.contract.invoke(
                    self.principal,
                    "credentials.unset",
                    {"ref": clear_credential_ref},
                )
            except Exception as exc:  # noqa: BLE001 - surfaced inline
                return SaveOutcome(
                    ok=False,
                    committed=committed,
                    credential_removed=False,
                    error=extract_error_message(exc),
                )
            credential_removed = True

        if not committed:
            try:
                res = await self.contract.invoke(
                    self.principal, "llm.providers.configure", dict(payload)
                )
            except Exception as exc:  # noqa: BLE001 - surfaced inline
                return SaveOutcome(
                    ok=False,
                    committed=False,
                    credential_removed=credential_removed,
                    error=extract_error_message(exc),
                )
            committed = True
            if isinstance(res, Mapping):
                rev = res.get("revision")
                if isinstance(rev, int) and not isinstance(rev, bool):
                    new_revision = rev

        trimmed_key = api_key.strip()
        if trimmed_key:
            key_ref = str(
                payload.get("apiKeyEnv") or derive_key_ref(str(payload["provider"]))
            )
            try:
                await self.contract.invoke(
                    self.principal,
                    "credentials.set",
                    {"ref": key_ref, "value": trimmed_key},
                )
            except Exception as exc:  # noqa: BLE001 - surfaced inline
                return SaveOutcome(
                    ok=False,
                    committed=True,
                    credential_removed=credential_removed,
                    revision=new_revision,
                    error=extract_error_message(exc),
                )

        return SaveOutcome(
            ok=True,
            committed=True,
            credential_removed=credential_removed,
            revision=new_revision,
        )

    async def remove_provider(
        self,
        row: ProviderRow,
        *,
        expected_revision: int | None = None,
    ) -> str | None:
        """Remove a provider configuration and its page-managed credential if any."""
        if row.has_managed_credential:
            try:
                await self.contract.invoke(
                    self.principal,
                    "credentials.unset",
                    {"ref": derive_key_ref(row.provider)},
                )
            except Exception as exc:  # noqa: BLE001 - keeps row intact for retry
                return extract_error_message(exc)
        params: dict[str, Any] = {"provider": row.provider}
        if expected_revision is not None:
            params["expectedRevision"] = expected_revision
        try:
            await self.contract.invoke(self.principal, "llm.providers.remove", params)
        except Exception as exc:  # noqa: BLE001 - surfaced in dialog
            return extract_error_message(exc)
        return None

    async def discover_models(self, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Query the host discovery seam and deduplicate candidates by model id."""
        raw = await self.contract.invoke(
            self.principal, "llm.discoverModels", dict(params)
        )
        items = raw.get("models", []) if isinstance(raw, Mapping) else []
        seen: set[str] = set()
        models: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, Mapping):
                continue
            mid = item.get("id")
            if not isinstance(mid, str) or not mid or mid in seen:
                continue
            seen.add(mid)
            models.append(dict(item))
        return models


def _collect_describe_refs(rows: Sequence[ProviderRow]) -> list[str]:
    refs: list[str] = []
    seen: set[str] = set()
    for row in rows:
        candidates = (
            [row.api_key_env]
            if row.api_key_env
            else [derive_key_ref(row.provider), *row.native_auth_env]
        )
        for ref in candidates:
            if ref and _REF_RE.fullmatch(ref) and ref not in seen:
                seen.add(ref)
                refs.append(ref)
    return refs


def _lookup_cred_status(
    row: ProviderRow | None, ref: str, api_key_env: str | None
) -> CredentialStatus | None:
    if row is None:
        return None
    return row.credential_checks.get(ref) or (
        row.credential if ref == api_key_env else None
    )


def _stored_clear_ref(draft: EditorDraft, row: ProviderRow | None) -> str | None:
    """Return the first writable stored credential ref eligible for Clear."""
    if row is None:
        return None
    refs = (
        [draft.api_key_env]
        if draft.api_key_env
        else [
            ref
            for ref in draft.native_auth_env
            if ref not in draft.base_url_env and "oauth" not in ref.lower()
        ]
    )
    for ref in refs:
        info = _lookup_cred_status(row, ref, draft.api_key_env)
        if info is not None and info.is_stored and info.writable:
            return ref
    return None


def _effective_key_meta(
    draft: EditorDraft,
    row: ProviderRow | None,
) -> tuple[str | None, str | None, bool, str | None, str | None]:
    """Compute (hint, saved_masked, can_clear, auth_help, placeholder_hint)."""
    clears_derived = (
        draft.clear_staged
        and not draft.declared
        and draft.api_key_env == derive_key_ref(draft.provider)
    )
    named_ref = None if clears_derived else draft.api_key_env
    auth_refs = (
        [ref for ref in draft.native_auth_env if ref not in draft.base_url_env]
        if named_ref is None
        else [named_ref]
    )
    visible_refs = [ref for ref in auth_refs if "oauth" not in ref.lower()]
    key_hint = visible_refs[0] if visible_refs else None

    detected_ref: str | None = None
    detected_info: CredentialStatus | None = None
    for ref in auth_refs:
        info = _lookup_cred_status(row, ref, named_ref)
        if info is not None and info.configured:
            detected_ref = ref
            detected_info = info
            break

    all_missing = bool(auth_refs)
    for ref in auth_refs:
        info = _lookup_cred_status(row, ref, named_ref)
        if info is None or info.configured:
            all_missing = False
            break
    saved_cred = (
        detected_info is not None
        and detected_info.is_stored
        and detected_ref in visible_refs
    )
    saved_masked = detected_info.masked if saved_cred and detected_info else None
    can_clear = bool(
        saved_cred and detected_info is not None and detected_info.writable
    )

    hint: str | None = None
    if draft.credential_removed:
        hint = (
            "Key cleared. Apply again to finish settings; "
            "this deletion cannot be undone."
        )
    elif draft.key_draft:
        if saved_cred:
            hint = "Apply to replace the saved API key."
    elif draft.clear_staged:
        hint = (
            f"Apply to clear the saved API key. Environment authentication will be used ({key_hint})."
            if key_hint
            else "Apply to clear the saved API key and use environment authentication."
        )
    elif key_hint is not None:
        if saved_cred:
            hint = "Use the existing saved API key."
        elif detected_ref is not None:
            hint = (
                f"Env var detected. ({detected_ref})"
                if detected_ref in visible_refs
                else "Env var detected."
            )
        elif all_missing:
            hint = f"Env var not detected. Enter an API key, or configure {key_hint} in your env."
        else:
            hint = "Environment credential status has not been confirmed."

    auth_help = (
        "Saved credentials are used first. Environment fallbacks shown here, in order: "
        f"{' / '.join(visible_refs)}."
        if visible_refs
        else None
    )
    return hint, saved_masked, can_clear, auth_help, key_hint


def open_model_picker_dialog(
    current_models: Sequence[Mapping[str, Any]],
    candidates: Sequence[Mapping[str, Any]],
    *,
    on_adopt: Callable[[list[dict[str, Any]]], Any],
) -> ui.dialog:
    """Open the searchable DSH-parity 'Choose models' modal."""
    picker = ModelPickerState(current_models, candidates)
    dialog = ui.dialog()

    with (
        dialog,
        ui.card().classes(
            "w-[520px] max-w-[92vw] mth-elevated rounded-2xl p-4 gap-3 shadow-none"
        ),
    ):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Choose models").classes("text-sm font-semibold mth-ink-primary")
            ui.button(icon="close", on_click=dialog.close).props(
                "dense flat round size=xs aria-label=Close"
            ).classes("mth-ink-muted")

        ui.label(
            "These are the models this provider has available. "
            "Checked models make up the list."
        ).classes("text-xs mth-ink-secondary")

        toolbar = ui.row().classes("w-full items-center gap-2")
        list_host = ui.scroll_area().classes("w-full h-64 mth-recessed rounded-xl p-2")
        footer = ui.row().classes("w-full items-center justify-end gap-2")

        def _on_check(mid: str) -> None:
            picker.toggle(mid)
            _sync_buttons()

        def _render_body() -> None:
            list_host.clear()
            visible = picker.visible_candidates()
            all_picked = picker.all_visible_picked()
            toggle_btn.set_text("Deselect all" if all_picked else "Select all")
            toggle_btn.set_enabled(bool(visible))
            with list_host:
                if not visible:
                    ui.label("No matching models.").classes("text-xs mth-ink-muted p-2")
                else:
                    for candidate in visible:
                        mid = str(candidate["id"])
                        ui.checkbox(
                            text=mid,
                            value=picker.is_picked(mid),
                            on_change=lambda _e, m=mid: _on_check(m),
                        ).props("dense").classes("w-full text-xs mth-font-mono")

        def _sync_buttons() -> None:
            empties = picker.empties_list()
            adopt_btn.set_enabled(not empties)
            toggle_btn.set_text(
                "Deselect all" if picker.all_visible_picked() else "Select all"
            )
            empty_warn.set_visibility(empties)

        def _on_search(event: Any) -> None:
            picker.query = str(event.value or "")
            _render_body()

        def _on_toggle_visible() -> None:
            picker.toggle_visible()
            _render_body()
            _sync_buttons()

        with toolbar:
            search_in = (
                ui.input(placeholder="Search models", value=picker.query)
                .props('dense outlined aria-label="Search models"')
                .classes("flex-grow text-xs")
            )
            search_in.on_value_change(_on_search)
            toggle_btn = (
                ui.button("Select all", on_click=_on_toggle_visible)
                .props("dense flat no-caps size=sm")
                .classes("mth-btn-neutral px-2 text-xs")
            )

        empty_warn = ui.label("Keep at least one model checked.").classes(
            "text-[11px] mth-ink-warn"
        )
        empty_warn.set_visibility(False)

        with footer:
            ui.button("Cancel", on_click=dialog.close).props(
                "dense flat no-caps size=sm"
            ).classes("mth-btn-neutral px-3 text-xs")

            def _apply_pick() -> None:
                adopted = picker.adopted_models()
                dialog.close()
                on_adopt(adopted)

            adopt_btn = (
                ui.button("Update list", on_click=_apply_pick)
                .props("dense unelevated no-caps size=sm")
                .classes("mth-btn-accent px-3 text-xs")
            )

        _render_body()
        _sync_buttons()

    dialog.open()
    return dialog


@dataclass
class _DeleteDialogRefs:
    """Widget references for the active delete confirmation modal."""

    dialog: ui.dialog
    err_label: ui.label
    cancel_btn: ui.button
    confirm_btn: ui.button


class ModelsSectionView:
    """Interactive Models settings section matching DeepSeek Harness UI/UX."""

    def __init__(
        self,
        container: ui.column,
        host: ModelsHostOperations,
        *,
        on_providers_changed: Callable[[], Any] | None = None,
        auto_load: bool = True,
    ) -> None:
        self.container = container
        self.host = host
        self.on_providers_changed = on_providers_changed
        self.snapshot: ModelsSnapshot | None = None
        self.load_error: str | None = None
        self.loading = True
        self.saved_label: str | None = None

        self.editing_provider: str | None = None
        self.edit_draft: EditorDraft | None = None
        self.add_open = False
        self.add_mode: Literal["catalog", "custom"] = "catalog"
        self.catalog_draft: EditorDraft | None = None
        self.custom_draft: EditorDraft | None = None

        self.delete_target: ProviderRow | None = None
        self.deleting = False
        self.delete_error: str | None = None
        self._delete_refs: _DeleteDialogRefs | None = None

        self.render()
        if auto_load:
            schedule_once(self.load)

    @property
    def switch_locked(self) -> bool:
        """True while either add-panel draft has a save or discovery in flight."""
        for draft in (self.catalog_draft, self.custom_draft):
            if draft is not None and (draft.busy or draft.discovering):
                return True
        return False

    async def load(self) -> None:
        """Fetch the joined provider/credential snapshot and re-render."""
        self.loading = True
        try:
            snap = await self.host.load_snapshot()
        except Exception as exc:  # noqa: BLE001 - surfaced as retryable load error
            self.load_error = extract_error_message(exc)
            self.loading = False
            self.render()
            return
        self.snapshot = snap
        self.load_error = None
        self.loading = False
        self.render()

    def _row_for(self, provider: str) -> ProviderRow | None:
        if self.snapshot is None:
            return None
        return next(
            (row for row in self.snapshot.rows if row.provider == provider),
            None,
        )

    def _default_protocol(self) -> str:
        if self.snapshot and self.snapshot.protocols:
            if "openai-completions" in self.snapshot.protocols:
                return "openai-completions"
            return self.snapshot.protocols[0]
        return "openai-completions"

    def _addable_rows(self) -> list[ProviderRow]:
        if self.snapshot is None:
            return []
        return [row for row in self.snapshot.rows if not row.configured]

    def open_add(self) -> None:
        """Open the two-mode Add model provider card (one active card at a time)."""
        if self.snapshot is None or not self.snapshot.writable:
            return
        addable = self._addable_rows()
        self.saved_label = None
        self.editing_provider = None
        self.edit_draft = None
        self.add_open = True
        self.add_mode = "catalog" if addable else "custom"
        self.catalog_draft = (
            EditorDraft.from_row(
                addable[0],
                revision=self.snapshot.revision,
                default_protocol=self._default_protocol(),
            )
            if addable
            else None
        )
        self.custom_draft = EditorDraft.custom_blank(
            revision=self.snapshot.revision,
            default_protocol=self._default_protocol(),
        )
        self.render()

    def set_add_mode(self, mode: Literal["catalog", "custom"]) -> None:
        """Switch between catalog and custom add modes without discarding drafts."""
        if self.switch_locked or self.snapshot is None:
            return
        addable = self._addable_rows()
        if mode == "catalog" and not addable:
            return
        if mode == "custom" and not self.snapshot.protocols:
            return
        self.add_mode = mode
        if mode == "catalog" and self.catalog_draft is None:
            self.catalog_draft = EditorDraft.from_row(
                addable[0],
                revision=self.snapshot.revision,
                default_protocol=self._default_protocol(),
            )
        self.render()

    def select_catalog_provider(self, provider_id: str) -> None:
        """Switch the catalog add draft to another dormant provider."""
        if self.snapshot is None or (
            self.catalog_draft is not None
            and self.catalog_draft.provider == provider_id
        ):
            return
        picked = next(
            (row for row in self._addable_rows() if row.provider == provider_id),
            None,
        )
        if picked is None:
            return
        self.catalog_draft = EditorDraft.from_row(
            picked,
            revision=self.snapshot.revision,
            default_protocol=self._default_protocol(),
        )
        self.render()

    def open_edit(self, provider: str) -> None:
        """Toggle the inline editor for one configured provider row."""
        if self.snapshot is None:
            return
        self.saved_label = None
        self.add_open = False
        self.catalog_draft = None
        self.custom_draft = None
        if self.editing_provider == provider:
            self.editing_provider = None
            self.edit_draft = None
        else:
            row = self._row_for(provider)
            if row is None:
                return
            self.editing_provider = provider
            self.edit_draft = EditorDraft.from_row(
                row,
                revision=self.snapshot.revision,
                default_protocol=self._default_protocol(),
            )
        self.render()

    def close_card(self) -> None:
        """Discard active add/edit drafts and collapse the card."""
        self.editing_provider = None
        self.edit_draft = None
        self.add_open = False
        self.catalog_draft = None
        self.custom_draft = None
        self.render()

    def toggle_secret_visibility(self, draft: EditorDraft) -> None:
        """Toggle visibility of a non-empty typed API key draft."""
        draft.reveal_key = not draft.reveal_key
        self.render()

    def stage_clear_key(self, draft: EditorDraft) -> None:
        """Stage deletion of the currently saved API key."""
        draft.clear_staged = True
        draft.key_draft = ""
        draft.reveal_key = False
        draft.error = None
        self.render()

    def add_model_row(self, draft: EditorDraft) -> None:
        """Append a blank manual model row to the editor draft."""
        if draft.models is None:
            draft.models = []
        draft.models.append({"id": ""})
        draft.customized_open = True
        self.render()

    def remove_model_row(self, draft: EditorDraft, index: int) -> None:
        """Remove a model row immediately by index."""
        if draft.models is not None and 0 <= index < len(draft.models):
            draft.models.pop(index)
            self.render()

    def restore_default_models(self, draft: EditorDraft) -> None:
        """Clear customized model overrides on a built-in catalog lane."""
        draft.models = None
        draft.discover_error = None
        self.render()

    def _clear_ref_for(self, draft: EditorDraft, row: ProviderRow | None) -> str | None:
        if not draft.clear_staged:
            return None
        return _stored_clear_ref(draft, row)

    def _draft_validation_error(
        self, draft: EditorDraft, *, is_custom: bool
    ) -> str | None:
        key_err = validate_api_key(draft.key_draft)
        if key_err is not None:
            return key_err
        needs_key_now = (
            protocol_needs_key(draft.api)
            and draft.api_key_env is None
            and not draft.key_draft.strip()
        )
        if needs_key_now:
            return "Enter an API key to continue."
        if draft.committed:
            return None
        taken = {row.provider for row in (self.snapshot.rows if self.snapshot else [])}
        if is_custom:
            if not draft.provider:
                return "Provider ID is required."
            route_err = validate_route_id(draft.provider, taken)
            if route_err is not None:
                return route_err
        effective_base = draft.base_url.strip() or draft.default_base_url
        if draft.declared or draft.base_url.strip():
            if not effective_base:
                return "A custom provider needs a base URL."
            if not is_http_url(effective_base):
                return "Enter a valid HTTP or HTTPS URL."
        if draft.declared and not draft.api.strip():
            return "Select an API protocol."
        if draft.declared and not (draft.models or []):
            return "A custom provider needs at least one model."
        if draft.models is not None:
            return validate_model_rows(draft.models)
        return None

    async def fetch_available_models(
        self, draft: EditorDraft, *, is_custom: bool = False
    ) -> None:
        """Probe the host for candidate models and open the 'Choose models' picker."""
        draft.discovering = True
        draft.discover_error = None
        self.render()
        probe: dict[str, Any] = {}
        if not is_custom and draft.provider:
            probe["provider"] = draft.provider
        effective_base = draft.base_url.strip() or draft.default_base_url
        if effective_base:
            probe["baseURL"] = effective_base
        if draft.api.strip():
            probe["api"] = draft.api.strip()
        if draft.key_draft.strip():
            probe["apiKey"] = draft.key_draft.strip()
        try:
            candidates = await self.host.discover_models(probe)
        except Exception as exc:  # noqa: BLE001 - inline discovery error
            draft.discovering = False
            draft.discover_error = extract_error_message(exc)
            self.render()
            return
        draft.discovering = False
        if not candidates:
            draft.discover_error = "The provider listed no models. Add them by hand."
            self.render()
            return
        self.render()

        def _adopt(adopted: list[dict[str, Any]]) -> None:
            draft.models = adopted
            draft.customized_open = True
            draft.discover_error = None
            self.render()

        open_model_picker_dialog(draft.models or [], candidates, on_adopt=_adopt)

    async def submit_editor(
        self, draft: EditorDraft, *, is_custom: bool = False
    ) -> None:
        """Persist profile + key changes using DSH's two-step retryable order."""
        validation_err = self._draft_validation_error(draft, is_custom=is_custom)
        if validation_err is not None:
            draft.error = validation_err
            self.render()
            return

        row = None if is_custom else self._row_for(draft.provider)
        clears_derived = (
            draft.clear_staged
            and not draft.declared
            and draft.api_key_env == derive_key_ref(draft.provider)
        )
        next_api_key_env: str | None
        if clears_derived:
            next_api_key_env = None
        elif draft.api_key_env:
            next_api_key_env = draft.api_key_env
        elif draft.key_draft.strip():
            next_api_key_env = derive_key_ref(draft.provider)
        else:
            next_api_key_env = None

        effective_base = (
            draft.base_url.strip() or draft.default_base_url
            if draft.declared
            else draft.base_url.strip()
        )
        payload = build_provider_profile(
            provider=draft.provider,
            display_name=draft.display_name if draft.declared else "",
            api=draft.api if draft.declared else "",
            base_url=effective_base,
            models=draft.models,
            api_key_env=next_api_key_env,
            retry_mode=draft.retry_mode,
            expected_revision=draft.opened_revision,
            create_only=is_custom,
        )
        clear_ref = self._clear_ref_for(draft, row)

        draft.busy = True
        draft.error = None
        self.render()

        outcome = await self.host.save_provider(
            payload,
            api_key=draft.key_draft,
            clear_credential_ref=clear_ref,
            already_committed=draft.committed,
            credential_already_removed=draft.credential_removed,
        )
        draft.busy = False
        draft.committed = outcome.committed
        draft.credential_removed = outcome.credential_removed
        if outcome.revision is not None:
            draft.opened_revision = outcome.revision
        if not outcome.ok:
            draft.error = outcome.error
            self.render()
            return

        saved_name = provider_target_label(
            draft.provider, draft.display_name or draft.provider
        )
        self.close_card()
        await self.load()
        updated_row = self._row_for(draft.provider)
        if updated_row is not None:
            saved_name = provider_target_label(
                updated_row.provider, updated_row.display_name
            )
        self.saved_label = f"Saved {saved_name}."
        self.render()
        await self._notify_providers_changed()

    async def _notify_providers_changed(self) -> None:
        if self.on_providers_changed is not None:
            maybe = self.on_providers_changed()
            if asyncio.iscoroutine(maybe):
                await maybe

    def open_delete_dialog(self, row: ProviderRow) -> None:
        """Open the confirmation modal for removing a configured provider."""
        self.saved_label = None
        self.delete_target = row
        self.delete_error = None
        self.deleting = False
        self._show_delete_dialog(row)

    def _close_delete_dialog(self) -> None:
        if self.deleting:
            return
        if self._delete_refs is not None:
            self._delete_refs.dialog.close()
            self._delete_refs = None
        self.delete_target = None
        self.delete_error = None

    def _show_delete_dialog(self, target: ProviderRow) -> None:
        label = provider_target_label(target.provider, target.display_name)
        desc = (
            f"Deleting {label} removes its configuration and stored API key."
            if target.has_managed_credential
            else f"Deleting {label} removes its configuration. Any credential it uses "
            "is managed elsewhere and will be kept."
        )
        dialog = ui.dialog()
        with (
            dialog,
            ui.card().classes(
                "w-[460px] max-w-[92vw] mth-elevated rounded-2xl p-4 gap-3 shadow-none"
            ),
        ):
            ui.label(f"Delete {label}?").classes(
                "text-sm font-semibold mth-ink-primary"
            )
            ui.label(desc).classes("text-xs mth-ink-secondary")
            err_label = ui.label("").classes("text-xs mth-ink-danger")
            err_label.set_visibility(False)

            with ui.row().classes("w-full justify-end gap-2"):
                cancel_btn = (
                    ui.button("Cancel", on_click=self._close_delete_dialog)
                    .props("dense flat no-caps size=sm")
                    .classes("mth-btn-neutral px-3 text-xs")
                )
                confirm_btn = (
                    ui.button(
                        f"Delete {label}",
                        on_click=self.confirm_delete,
                    )
                    .props("dense unelevated no-caps size=sm color=negative")
                    .classes("px-3 text-xs")
                )
        self._delete_refs = _DeleteDialogRefs(
            dialog=dialog,
            err_label=err_label,
            cancel_btn=cancel_btn,
            confirm_btn=confirm_btn,
        )
        dialog.open()

    async def confirm_delete(self) -> None:
        """Execute provider removal (managed credential first, then profile)."""
        if self.delete_target is None or self.deleting:
            return
        label = provider_target_label(
            self.delete_target.provider, self.delete_target.display_name
        )
        self.deleting = True
        refs = self._delete_refs
        if refs is not None:
            refs.cancel_btn.set_enabled(False)
            refs.confirm_btn.set_enabled(False)
            refs.confirm_btn.set_text(f"Deleting {label}…")
            refs.err_label.set_visibility(False)

        failure = await self.host.remove_provider(
            self.delete_target,
            expected_revision=(self.snapshot.revision if self.snapshot else None),
        )
        self.deleting = False
        if failure is not None:
            self.delete_error = failure
            if refs is not None:
                refs.err_label.set_text(failure)
                refs.err_label.set_visibility(True)
                refs.cancel_btn.set_enabled(True)
                refs.confirm_btn.set_enabled(True)
                refs.confirm_btn.set_text(f"Delete {label}")
            return

        if refs is not None:
            refs.dialog.close()
            self._delete_refs = None
        if self.editing_provider == self.delete_target.provider:
            self.editing_provider = None
            self.edit_draft = None
        self.delete_target = None
        self.delete_error = None
        await self.load()
        await self._notify_providers_changed()

    def render(self) -> None:
        """Render the complete Models settings section into ``self.container``."""
        self.container.clear()
        with self.container:
            ui.label("Models").classes("text-sm font-semibold mth-ink-primary")
            ui.label(
                "Enter your API keys to use models from the following providers."
            ).classes("text-[11px] mth-ink-secondary pb-2")

            if self.load_error is not None:
                ui.label(
                    f"Loading the provider directory failed: {self.load_error}"
                ).classes("text-xs mth-ink-danger")
                ui.button("Retry", on_click=self.load).props(
                    "dense flat no-caps size=sm"
                ).classes("mth-btn-neutral px-3 text-xs")
                return

            if self.snapshot is None:
                ui.label("Loading providers…").classes("text-xs mth-ink-muted")
                return

            snap = self.snapshot
            if not snap.writable:
                ui.label(
                    "The settings document is read-only in this deployment."
                ).classes("text-xs mth-ink-warn pb-1")

            if snap.credential_error is not None:
                ui.label(
                    f"Could not read credential status: {snap.credential_error}"
                ).classes("text-xs mth-ink-warn pb-1")

            if self.saved_label is not None:
                ui.label(self.saved_label).classes(
                    "text-xs mth-ink-pass font-medium pb-1"
                )

            configured = [row for row in snap.rows if row.configured]
            self._render_provider_rows(configured, snap)
            self._render_add_block(snap)

    def _render_provider_rows(
        self, configured: Sequence[ProviderRow], snap: ModelsSnapshot
    ) -> None:
        if not configured:
            with ui.card().classes(
                "w-full mth-recessed rounded-2xl p-3.5 gap-1 shadow-none"
            ):
                ui.label("No model providers configured").classes(
                    "text-xs font-semibold mth-ink-primary"
                )
                ui.label(
                    "Use Add model provider below to configure a built-in provider or "
                    "connect a custom API endpoint."
                ).classes("text-[11px] mth-ink-secondary")
            return

        with ui.column().classes("w-full gap-2"):
            for row in configured:
                is_open = (
                    not self.add_open
                    and self.editing_provider == row.provider
                    and self.edit_draft is not None
                )
                with ui.card().classes(
                    "w-full mth-recessed rounded-2xl p-3 gap-2 shadow-none"
                ):
                    with ui.row().classes("w-full items-center justify-between"):
                        with ui.row().classes("items-center gap-2"):
                            ui.label(row.display_name).classes(
                                "text-xs font-semibold mth-ink-primary"
                            )
                            if row.declared:
                                ui.label("Custom").classes(
                                    "text-[10px] mth-badge-neutral px-1.5 py-0.5 rounded"
                                )
                            dot_kind = row.key_status_dot
                            if dot_kind == "configured":
                                ui.icon("circle", size="8px").props(
                                    'aria-label="API key configured"'
                                ).classes("mth-ink-pass").tooltip("API key configured")
                            elif dot_kind == "missing":
                                ui.icon("circle", size="8px").props(
                                    'aria-label="API key missing"'
                                ).classes("mth-ink-danger").tooltip("API key missing")
                        with ui.row().classes("items-center gap-1.5"):
                            edit_label = provider_target_label(
                                row.provider, row.display_name
                            )
                            ui.button(
                                "Edit",
                                on_click=lambda _e, p=row.provider: self.open_edit(p),
                            ).props(
                                f'dense flat no-caps size=sm aria-label="Edit {edit_label}"'
                            ).classes("mth-btn-neutral px-2.5 text-xs")
                            if row.removable:
                                del_btn = (
                                    ui.button(
                                        "Delete",
                                        on_click=lambda _e, r=row: (
                                            self.open_delete_dialog(r)
                                        ),
                                    )
                                    .props(
                                        f'dense flat no-caps size=sm aria-label="Delete {edit_label}"'
                                    )
                                    .classes("mth-ink-danger px-2.5 text-xs")
                                )
                                del_btn.set_enabled(snap.writable)

                    if row.error:
                        ui.label(row.error).classes("text-[11px] mth-ink-danger")
                    if is_open:
                        assert self.edit_draft is not None
                        self._render_editor_card(
                            self.edit_draft,
                            snap,
                            row=row,
                            hide_title=False,
                            is_custom=False,
                        )

    def _render_add_block(self, snap: ModelsSnapshot) -> None:
        addable = self._addable_rows()
        catalog_enabled = bool(addable)
        custom_enabled = bool(snap.protocols)

        if not self.add_open:
            add_btn = (
                ui.button(
                    "Add model provider",
                    icon="add",
                    on_click=self.open_add,
                )
                .props("dense unelevated no-caps")
                .classes("w-full mth-btn-neutral py-2 text-xs rounded-xl mt-2")
            )
            add_btn.set_enabled(snap.writable and (catalog_enabled or custom_enabled))
            return

        with ui.card().classes(
            "w-full mth-elevated rounded-2xl p-3.5 gap-3 mt-2 shadow-none"
        ):
            ui.label("How to add").classes("text-xs font-semibold mth-ink-primary")
            with ui.row().classes("w-full gap-2"):
                cat_btn = (
                    ui.button(
                        "Third-party model provider",
                        on_click=lambda: self.set_add_mode("catalog"),
                    )
                    .props("dense flat no-caps size=sm")
                    .classes(
                        "mth-btn-accent px-3 text-xs"
                        if self.add_mode == "catalog"
                        else "mth-btn-neutral px-3 text-xs"
                    )
                )
                cat_btn.set_enabled(catalog_enabled and not self.switch_locked)
                if not catalog_enabled:
                    cat_btn.tooltip("Every catalog provider is already configured.")

                cust_btn = (
                    ui.button(
                        "Custom model API",
                        on_click=lambda: self.set_add_mode("custom"),
                    )
                    .props("dense flat no-caps size=sm")
                    .classes(
                        "mth-btn-accent px-3 text-xs"
                        if self.add_mode == "custom"
                        else "mth-btn-neutral px-3 text-xs"
                    )
                )
                cust_btn.set_enabled(custom_enabled and not self.switch_locked)
                if not custom_enabled:
                    cust_btn.tooltip("No API protocol is available to declare.")

            ui.label(
                "Pick OpenAI, Anthropic, Kimi, or another provider from the built-in "
                "catalog and enter its API key."
                if self.add_mode == "catalog"
                else "Connect a relay, a self-hosted server, or any other OpenAI-, "
                "Anthropic-, or Gemini-compatible endpoint by its base URL, protocol, "
                "and models."
            ).classes("text-[11px] mth-ink-secondary")

            if self.add_mode == "catalog":
                assert self.catalog_draft is not None
                options = {r.provider: r.display_name for r in addable}
                with ui.row().classes("w-full items-center justify-between gap-2"):
                    ui.label("Provider").classes("text-xs font-medium mth-ink-primary")
                    prov_sel = (
                        ui.select(
                            options=options,
                            value=self.catalog_draft.provider,
                            on_change=lambda e: self.select_catalog_provider(
                                str(e.value)
                            ),
                        )
                        .props('dense outlined options-dense aria-label="Provider"')
                        .classes("w-56 text-xs mth-font-mono")
                    )
                    prov_sel.set_enabled(not self.catalog_draft.busy)

                self._render_editor_card(
                    self.catalog_draft,
                    snap,
                    row=self._row_for(self.catalog_draft.provider),
                    hide_title=True,
                    is_custom=False,
                )
            else:
                assert self.custom_draft is not None
                self._render_editor_card(
                    self.custom_draft,
                    snap,
                    row=None,
                    hide_title=True,
                    is_custom=True,
                )

    def _render_editor_card(
        self,
        draft: EditorDraft,
        snap: ModelsSnapshot,
        *,
        row: ProviderRow | None,
        hide_title: bool,
        is_custom: bool,
    ) -> None:
        disabled = not snap.writable or draft.busy
        with ui.column().classes("w-full gap-2.5 pt-1"):
            if not hide_title:
                with ui.row().classes("items-center gap-2"):
                    ui.label(draft.display_name).classes(
                        "text-xs font-semibold mth-ink-primary"
                    )
                    if draft.provider != draft.display_name:
                        ui.label(draft.provider).classes(
                            "text-[11px] mth-font-mono mth-ink-muted"
                        )

            hint_labels: dict[str, ui.label] = {}
            submit_btn_box: list[ui.button] = []
            fetch_btn_box: list[ui.button] = []
            key_controls: dict[str, Any] = {}

            def _refresh_live_state() -> None:
                val_err = self._draft_validation_error(draft, is_custom=is_custom)
                if "route" in hint_labels:
                    taken = {r.provider for r in snap.rows}
                    r_err = validate_route_id(draft.provider, taken)
                    hint_labels["route"].set_text(
                        r_err
                        or "Lowercase identifier, starting with a letter, that uniquely "
                        "names this provider in requests and as its credential name."
                    )
                raw_b = draft.base_url.strip()
                b_err = (
                    "Enter a valid HTTP or HTTPS URL."
                    if raw_b and not is_http_url(raw_b)
                    else ""
                )
                hint_labels["base_url"].set_text(b_err)
                hint_labels["base_url"].set_visibility(bool(b_err))
                k_err = validate_api_key(draft.key_draft) or ""
                hint_labels["key_err"].set_text(k_err)
                hint_labels["key_err"].set_visibility(bool(k_err))
                live_hint, _, live_can_clear, _, _ = _effective_key_meta(draft, row)
                hint_labels["key_hint"].set_text(live_hint or "")
                hint_labels["key_hint"].set_visibility(live_hint is not None)
                key_controls["reveal_btn"].set_visibility(bool(draft.key_draft))
                key_controls["clear_btn"].set_visibility(
                    live_can_clear and not draft.key_draft and not draft.clear_staged
                )
                msg = val_err or ""
                hint_labels["validation"].set_text(msg)
                hint_labels["validation"].set_visibility(bool(msg) and not draft.error)
                submit_btn_box[0].set_enabled(not disabled and val_err is None)
                effective_base = draft.base_url.strip() or draft.default_base_url
                askable = (not is_custom and bool(draft.provider)) or bool(
                    effective_base
                )
                fetch_btn_box[0].set_enabled(
                    not disabled and not draft.discovering and askable
                )

            if is_custom:
                self._render_custom_identity_fields(
                    draft,
                    snap,
                    disabled=disabled,
                    hint_labels=hint_labels,
                    on_update=_refresh_live_state,
                )

            self._render_api_key_field(
                draft,
                row=row,
                disabled=disabled,
                hint_labels=hint_labels,
                key_controls=key_controls,
                on_update=_refresh_live_state,
            )

            if is_custom:
                self._render_models_editor(
                    draft,
                    disabled=disabled,
                    fetch_btn_box=fetch_btn_box,
                    on_update=_refresh_live_state,
                    is_custom=True,
                )
            else:
                with ui.expansion(
                    "Customized settings", value=draft.customized_open
                ).classes("w-full text-xs mth-ink-primary") as exp:
                    exp.on_value_change(
                        lambda e: setattr(draft, "customized_open", bool(e.value))
                    )
                    self._render_customized_body(
                        draft,
                        snap,
                        disabled=disabled,
                        hint_labels=hint_labels,
                        fetch_btn_box=fetch_btn_box,
                        on_update=_refresh_live_state,
                    )

            err_lbl = ui.label(draft.error or "").classes("text-[11px] mth-ink-danger")
            err_lbl.set_visibility(bool(draft.error))
            val_lbl = ui.label("").classes("text-[11px] mth-ink-muted")
            hint_labels["validation"] = val_lbl

            with ui.row().classes("w-full justify-end gap-2 pt-1"):
                cancel_btn = (
                    ui.button(
                        "Close" if draft.credential_removed else "Cancel",
                        on_click=self.close_card,
                    )
                    .props("dense flat no-caps size=sm")
                    .classes("mth-btn-neutral px-3 text-xs")
                )
                cancel_btn.set_enabled(not draft.busy)
                submit_label = (
                    ("Creating…" if draft.busy else "Create provider")
                    if is_custom
                    else ("Applying…" if draft.busy else "Apply")
                )
                submit_btn = (
                    ui.button(
                        submit_label,
                        on_click=lambda: self.submit_editor(draft, is_custom=is_custom),
                    )
                    .props("dense unelevated no-caps size=sm")
                    .classes("mth-btn-accent px-3 text-xs")
                )
                submit_btn_box.append(submit_btn)

            _refresh_live_state()

    @staticmethod
    def _set_draft_attr(
        draft: EditorDraft, attr: str, value: str, on_update: Callable[[], None]
    ) -> None:
        setattr(draft, attr, value)
        on_update()

    @staticmethod
    def _set_model_field(
        model: dict[str, Any],
        field_name: str,
        value: str,
        on_update: Callable[[], None],
    ) -> None:
        model[field_name] = value
        on_update()

    def _render_custom_identity_fields(
        self,
        draft: EditorDraft,
        snap: ModelsSnapshot,
        *,
        disabled: bool,
        hint_labels: dict[str, ui.label],
        on_update: Callable[[], None],
    ) -> None:
        profile_disabled = disabled or draft.committed
        route_in = (
            ui.input(
                label="Provider ID",
                placeholder="acme-gateway",
                value=draft.provider,
                on_change=lambda e: self._set_draft_attr(
                    draft, "provider", str(e.value or ""), on_update
                ),
            )
            .props('dense outlined aria-label="Provider ID"')
            .classes("w-full text-xs mth-font-mono")
        )
        route_in.set_enabled(not profile_disabled)
        route_hint = ui.label("").classes("text-[11px] mth-ink-muted")
        hint_labels["route"] = route_hint

        name_in = (
            ui.input(
                label="Display name",
                placeholder="Display name",
                value=draft.display_name,
                on_change=lambda e: self._set_draft_attr(
                    draft, "display_name", str(e.value or ""), on_update
                ),
            )
            .props('dense outlined aria-label="Display name"')
            .classes("w-full text-xs")
        )
        name_in.set_enabled(not profile_disabled)

        base_in = (
            ui.input(
                label="Base URL",
                placeholder=BASE_URL_PLACEHOLDERS.get(
                    draft.api, DEFAULT_BASE_URL_PLACEHOLDER
                ),
                value=draft.base_url,
                on_change=lambda e: self._set_draft_attr(
                    draft, "base_url", str(e.value or ""), on_update
                ),
            )
            .props('dense outlined aria-label="Base URL"')
            .classes("w-full text-xs mth-font-mono")
        )
        base_in.set_enabled(not profile_disabled)
        base_err = ui.label("").classes("text-[11px] mth-ink-danger")
        base_err.set_visibility(False)
        hint_labels["base_url"] = base_err

        proto_options = {p: protocol_label(p) for p in snap.protocols}
        proto_sel = (
            ui.select(
                options=proto_options,
                label="API protocol",
                value=draft.api if draft.api in proto_options else None,
                on_change=lambda e: self._set_draft_attr(
                    draft, "api", str(e.value or ""), on_update
                ),
            )
            .props('dense outlined options-dense aria-label="API protocol"')
            .classes("w-full text-xs")
        )
        proto_sel.set_enabled(not profile_disabled)

    def _render_api_key_field(
        self,
        draft: EditorDraft,
        *,
        row: ProviderRow | None,
        disabled: bool,
        hint_labels: dict[str, ui.label],
        key_controls: dict[str, Any],
        on_update: Callable[[], None],
    ) -> None:
        hint, saved_masked, can_clear, auth_help, key_hint = _effective_key_meta(
            draft, row
        )
        placeholder = (
            saved_masked
            if saved_masked is not None and not draft.clear_staged
            else (
                f"Leave blank to use env as auth ({key_hint})"
                if key_hint
                else "Enter your API key"
            )
        )
        with ui.row().classes("w-full items-center gap-1.5"):
            ui.label("API key").classes("text-xs font-medium mth-ink-primary")
            if auth_help is not None:
                ui.button("?", on_click=lambda: None).props(
                    'dense flat round size=xs aria-label="Authentication details"'
                ).classes("mth-ink-muted").tooltip(auth_help)

        def _on_key_change(event: Any) -> None:
            val = str(event.value or "")
            draft.key_draft = val
            if val:
                draft.clear_staged = False
            on_update()

        with ui.row().classes("w-full items-center gap-1.5"):
            key_in = (
                ui.input(
                    placeholder=placeholder,
                    value=draft.key_draft,
                    password=not draft.reveal_key,
                    password_toggle_button=False,
                    on_change=_on_key_change,
                )
                .props(
                    'dense outlined aria-label="API key" autocomplete="new-password"'
                )
                .classes("flex-grow text-xs mth-font-mono")
            )
            key_in.set_enabled(not disabled and not draft.credential_removed)

            reveal_btn = (
                ui.button(
                    icon="visibility_off" if draft.reveal_key else "visibility",
                    on_click=lambda: self.toggle_secret_visibility(draft),
                )
                .props(
                    f'dense flat round size=sm aria-label="{"Hide secret" if draft.reveal_key else "Show secret"}"'
                )
                .classes("mth-ink-secondary")
            )
            reveal_btn.set_visibility(bool(draft.key_draft))
            key_controls["reveal_btn"] = reveal_btn

            clear_btn = (
                ui.button("Clear", on_click=lambda: self.stage_clear_key(draft))
                .props("dense flat no-caps size=sm")
                .classes("mth-ink-warn px-2 text-xs")
            )
            clear_btn.set_enabled(not disabled)
            clear_btn.set_visibility(
                can_clear and not draft.key_draft and not draft.clear_staged
            )
            key_controls["clear_btn"] = clear_btn

        key_hint_lbl = ui.label(hint or "").classes("text-[11px] mth-ink-secondary")
        key_hint_lbl.set_visibility(hint is not None)
        hint_labels["key_hint"] = key_hint_lbl
        key_err = ui.label("").classes("text-[11px] mth-ink-danger")
        key_err.set_visibility(False)
        hint_labels["key_err"] = key_err

    def _render_customized_body(
        self,
        draft: EditorDraft,
        snap: ModelsSnapshot,
        *,
        disabled: bool,
        hint_labels: dict[str, ui.label],
        fetch_btn_box: list[ui.button],
        on_update: Callable[[], None],
    ) -> None:
        with ui.column().classes("w-full gap-2 pt-2"):
            if draft.declared:
                name_in = (
                    ui.input(
                        label="Display name",
                        placeholder=draft.provider,
                        value=draft.display_name,
                        on_change=lambda e: self._set_draft_attr(
                            draft, "display_name", str(e.value or ""), on_update
                        ),
                    )
                    .props('dense outlined aria-label="Display name"')
                    .classes("w-full text-xs")
                )
                name_in.set_enabled(not disabled)

            base_placeholder = draft.default_base_url or "No default endpoint"
            base_in = (
                ui.input(
                    label="Base URL",
                    placeholder=base_placeholder,
                    value=draft.base_url,
                    on_change=lambda e: self._set_draft_attr(
                        draft, "base_url", str(e.value or ""), on_update
                    ),
                )
                .props('dense outlined aria-label="Base URL"')
                .classes("w-full text-xs mth-font-mono")
            )
            base_in.set_enabled(not disabled)
            base_err = ui.label("").classes("text-[11px] mth-ink-danger")
            base_err.set_visibility(False)
            hint_labels["base_url"] = base_err

            if draft.declared:
                proto_options = {p: protocol_label(p) for p in snap.protocols}
                proto_sel = (
                    ui.select(
                        options=proto_options,
                        label="API protocol",
                        value=draft.api if draft.api in proto_options else None,
                        on_change=lambda e: self._set_draft_attr(
                            draft, "api", str(e.value or ""), on_update
                        ),
                    )
                    .props('dense outlined options-dense aria-label="API protocol"')
                    .classes("w-full text-xs")
                )
                proto_sel.set_enabled(not disabled)

            retry_options = {
                "default": "Default (Transient errors)",
                "normal": "Transient errors",
                "always": "All errors",
            }
            retry_sel = (
                ui.select(
                    options=retry_options,
                    label="Retry policy",
                    value=draft.retry_mode
                    if draft.retry_mode in retry_options
                    else "default",
                    on_change=lambda e: setattr(
                        draft, "retry_mode", str(e.value or "default")
                    ),
                )
                .props('dense outlined options-dense aria-label="Retry policy"')
                .classes("w-full text-xs")
            )
            retry_sel.set_enabled(not disabled)

            self._render_models_editor(
                draft,
                disabled=disabled,
                fetch_btn_box=fetch_btn_box,
                on_update=on_update,
                is_custom=False,
            )

    def _render_models_editor(
        self,
        draft: EditorDraft,
        *,
        disabled: bool,
        fetch_btn_box: list[ui.button],
        on_update: Callable[[], None],
        is_custom: bool,
    ) -> None:
        with ui.row().classes("w-full items-center justify-between pt-1"):
            with ui.row().classes("items-center gap-2"):
                ui.label("Models").classes("text-xs font-semibold mth-ink-primary")
                if not draft.declared:
                    ui.label(
                        "Customized model catalog"
                        if draft.models is not None
                        else "Using the adapter defaults"
                    ).classes("text-[11px] mth-ink-muted")

            with ui.row().classes("items-center gap-2"):
                if not draft.declared and draft.models is not None:
                    rst_btn = (
                        ui.button(
                            "Restore defaults",
                            on_click=lambda: self.restore_default_models(draft),
                        )
                        .props("dense flat no-caps size=sm")
                        .classes("mth-btn-neutral px-2 text-xs")
                    )
                    rst_btn.set_enabled(not disabled)
                fetch_btn = (
                    ui.button(
                        "Asking the provider…"
                        if draft.discovering
                        else "Fetch available models",
                        on_click=lambda: self.fetch_available_models(
                            draft, is_custom=is_custom
                        ),
                    )
                    .props("dense flat no-caps size=sm")
                    .classes("mth-btn-neutral px-2 text-xs")
                )
                fetch_btn_box.append(fetch_btn)

        rows = draft.models or []
        if not rows:
            ui.label(
                "No models will be shown in the selector. Unlisted IDs can still be sent directly."
            ).classes("text-[11px] mth-ink-muted")
        else:
            for index, model in enumerate(rows):
                with ui.row().classes(
                    "w-full items-center gap-1.5 mth-canvas rounded-xl p-2"
                ):
                    id_in = (
                        ui.input(
                            placeholder="Model ID",
                            value=str(model.get("id", "")),
                            on_change=lambda e, m=model: self._set_model_field(
                                m, "id", str(e.value or ""), on_update
                            ),
                        )
                        .props('dense outlined aria-label="Model ID"')
                        .classes("w-36 text-xs mth-font-mono")
                    )
                    id_in.set_enabled(not disabled)

                    name_in = (
                        ui.input(
                            placeholder="Display name",
                            value=str(model.get("name", "")),
                            on_change=lambda e, m=model: self._set_model_field(
                                m, "name", str(e.value or ""), on_update
                            ),
                        )
                        .props('dense outlined aria-label="Model display name"')
                        .classes("flex-grow text-xs")
                    )
                    name_in.set_enabled(not disabled)

                    cw_in = (
                        ui.input(
                            placeholder="Context window",
                            value=_capacity_display(model.get("contextWindow")),
                            on_change=lambda e, m=model: self._set_model_field(
                                m, "contextWindow", str(e.value or ""), on_update
                            ),
                        )
                        .props('dense outlined aria-label="Context window"')
                        .classes("w-24 text-xs mth-font-mono")
                    )
                    cw_in.set_enabled(not disabled)

                    mt_in = (
                        ui.input(
                            placeholder="Max output tokens",
                            value=_capacity_display(model.get("maxTokens")),
                            on_change=lambda e, m=model: self._set_model_field(
                                m, "maxTokens", str(e.value or ""), on_update
                            ),
                        )
                        .props('dense outlined aria-label="Max output tokens"')
                        .classes("w-24 text-xs mth-font-mono")
                    )
                    mt_in.set_enabled(not disabled)

                    rm_btn = (
                        ui.button(
                            icon="delete",
                            on_click=lambda _e, idx=index: self.remove_model_row(
                                draft, idx
                            ),
                        )
                        .props('dense flat round size=xs aria-label="Delete model"')
                        .classes("mth-ink-danger")
                    )
                    rm_btn.set_enabled(not disabled)

        add_m_btn = (
            ui.button(
                "Add model",
                icon="add",
                on_click=lambda: self.add_model_row(draft),
            )
            .props("dense flat no-caps size=sm")
            .classes("mth-btn-neutral px-2.5 text-xs")
        )
        add_m_btn.set_enabled(not disabled)

        if draft.discover_error is not None:
            ui.label(draft.discover_error).classes("text-[11px] mth-ink-danger")
