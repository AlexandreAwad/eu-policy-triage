from __future__ import annotations

import logging
from datetime import date

from ..models import Item
from . import ep_committees, ep_procedures, enisa, eurlex, have_your_say, rss

log = logging.getLogger(__name__)

FETCHERS = {
    "eurlex_sparql": eurlex.fetch,
    "have_your_say": have_your_say.fetch,
    "ep_procedures": ep_procedures.fetch,
    "ep_committees": ep_committees.fetch,
    "enisa_publications": enisa.fetch,
    "rss": rss.fetch,
}


def fetch_all(sources: list[dict], since: date) -> tuple[list[Item], dict[str, str]]:
    """Run every enabled source. A failing source is reported, not fatal, so one
    broken website does not silently empty the whole brief."""
    items: list[Item] = []
    status: dict[str, str] = {}
    for src in sources:
        if not src.get("enabled", True):
            continue
        fn = FETCHERS.get(src["type"])
        if fn is None:
            status[src["id"]] = f"error: unknown source type {src['type']}"
            continue
        try:
            got = fn(src, since)
            items.extend(got)
            status[src["id"]] = f"ok: {len(got)} items"
        except Exception as e:  # noqa: BLE001 - report every failure per source
            log.exception("Source %s failed", src["id"])
            status[src["id"]] = f"error: {type(e).__name__}: {e}"[:300]
    return items, status
