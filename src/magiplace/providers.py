"""Mount configured provider components onto the harness LLM registry.

Parity with dsh's model picker: the composer lists only models discovered
from provider routes actually mounted on the host context. A shipped
magirunes provider is "configured" when its credential is present
(keyed) or when it needs none (anonymous / keyless CLI).
"""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from magimoire.llm.conduit.component import apply as _apply_llm_conduit
from magirunes.credentials_local.component import apply as _apply_credentials_local
from magirunes.oidc_account.component import apply as _apply_oidc_account
from magirunes.providers.kilo.component import apply as _apply_kilo

#: Keyless anonymous providers: always configured when shipped.
ANONYMOUS_PROVIDERS: tuple[str, ...] = ("pollinations",)

#: Keyed providers mapped to the credential env var that configures them.
KEYED_PROVIDERS: dict[str, str] = {"openrouter": "OPENROUTER_API_KEY"}

#: Keyless providers that need their local CLI binary instead of a key.
CLI_PROVIDERS: dict[str, str] = {"kilo": "kilo"}

#: Built-in catalog llm-conduit providers mounted when their credential env var is set.
CONDUIT_PROVIDERS: dict[str, str] = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "opencode": "OPENCODE_API_KEY",
    "google": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "xai": "XAI_API_KEY",
}

_APPLY: dict[str, Callable[[Any], None]] = {
    "kilo": _apply_kilo,
}


def credentials_path() -> Path:
    """Location of the owner-only credential document for remembered sign-ins."""
    configured = os.getenv("MAGI_CREDENTIALS_FILE")
    return (
        Path(configured).expanduser()
        if configured
        else Path.home() / ".config" / "magi" / ".credentials.yaml"
    )


def _conduit_entry(loader: Any) -> Any:
    if loader is None:
        return None
    return next(
        (
            entry
            for entry in loader.entries()
            if getattr(entry, "id", None) == "llm-conduit"
        ),
        None,
    )


def _merge_conduit_providers(
    entry: Any, pi_profiles: Mapping[str, Mapping[str, str]]
) -> dict[str, Any]:
    existing_options = getattr(entry, "options", None)
    existing_cfg = (
        existing_options.get("config")
        if isinstance(existing_options, Mapping)
        else None
    )
    existing_providers = (
        existing_cfg.get("providers") if isinstance(existing_cfg, Mapping) else None
    )
    merged: dict[str, Any] = {k: dict(v) for k, v in pi_profiles.items()}
    if isinstance(existing_providers, Mapping):
        for route, cfg in existing_providers.items():
            if isinstance(cfg, Mapping):
                merged[str(route)] = dict(cfg)
    return merged


def _apply_llm_conduit_profiles(
    ctx: Any, loader: Any, pi_profiles: Mapping[str, Mapping[str, str]]
) -> None:
    """Reconcile configured providers onto ``llm-conduit`` before or after flush."""
    pi_entry = _conduit_entry(loader)
    pi_fiber = getattr(pi_entry, "fiber", None) if pi_entry is not None else None
    if pi_fiber is not None:
        merged_providers = _merge_conduit_providers(pi_entry, pi_profiles)

        async def _update_llm_conduit() -> None:
            await pi_fiber.update({"providers": merged_providers})

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(_update_llm_conduit())
        else:
            ctx._schedule_task(_update_llm_conduit())
        return

    if loader is not None and hasattr(ctx, "flush"):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:

            async def _reconcile_after_flush() -> None:
                await ctx.flush()
                settled_entry = _conduit_entry(loader)
                settled_fiber = (
                    getattr(settled_entry, "fiber", None)
                    if settled_entry is not None
                    else None
                )
                if settled_fiber is not None:
                    await settled_fiber.update(
                        {
                            "providers": _merge_conduit_providers(
                                settled_entry, pi_profiles
                            )
                        }
                    )
                else:
                    ctx.use(_apply_llm_conduit, {"providers": dict(pi_profiles)})

            ctx._schedule_task(_reconcile_after_flush())
            return

    ctx.use(_apply_llm_conduit, {"providers": dict(pi_profiles)})


def _registered_provider_routes(ctx: Any) -> set[str]:
    """Provider route ids already registered on the llm service.

    A profile bundle (e.g. ``kilo-provider`` in the profile manifest) mounts
    its provider during harness boot, before this host mounts the shipped
    CLI providers itself. Re-mounting would register the same adapter route
    twice and fail with DUPLICATE_ADAPTER, so callers skip routes already
    present here.
    """
    get = getattr(ctx, "get", None)
    llm = get("llm", None, strict=False) if callable(get) else None
    list_providers = getattr(llm, "list_providers", None)
    if not callable(list_providers):
        return set()
    return {
        entry["id"]
        for entry in list_providers()
        if isinstance(entry, Mapping) and isinstance(entry.get("id"), str)
    }


def mount_configured_providers(ctx: Any) -> list[str]:
    """Mount every shipped, configured provider component via Animas; return route ids."""
    mounted: list[str] = []
    ctx.use(
        _apply_credentials_local,
        {"path": str(credentials_path()), "watch": False},
    )
    mounted.append("credentials-local")
    pi_profiles: dict[str, dict[str, str]] = {name: {} for name in ANONYMOUS_PROVIDERS}
    for name, env_var in KEYED_PROVIDERS.items():
        if os.getenv(env_var):
            pi_profiles[name] = {"apiKeyEnv": env_var}
    for name, env_var in CONDUIT_PROVIDERS.items():
        if os.getenv(env_var):
            pi_profiles[name] = {"apiKeyEnv": env_var}

    loader = ctx.get("loader", None, strict=False) if hasattr(ctx, "get") else None
    _apply_llm_conduit_profiles(ctx, loader, pi_profiles)
    mounted.extend(name for name in ANONYMOUS_PROVIDERS)
    mounted.extend(name for name in KEYED_PROVIDERS if os.getenv(KEYED_PROVIDERS[name]))
    registered_routes = _registered_provider_routes(ctx)
    for name, binary in CLI_PROVIDERS.items():
        if shutil.which(binary):
            if name not in registered_routes:
                ctx.use(_APPLY[name])
            mounted.append(name)
    mounted.extend(
        name for name, env_var in CONDUIT_PROVIDERS.items() if os.getenv(env_var)
    )
    oidc_config = _oidc_account_config()
    if oidc_config is not None:
        ctx.use(_apply_oidc_account, oidc_config)
        mounted.append("oidc-account")
    relay_url = (os.getenv("MAGI_LIVESHARE_RELAY_URL") or "").strip()
    if relay_url:
        from magirunes.experimental.liveshare_owner.component import (
            apply as _apply_liveshare_owner,
        )

        ctx.use(_apply_liveshare_owner, {"relayUrl": relay_url})
        mounted.append("liveshare-owner")
    return mounted


def _oidc_account_config() -> dict[str, str] | None:
    """Read the optional relying-party config; missing vars keep it unmounted."""
    names = (
        "MAGI_OIDC_ISSUER",
        "MAGI_OIDC_CLIENT_ID",
        "MAGI_OIDC_CLIENT_SECRET",
        "MAGI_OIDC_REDIRECT_URI",
    )
    values = {name: (os.getenv(name) or "").strip() for name in names}
    if any(not value for value in values.values()):
        return None
    return {
        "issuer": values["MAGI_OIDC_ISSUER"],
        "client_id": values["MAGI_OIDC_CLIENT_ID"],
        "client_secret": values["MAGI_OIDC_CLIENT_SECRET"],
        "redirect_uri": values["MAGI_OIDC_REDIRECT_URI"],
    }
