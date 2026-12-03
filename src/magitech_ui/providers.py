"""Mount configured provider components onto the harness LLM registry.

Parity with dsh's model picker: the composer lists only models discovered
from provider routes actually mounted on the host context. A shipped
mth-components provider is "configured" when its credential is present
(keyed) or when it needs none (anonymous / keyless CLI).
"""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Callable
from typing import Any

from magitech_harness.llm.pi_ai.component import apply as _apply_pi_ai
from mth_components.providers.kilo.component import apply as _apply_kilo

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


def mount_configured_providers(ctx: Any) -> list[str]:
    """Mount every shipped, configured provider component via Animas; return route ids."""
    mounted: list[str] = []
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
                if getattr(entry, "id", None) == "llm-pi-ai"
            ),
            None,
        )
    pi_fiber = getattr(pi_entry, "fiber", None) if pi_entry is not None else None
    if pi_fiber is not None:

        async def _update_pi_ai() -> None:
            await pi_fiber.update({"providers": pi_profiles})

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
    return mounted
