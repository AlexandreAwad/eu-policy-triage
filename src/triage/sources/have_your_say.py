"""European Commission 'Have Your Say' portal (consultations, calls for evidence).

Uses the JSON API behind the public portal (brpapi/searchInitiatives). The API is
undocumented, so the shape below was checked against the live endpoint (Dec 2026):

    {"initiativeResultDtoPage": {
        "content": [{"id": 20097.0, "shortTitle": "...", "foreseenActType": "PROP_REG",
                     "currentStatuses": [{"frontEndStage": "PLANNING_WORKFLOW",
                                          "receivingFeedbackStatus": "OPEN",
                                          "feedbackStartDate": "2026/12/10 15:35:59",
                                          "feedbackEndDate": "2027/01/07 23:59:59"}],
                     "topics": [{"code": "HOME", "label": "Home affairs"}]}],
        "totalPages": 838, "number": 0}}

Unfiltered results list open feedback periods first, then everything else by
date, newest first. Anything unexpected is skipped rather than guessed.
"""
from __future__ import annotations

from datetime import date, datetime

from ..models import Item
from .http import get_json

PORTAL = "https://ec.europa.eu/info/law/better-regulation/have-your-say/initiatives/{id}_en"
PAGE_SIZE = 50

# frontEndStage values seen on the portal, in plain words.
STAGES = {
    "INIT_PLANNED": "initiative planned",
    "PLANNING_WORKFLOW": "call for evidence",
    "PUBLIC_CONSULTATION": "public consultation",
    "ISC_WORKFLOW": "draft act",
    "ADOPTION_WORKFLOW": "adopted by the Commission",
}


def _to_date(s: str | None) -> str | None:
    if not s:
        return None
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:19], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _rows(payload: dict) -> list[dict]:
    page = payload.get("initiativeResultDtoPage")
    if isinstance(page, dict):
        return page.get("content") or []
    # Older HAL shape, kept as a fallback.
    return (payload.get("_embedded") or {}).get("initiativeResultDtoes") or []


def _total_pages(payload: dict) -> int:
    page = payload.get("initiativeResultDtoPage") or payload.get("page") or {}
    return int(page.get("totalPages", 0) or 0)


def _id(v) -> str | None:
    if v is None:
        return None
    try:
        return str(int(float(v)))  # API returns ids as floats, e.g. 20097.0
    except (TypeError, ValueError):
        return str(v)


def parse(payload: dict, src: dict, since: date) -> list[Item]:
    out = []
    for r in _rows(payload):
        rid = _id(r.get("id"))
        title = (r.get("shortTitle") or r.get("title") or "").strip()
        if not rid or not title:
            continue
        statuses = r.get("currentStatuses") or []
        open_status = next((s for s in statuses if s.get("receivingFeedbackStatus") == "OPEN"), None)
        st = open_status or next((s for s in statuses if s.get("isCurrent")), None) or (statuses[0] if statuses else {})
        start = _to_date(st.get("feedbackStartDate"))
        end = _to_date(st.get("feedbackEndDate"))
        published = start or _to_date(r.get("lastPublishedDate") or r.get("publishedDate"))
        # Keep anything newly published in the window, plus anything still open (deadline matters).
        is_new = published is not None and published >= since.isoformat()
        if not (is_new or open_status):
            continue
        stage_code = st.get("frontEndStage") or st.get("stage") or r.get("stage") or ""
        stage = STAGES.get(stage_code, stage_code.replace("_", " ").lower() or "initiative")
        act = r.get("foreseenActType")
        topics = ", ".join(t.get("label", "") for t in (r.get("topics") or []) if isinstance(t, dict))
        out.append(
            Item(
                source_id=src["id"],
                source_name=src["name"],
                tier=src["tier"],
                external_id=f"{rid}:{stage_code}:{st.get('feedbackStartDate', '')}",
                title=title,
                url=PORTAL.format(id=rid),
                published=published,
                doc_type=f"Have Your Say – {stage}" + (f" ({act})" if act else ""),
                summary=(r.get("dossierSummary") or "")[:1500] or None,
                deadline=end if open_status else None,
                extra={"topics": topics, "feedback_open": bool(open_status), "reference": r.get("reference")},
            )
        )
    return out


def _oldest_non_open(payload: dict) -> str | None:
    dates = [
        _to_date(s.get("feedbackStartDate"))
        for r in _rows(payload)
        for s in (r.get("currentStatuses") or [])[:1]
        if s.get("receivingFeedbackStatus") != "OPEN"
    ]
    dates = [d for d in dates if d]
    return min(dates) if dates else None


def fetch(src: dict, since: date) -> list[Item]:
    seen: dict[str, Item] = {}
    max_pages = int(src.get("max_pages", 5))

    # 1) Every initiative currently open for feedback (deadline-driven, usually < 100).
    for page in range(max_pages):
        payload = get_json(src["endpoint"], params={"language": "EN", "feedbackStatus": "OPEN",
                                                    "size": PAGE_SIZE, "page": page})
        for it in parse(payload, src, since):
            seen.setdefault(it.external_id, it)
        if page + 1 >= _total_pages(payload):
            break

    # 2) Newly published initiatives that are not open (planned initiatives, upcoming stages).
    for page in range(max_pages):
        payload = get_json(src["endpoint"], params={"language": "EN", "size": PAGE_SIZE, "page": page})
        for it in parse(payload, src, since):
            seen.setdefault(it.external_id, it)
        oldest = _oldest_non_open(payload)
        if page + 1 >= _total_pages(payload) or (oldest and oldest < since.isoformat()):
            break

    return list(seen.values())
