"""European Commission 'Have Your Say' portal (consultations, calls for evidence).

Uses the JSON API behind the public portal. Fields are read defensively because
the API is undocumented; anything unexpected is skipped rather than guessed.
"""
from __future__ import annotations

from datetime import date, datetime

from ..models import Item
from .http import get_json

PORTAL = "https://ec.europa.eu/info/law/better-regulation/have-your-say/initiatives/{id}_en"


def _to_date(s: str | None) -> str | None:
    if not s:
        return None
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:19], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse(payload: dict, src: dict, since: date) -> list[Item]:
    rows = (payload.get("_embedded") or {}).get("initiativeResultDtoes") or []
    out = []
    for r in rows:
        statuses = r.get("currentStatuses") or []
        open_status = next((s for s in statuses if s.get("receivingFeedbackStatus") == "OPEN"), None)
        st = open_status or (statuses[0] if statuses else {})
        start = _to_date(st.get("feedbackStartDate"))
        end = _to_date(st.get("feedbackEndDate"))
        published = start or _to_date(r.get("lastPublishedDate") or r.get("publishedDate"))
        # Keep anything newly opened in the window, plus anything still open (deadline matters).
        is_new = published is not None and published >= since.isoformat()
        if not (is_new or open_status):
            continue
        topics = ", ".join(t.get("label", "") for t in (r.get("topics") or []) if isinstance(t, dict))
        out.append(
            Item(
                source_id=src["id"],
                source_name=src["name"],
                tier=src["tier"],
                external_id=f"{r.get('id')}:{st.get('id', st.get('feedbackStartDate', ''))}",
                title=(r.get("shortTitle") or r.get("title") or "").strip(),
                url=PORTAL.format(id=r.get("id")),
                published=published,
                doc_type=f"Have Your Say – {(st.get('stage') or r.get('stage') or 'initiative').replace('_', ' ').lower()}",
                summary=(r.get("dossierSummary") or "")[:1500] or None,
                deadline=end if open_status else None,
                extra={"topics": topics, "feedback_open": bool(open_status)},
            )
        )
    return out


def fetch(src: dict, since: date) -> list[Item]:
    items: list[Item] = []
    for page in range(int(src.get("max_pages", 5))):
        payload = get_json(src["endpoint"], params={"language": "EN", "size": 50, "page": page})
        batch = parse(payload, src, since)
        items.extend(batch)
        page_info = payload.get("page") or {}
        if page + 1 >= int(page_info.get("totalPages", 0) or 0):
            break
    return [i for i in items if i.title]
