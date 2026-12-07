"""Host-side registry for Magimoire Personalized Pages (``personalized-page`` cards)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PersonalizedPage:
    """One registered personalized page rendered at ``/pages/{slug}``."""

    slug: str
    title: str
    content: str
    format: str = "markdown"
    route: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "title": self.title,
            "content": self.content,
            "format": self.format,
            "route": self.route or f"/pages/{self.slug}",
        }


class PersonalizedPagesRegistry:
    """In-memory host registry backing ``ctx.personalizedPages`` and ``/pages/{slug}``."""

    def __init__(self) -> None:
        self._pages: dict[str, PersonalizedPage] = {}

    def register_page(self, record: Mapping[str, Any]) -> PersonalizedPage:
        """Store or update one personalized page descriptor."""
        slug = str(record["slug"]).strip()
        title = str(record["title"]).strip()
        content = str(record["content"])
        fmt = str(record.get("format") or "markdown").lower()
        route = str(record.get("route") or f"/pages/{slug}")
        page = PersonalizedPage(
            slug=slug,
            title=title,
            content=content,
            format=fmt,
            route=route,
        )
        self._pages[slug] = page
        return page

    def get_page(self, slug: str) -> PersonalizedPage | None:
        """Lookup one registered page by slug."""
        return self._pages.get(slug)

    def list_pages(self) -> list[PersonalizedPage]:
        """Return registered pages sorted by slug."""
        return [self._pages[key] for key in sorted(self._pages)]


def attach_personalized_pages(
    ctx: Any, registry: PersonalizedPagesRegistry | None = None
) -> tuple[PersonalizedPagesRegistry, Callable[[], None]]:
    """Attach *registry* to *ctx* and subscribe to ``personalized-page/open``."""
    reg = registry or PersonalizedPagesRegistry()
    ctx._services["personalizedPages"] = reg
    unsub = ctx.on("personalized-page/open", reg.register_page)

    def dispose() -> None:
        unsub()
        if ctx._services.get("personalizedPages") is reg:
            ctx._services.pop("personalizedPages", None)

    return reg, dispose


def personalized_pages_from_contract(
    contract: Any,
) -> PersonalizedPagesRegistry | None:
    """Return the :class:`PersonalizedPagesRegistry` attached to *contract*, if any."""
    transport = getattr(contract, "transport", None)
    ctx = getattr(transport, "context", None)
    if ctx is None:
        return None
    reg = ctx.get("personalizedPages", None, strict=False)
    return reg if isinstance(reg, PersonalizedPagesRegistry) else None


__all__ = [
    "PersonalizedPage",
    "PersonalizedPagesRegistry",
    "attach_personalized_pages",
    "personalized_pages_from_contract",
]
