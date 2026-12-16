"""European Parliament committee documents (ITRE, IMCO, LIBE by default), Open Data API v2.

`ep_procedures` already brings in draft reports, opinions and provisional agreements
from every committee. What it leaves out is the committee stage in between: the
amendments MEPs table to a draft report or opinion. Those are the earliest sign of
where a file is heading, but they are also the noisiest document type in the feed
(about 55 amendment documents a week for these three committees alone, often ten or
more on the same draft). So this source:

- keeps only documents whose identifier starts with a watched committee code
  (ITRE-AM-798562 ...) and whose type is in `document_types`;
- groups amendment documents by the draft they amend, so the brief gets one line
  per draft per week ("ITRE amendments 1-1265 to the draft report on the Digital
  Networks Act"), not one per batch of amendments.

Committee meeting agendas are not published in the Open Data API (no agenda work
type for committees, checked Dec 2026) and the eMeeting site has no public API, so
agendas are not covered here.
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from ..models import Item
from . import ep_procedures
from .ep_procedures import DOC, LD, OEIL, PAGE, REF, _en, _work_type, ep_docx_url
from .http import get_json

log = logging.getLogger(__name__)

AMENDMENTS = "AMENDMENT_LIST"
DEFAULT_COMMITTEES = ("ITRE", "IMCO", "LIBE")
DEFAULT_TYPES = (AMENDMENTS,)
# Type code in the amended document's identifier (ITRE-PR-791994) -> what it is.
TARGET_KIND = {"PR": "draft report", "PA": "draft opinion", "AD": "opinion", "RR": "report"}
AM_RANGE = re.compile(r"^\s*AMENDMENTS?\s*-?\s*(\d+)\s*-\s*(\d+)\s*-\s*", re.I)
KIND_PREFIX = re.compile(r"^(draft report|draft opinion|opinion|report)\s*-?\s*", re.I)
LABELS = {
    "OPINION_LETTER_PARLIAMENTARY_COMMITTEE": "opinion in the form of a letter",
    "REPORT_PARLIAMENTARY_COMMITTEE_DRAFT": "draft report",
    "OPINION_PARLIAMENTARY_COMMITTEE_DRAFT": "draft opinion",
    "OPINION_PARLIAMENTARY_COMMITTEE": "opinion",
}


def _committee(ident: str) -> str:
    return ident.split("-", 1)[0].upper()


def parse_feed(feed: dict, committees=DEFAULT_COMMITTEES, types=DEFAULT_TYPES) -> list[tuple[str, str]]:
    """(identifier, work_type) for watched committees and document types, deduplicated."""
    committees, types = {c.upper() for c in committees}, set(types)
    out, seen = [], set()
    for row in feed.get("data", []):
        ident = row.get("identifier") or (row.get("id") or "").rsplit("/", 1)[-1]
        wt = _work_type(row.get("work_type"))
        if ident and ident not in seen and wt in types and _committee(ident) in committees:
            seen.add(ident)
            out.append((ident, wt))
    return out


def parse_amendment(d: dict) -> dict | None:
    """One amendment document -> the fields needed to group it with its siblings."""
    ident = d.get("identifier") or (d.get("id") or "").rsplit("/", 1)[-1]
    if not ident:
        return None
    expressions = d.get("is_realized_by") or []
    en = next((e for e in expressions if str(e.get("language", "")).endswith("ENG")), None) or {}
    title = _en(d.get("title_dcterms")) or _en(en.get("title")) or ""
    alt = _en(en.get("title_alternative")) or ""
    issued = sorted(
        str(mf.get("issued"))[:10] for mf in (en.get("is_embodied_by") or []) if mf.get("issued")
    )
    rng = AM_RANGE.match(title)
    subject = KIND_PREFIX.sub("", AM_RANGE.sub("", title)).strip()
    m = REF.search(alt) or REF.search(title)
    return {
        "ident": ident,
        "committee": _committee(ident),
        "target": (d.get("foresees_change_of") or "").rsplit("/", 1)[-1] or None,
        "subject": " ".join(subject.split()),
        "alt": " ".join(alt.split()),
        "procedure": m.group(1) if m else None,
        "first": int(rng.group(1)) if rng else None,
        "last": int(rng.group(2)) if rng else None,
        # No English expression yet means not yet published in English: no date.
        "date": issued[0] if issued else None,
        "docx": ep_docx_url(d),
    }


def group_amendments(members: list[dict], src: dict, since: date) -> list[Item]:
    """One item per amended draft, kept if any of its amendment documents is dated in the window.
    The external id carries the newest document number, so amendments tabled to the same
    draft in a later week come back as a new item."""
    groups: dict[tuple, list[dict]] = {}
    for m in members:
        key = (m["committee"], m["target"] or m["procedure"] or m["subject"].lower())
        groups.setdefault(key, []).append(m)
    out = []
    for (committee, target), ms in groups.items():
        dated = [m for m in ms if m["date"] and m["date"] >= since.isoformat()]
        if not dated:
            continue
        ms.sort(key=lambda m: m["ident"])
        named = next((m for m in ms if m["subject"]), ms[0])
        kind = TARGET_KIND.get((target or "").split("-")[1] if (target or "").count("-") >= 2 else "", "draft")
        firsts = [m["first"] for m in ms if m["first"] is not None]
        lasts = [m["last"] for m in ms if m["last"] is not None]
        span = f" {min(firsts)}-{max(lasts)}" if firsts and lasts else ""
        procedure = next((m["procedure"] for m in ms if m["procedure"]), None)
        docx = next((m["docx"] for m in reversed(ms) if m["docx"]), None)
        out.append(Item(
            source_id=src["id"],
            source_name=src["name"],
            tier=src["tier"],
            external_id=f"{target}:{ms[-1]['ident']}",
            title=f"{committee} amendments{span} to the {kind}: {named['subject'] or target}",
            url=OEIL.format(ref=procedure) if procedure else DOC.format(id=target or ms[-1]["ident"]),
            published=max(m["date"] for m in dated),
            doc_type=f"European Parliament – {committee} amendments to {kind}",
            summary=(f"{len(ms)} amendment document(s) tabled in {committee}. " + (named["alt"] or ""))[:1500],
            extra={"procedure": procedure, "document": target, "committee": committee,
                   "amendment_documents": [m["ident"] for m in ms], **({"docx": docx} if docx else {})},
        ))
    return out


def fetch(src: dict, since: date) -> list[Item]:
    base = src["endpoint"].rstrip("/")
    committees = src.get("committees") or DEFAULT_COMMITTEES
    types = src.get("document_types") or DEFAULT_TYPES
    timeframe = "one-week" if since >= date.today() - timedelta(days=7) else "one-month"
    wanted: list[tuple[str, str]] = []
    seen: set[str] = set()
    for page in range(int(src.get("max_pages", 6))):
        feed = get_json(f"{base}/documents/feed",
                        params={**LD, "timeframe": timeframe, "offset": page * PAGE, "limit": PAGE})
        for ident, wt in parse_feed(feed, committees, types):
            if ident not in seen:
                seen.add(ident)
                wanted.append((ident, wt))
        if len(feed.get("data", [])) < PAGE - 1:
            break

    def detail(row: tuple[str, str]) -> tuple[str, dict] | None:
        ident, wt = row
        try:
            data = get_json(f"{base}/documents/{ident}", params={**LD, "language": "en"}).get("data") or []
        except Exception as e:  # one failed detail call should not drop the whole source
            log.warning("EP committee document %s skipped: %s", ident, e)
            return None
        return (wt, data[0]) if data else None

    with ThreadPoolExecutor(max_workers=int(src.get("workers", 3))) as pool:
        details = [d for d in pool.map(detail, wanted[: int(src.get("max_details", 300))]) if d]

    amendments, items = [], []
    for wt, d in details:
        if wt == AMENDMENTS:
            if (m := parse_amendment(d)) is not None:
                amendments.append(m)
        elif (it := ep_procedures.parse_detail(d, src, wt)) is not None:  # other types: one item each
            it.doc_type = f"European Parliament – {_committee(it.external_id)} {LABELS.get(wt, wt.replace('_', ' ').lower())}"
            if it.published and it.published >= since.isoformat():
                items.append(it)
    return group_amendments(amendments, src, since) + items
