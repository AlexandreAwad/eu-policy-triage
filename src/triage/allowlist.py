from __future__ import annotations

import logging
from urllib.parse import urlparse

log = logging.getLogger(__name__)


def host_allowed(url: str, domains: list[str]) -> bool:
    try:
        parts = urlparse(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    return any(host == d or host.endswith("." + d) for d in domains)


def filter_items(items, allowed: dict[str, list[str]]):
    """Keep only items whose URL is on the allowlist for their declared tier."""
    kept, dropped = [], 0
    for it in items:
        if host_allowed(it.url, allowed.get(it.tier, [])):
            kept.append(it)
        else:
            dropped += 1
            log.warning("Dropped item not on %s allowlist: %s", it.tier, it.url)
    return kept, dropped
