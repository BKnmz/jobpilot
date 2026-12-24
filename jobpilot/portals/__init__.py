"""Job portal readers. One module per portal, each with a `PORTAL` object (see base.Portal)."""
from . import base, indeed, infojobs, kariyer, linkedin, stepstone
from .base import Portal, PortalBlocked

# Order matters only for display. Hosts do not overlap, so for_url() finds at most one.
PORTALS: list[Portal] = [linkedin.PORTAL, indeed.PORTAL, stepstone.PORTAL, kariyer.PORTAL, infojobs.PORTAL]
BY_NAME: dict[str, Portal] = {p.name: p for p in PORTALS}


def for_url(url: str) -> Portal | None:
    """The portal a URL belongs to, or None."""
    return next((p for p in PORTALS if p.matches(url)), None)


def search_portal_for(url: str) -> Portal | None:
    """The portal when the URL is one of its search pages, else None."""
    p = for_url(url)
    return p if p and p.is_search_page(url) else None


def platform_of(url: str) -> str | None:
    """Name of the portal for a URL ('indeed'), or None."""
    p = for_url(url)
    return p.name if p else None


__all__ = ["PORTALS", "BY_NAME", "Portal", "PortalBlocked", "base", "for_url", "search_portal_for", "platform_of"]
