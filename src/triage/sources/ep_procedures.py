"""European Parliament Open Data API v2: legislative procedures updated recently."""
from __future__ import annotations

from datetime import date

from ..models import Item
from .http import get_json

LD = {"format": "application/ld+json"}
OEIL = "https://oeil.secure.europarl.europa.eu/oeil/en/procedure-file?reference={ref}"


def _lang(v, lang="en"):
    if isinstance(v, dict):
        return v.get(lang) or v.get("en") or next(iter(v.values()), None)
    if isinstance(v, list) and v:
        return _lang(v[0], lang)
    return v if isinstance(v, str) else None


def _label(v):
    """Turn an EP vocabulary URI like def/ep-procedure-types/COD into 'COD'."""
    s = _lang(v) if not isinstance(v, str) else v
    return s.rsplit("/", 1)[-1] if s else None


def parse_detail(d: dict, src: dict) -> Item | None:
    pid = d.get("process_id") or (d.get("id") or "").rsplit("/", 1)[-1]
    title = _lang(d.get("process_title")) or _lang(d.get("label"))
    if not pid or not title:
        return None
    ref = d.get("label") if isinstance(d.get("label"), str) else pid
    return Item(
        source_id=src["id"],
        source_name=src["name"],
        tier=src["tier"],
        external_id=f"{pid}:{_label(d.get('process_stage')) or ''}",
        title=title.strip(),
        url=OEIL.format(ref=ref),
        published=None,
        doc_type=f"EP procedure {_label(d.get('process_type')) or ''} – stage: {_label(d.get('process_stage')) or 'unknown'}",
        summary=None,
        extra={"process_id": pid},
    )


def fetch(src: dict, since: date) -> list[Item]:
    base = src["endpoint"].rstrip("/")
    feed = get_json(f"{base}/procedures/feed", params={**LD, "timeframe": "one-week"})
    ids = []
    for row in feed.get("data", []):
        pid = row.get("process_id") or (row.get("id") or "").rsplit("/", 1)[-1]
        if pid and pid not in ids:
            ids.append(pid)
    items = []
    for pid in ids[: int(src.get("max_details", 60))]:
        detail = get_json(f"{base}/procedures/{pid}", params=LD)
        for d in detail.get("data", [])[:1]:
            it = parse_detail(d, src)
            if it:
                items.append(it)
    return items
