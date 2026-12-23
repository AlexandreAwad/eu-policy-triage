"""European Parliament Open Data API v2: legislative documents published this week.

The API's own `procedures/feed` (and `events/feed`) currently answer HTTP 500 for
every timeframe (EP back-end 404 on the procedures index, checked Dec 2026), so we
use `documents/feed`, which works, and keep only the document types that mark
progress in a procedure: plenary reports, draft committee reports and opinions,
provisional trilogue agreements and adopted texts. Each document detail gives an
English title and, usually, the procedure reference such as 2026/0123(COD), which
we link to the Legislative Observatory (OEIL).
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from ..models import Item
from .http import get_json


LD = {"format": "application/ld+json"}
OEIL = "https://oeil.secure.europarl.europa.eu/oeil/en/procedure-file?reference={ref}"
DOC = "https://www.europarl.europa.eu/doceo/document/{id}_EN.html"
EP_FILES = "https://data.europarl.europa.eu/"
PAGE = 500
log = logging.getLogger(__name__)

# work_type suffix -> label shown in the brief, in priority order (details are
# fetched in this order up to max_details). Amendments, questions and
# declarations of interest are left out: high volume, low signal.
KEEP = {
    "AGREEMENT_PROVISIONAL": "provisional trilogue agreement",
    "TEXT_ADOPTED": "text adopted in plenary",
    "REPORT_PLENARY": "committee report tabled for plenary",
    "REPORT_PARLIAMENTARY_COMMITTEE_DRAFT": "draft committee report",
    "OPINION_PARLIAMENTARY_COMMITTEE": "committee opinion",
    "OPINION_PARLIAMENTARY_COMMITTEE_DRAFT": "draft committee opinion",
    "RESOLUTION_MOTION": "motion for a resolution",
    "RESOLUTION_MOTION_JOINT": "joint motion for a resolution",
}
REF = re.compile(r"\b(\d{4}/\d{4}[A-Z]?\([A-Z]{3}\))")  # e.g. 2026/0123(COD), 2026/0182R(NLE)


def ep_docx_url(detail: dict) -> str | None:
    """English DOCX manifestation from an /documents/{id} detail record (doctext downloads it)."""
    for e in detail.get("is_realized_by") or []:
        if not str(e.get("language", "")).endswith("ENG"):
            continue
        for m in e.get("is_embodied_by") or []:
            path = m.get("is_exemplified_by") or ""
            if path.lower().endswith(".docx"):
                return path if path.startswith("http") else EP_FILES + path.lstrip("/")
    return None


def _work_type(v) -> str:
    return (v or "").rsplit("/", 1)[-1]


def _en(v) -> str | None:
    if isinstance(v, dict):
        return v.get("en") or v.get("mul")
    return v if isinstance(v, str) else None


def parse_feed(feed: dict) -> list[tuple[str, str]]:
    """Return (identifier, work_type) for the document types we keep, deduplicated."""
    out, seen = [], set()
    for row in feed.get("data", []):
        wt = _work_type(row.get("work_type"))
        ident = row.get("identifier") or (row.get("id") or "").rsplit("/", 1)[-1]
        if wt in KEEP and ident and ident not in seen:
            seen.add(ident)
            out.append((ident, wt))
    return out


def parse_detail(d: dict, src: dict, work_type: str | None = None) -> Item | None:
    ident = d.get("identifier") or (d.get("id") or "").rsplit("/", 1)[-1]
    wt = work_type or _work_type(d.get("work_type"))
    expressions = d.get("is_realized_by") or []
    en = next((e for e in expressions if str(e.get("language", "")).endswith("ENG")), None) or {}
    title = _en(d.get("title_dcterms")) or _en(en.get("title"))
    alt = _en(en.get("title_alternative")) or ""
    if not ident or not title:
        return None
    m = REF.search(alt) or REF.search(title)
    ref = m.group(1) if m else None
    issued = sorted(
        str(mf.get("issued"))[:10]
        for e in expressions for mf in (e.get("is_embodied_by") or []) if mf.get("issued")
    )
    published = d.get("document_date") or (issued[0] if issued else None)
    return Item(
        source_id=src["id"],
        source_name=src["name"],
        tier=src["tier"],
        external_id=ident,
        title=" ".join(title.split()),
        url=OEIL.format(ref=ref) if ref else DOC.format(id=ident),
        published=published,
        doc_type=f"European Parliament – {KEEP.get(wt, wt.replace('_', ' ').lower())}",
        summary=alt[:1500] or None,
        extra={"procedure": ref, "document": ident, **({"docx": docx} if (docx := ep_docx_url(d)) else {})},
    )


def _year(ident: str) -> int | None:
    m = re.search(r"-((?:19|20)\d{2})-", ident)
    return int(m.group(1)) if m else None


def fetch(src: dict, since: date) -> list[Item]:
    """The 'one-week' feed lists documents whose *metadata* changed this week,
    which includes re-indexed documents from years ago. So: skip identifiers
    that carry an older year, fetch details, and keep documents dated in the window."""
    base = src["endpoint"].rstrip("/")
    # The feed only offers fixed windows; use the month window for longer lookbacks (backfills).
    timeframe = "one-week" if since >= date.today() - timedelta(days=7) else "one-month"
    wanted: list[tuple[str, str]] = []
    seen: set[str] = set()
    for page in range(int(src.get("max_pages", 6))):
        feed = get_json(f"{base}/documents/feed",
                        params={**LD, "timeframe": timeframe, "offset": page * PAGE, "limit": PAGE})
        for ident, wt in parse_feed(feed):
            y = _year(ident)
            if ident not in seen and (y is None or y >= since.year):
                seen.add(ident)
                wanted.append((ident, wt))
        if len(feed.get("data", [])) < PAGE - 1:  # the API sometimes returns PAGE-1 on a full page
            break
    rank = {wt: i for i, wt in enumerate(KEEP)}
    wanted.sort(key=lambda r: rank[r[1]])

    def one(row: tuple[str, str]) -> Item | None:
        ident, wt = row
        try:
            detail = get_json(f"{base}/documents/{ident}", params={**LD, "language": "en"})
        except Exception as e:  # one failed detail call should not drop the whole source
            log.warning("EP document %s skipped: %s", ident, e)
            return None
        data = detail.get("data") or []
        return parse_detail(data[0], src, wt) if data else None

    # The detail endpoint is slow (~2-3 s per call); a few parallel requests keep
    # the weekly run short while staying polite to the EP servers.
    with ThreadPoolExecutor(max_workers=int(src.get("workers", 3))) as pool:
        results = list(pool.map(one, wanted[: int(src.get("max_details", 800))]))
    return [it for it in results if it and it.published and it.published >= since.isoformat()]
