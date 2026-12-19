"""ENISA publications, from the official listing at enisa.europa.eu/publications.

ENISA publishes no RSS or Atom feed for publications (the old /news/rss and
/publications/rss URLs answer 404, checked Dec 2026), and its filtered listing URLs
(?f[0]=type:...) are refused to automated clients. The plain listing works, newest
first, ten per page, so we read pages until we pass the lookback window.

Volume is low (a few publications a month), so the filter here is about type, not
count: corporate documents (work programmes, annual activity reports, budgets,
financial statements) say nothing about upcoming rules and are dropped by title.
"""
from __future__ import annotations

import re
from datetime import date
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin

from ..models import Item
from .http import get_text

BASE = "https://www.enisa.europa.eu"
# Title words that mark ENISA corporate documents rather than policy or technical work.
CORPORATE = (
    "single programming document", "programming document", "work programme", "annual activity report",
    "consolidated annual activity report", "annual report", "budget", "financial statements",
    "final accounts", "establishment plan", "anti-fraud strategy", "management board decision",
)


class _Listing(HTMLParser):
    """Collect title, link, date, abstract and topics from each `publications-item` card."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items: list[dict] = []
        self._cur: dict | None = None
        self._depth = 0          # div depth inside the current card
        self._field: str | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag == "div" and "publications-item" in cls:
            self._cur = {"title": "", "url": None, "date": None, "summary": "", "topics": []}
            self._depth = 1
            return
        if self._cur is None:
            return
        if tag == "div":
            self._depth += 1
            if "content" in cls:
                self._field = "summary"
        elif tag == "h3":
            self._field = "title"
        elif tag == "a" and self._field == "title" and not self._cur["url"]:
            self._cur["url"] = (a.get("href") or "").strip()
        elif tag == "a" and (a.get("href") or "").startswith("/topics/"):
            self._field = "topic"
            self._cur["topics"].append("")
        elif tag == "time" and a.get("datetime"):
            self._cur["date"] = a["datetime"][:10]
        elif tag in ("br", "p") and self._field == "summary":
            self._cur["summary"] += " "

    def handle_endtag(self, tag):
        if self._cur is None:
            return
        if tag == "h3" or (tag == "a" and self._field == "topic"):
            self._field = None
        elif tag == "div":
            if self._field == "summary":
                self._field = None
            self._depth -= 1
            if self._depth == 0:
                self.items.append(self._cur)
                self._cur = None

    def handle_data(self, data):
        if self._cur is None or self._field is None:
            return
        if self._field == "topic":
            self._cur["topics"][-1] += data
        else:
            self._cur[self._field] += data


def _clean(s: str) -> str:
    return " ".join(unescape(s).split())


def is_corporate(title: str) -> bool:
    t = title.lower()
    return any(w in t for w in CORPORATE)


def parse(html: str, src: dict, since: date) -> tuple[list[Item], bool]:
    """Items dated in the window, and whether the page ran past the window (stop paging)."""
    p = _Listing()
    p.feed(html)
    out, past = [], False
    for c in p.items:
        title, url = _clean(c["title"]), c["url"]
        if not title or not url or not c["date"]:
            continue
        if c["date"] < since.isoformat():
            past = True
            continue
        if is_corporate(title):
            continue
        topics = ", ".join(t for t in (_clean(x) for x in c["topics"]) if t)
        out.append(Item(
            source_id=src["id"],
            source_name=src["name"],
            tier=src["tier"],
            external_id=url.rstrip("/").rsplit("/", 1)[-1],
            title=title,
            url=urljoin(BASE, url),
            published=c["date"],
            doc_type="ENISA – publication",
            summary=_clean(c["summary"])[:1500] or None,
            extra={"topics": topics} if topics else {},
        ))
    return out, past or not p.items


def fetch(src: dict, since: date) -> list[Item]:
    url = src.get("url", f"{BASE}/publications")
    out: dict[str, Item] = {}
    for page in range(int(src.get("max_pages", 3))):
        items, done = parse(get_text(url, params={"page": page} if page else None), src, since)
        for it in items:
            out.setdefault(it.external_id, it)
        if done:
            break
    return list(out.values())
