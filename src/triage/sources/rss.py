"""Generic RSS/Atom source (for official agency feeds or vetted secondary outlets)."""
from __future__ import annotations

from datetime import date
from time import strftime

import feedparser

from ..models import Item
from .http import get_text


def parse(xml: str, src: dict, since: date) -> list[Item]:
    feed = feedparser.parse(xml)
    out = []
    for e in feed.entries:
        t = e.get("published_parsed") or e.get("updated_parsed")
        published = strftime("%Y-%m-%d", t) if t else None
        if published and published < since.isoformat():
            continue
        link = e.get("link")
        if not link or not e.get("title"):
            continue
        out.append(
            Item(
                source_id=src["id"],
                source_name=src["name"],
                tier=src["tier"],
                external_id=e.get("id") or link,
                title=e["title"].strip(),
                url=link,
                published=published,
                doc_type="News / feed item",
                summary=(e.get("summary") or "")[:1500] or None,
            )
        )
    return out


def fetch(src: dict, since: date) -> list[Item]:
    return parse(get_text(src["url"]), src, since)
