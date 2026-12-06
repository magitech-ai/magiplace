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

from magimoire.llm.conduit.component import apply as _apply_pi_ai
from magirunes.credentials_local.component import apply as _apply_credentials_local
from magirunes.oidc_account.component import apply as _apply_oidc_account
from magirunes.providers.kilo.component import apply as _apply_kilo

#: Keyless anonymous providers: always configured when shipped.
ANONYMOUS_PROVIDERS: tuple[str, ...] = ("pollinations",)

#: Keyed providers mapped to the credential env var that configures them.
KEYED_PROVIDERS: dict[str, str] = {"openrouter": "OPENROUTER_API_KEY"}

#: Keyless providers that need their local CLI binary instead of a key.
CLI_PROVIDERS: dict[str, str] = {"kilo": "kilo"}

#: Built-in catalog pi-ai providers mounted when their credential env var is set.
PI_AI_PROVIDERS: dict[str, str] = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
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
    for name, env_var in PI_AI_PROVIDERS.items():
        if os.getenv(env_var):
            pi_profiles[name] = {"apiKeyEnv": env_var}

    loader = ctx.get("loader", None, strict=False) if hasattr(ctx, "get") else None
    pi_entry = None
    if loader is not None:
        pi_entry = next(
            (
                entry
                for entry in loader.entries()
                if getattr(entry, "id", None) == "llm-conduit"
            ),
            None,
        )
    pi_fiber = getattr(pi_entry, "fiber", None) if pi_entry is not None else None
    if pi_fiber is not None:
        existing_options = getattr(pi_entry, "options", None)
        existing_cfg = (
            existing_options.get("config")
            if isinstance(existing_options, Mapping)
            else None
        )
        existing_providers = (
            existing_cfg.get("providers") if isinstance(existing_cfg, Mapping) else None
        )
        merged_providers: dict[str, Any] = dict(pi_profiles)
        if isinstance(existing_providers, Mapping):
            for route, cfg in existing_providers.items():
                if isinstance(cfg, Mapping):
                    merged_providers[str(route)] = dict(cfg)

        async def _update_pi_ai() -> None:
            await pi_fiber.update({"providers": merged_providers})

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(_update_pi_ai())
        else:
            ctx._schedule_task(_update_pi_ai())
    else:
        ctx.use(_apply_pi_ai, {"providers": pi_profiles})
    mounted.extend(name for name in ANONYMOUS_PROVIDERS)
    mounted.extend(name for name in KEYED_PROVIDERS if os.getenv(KEYED_PROVIDERS[name]))
    for name, binary in CLI_PROVIDERS.items():
        if shutil.which(binary):
            ctx.use(_APPLY[name])
            mounted.append(name)
    mounted.extend(
        name for name, env_var in PI_AI_PROVIDERS.items() if os.getenv(env_var)
    )
    oidc_config = _oidc_account_config()
    if oidc_config is not None:
        ctx.use(_apply_oidc_account, oidc_config)
        mounted.append("oidc-account")
    return mounted


def _oidc_account_config() -> dict[str, str] | None:
    """Read the optional relying-party config; missing vars keep it unmounted."""
    names = (
        "MTH_OIDC_ISSUER",
        "MTH_OIDC_CLIENT_ID",
        "MTH_OIDC_CLIENT_SECRET",
        "MTH_OIDC_REDIRECT_URI",
    )
    values = {name: (os.getenv(name) or "").strip() for name in names}
    if any(not value for value in values.values()):
        return None
    return {
        "issuer": values["MTH_OIDC_ISSUER"],
        "client_id": values["MTH_OIDC_CLIENT_ID"],
        "client_secret": values["MTH_OIDC_CLIENT_SECRET"],
        "redirect_uri": values["MTH_OIDC_REDIRECT_URI"],
    }
