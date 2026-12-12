"""Weekly Markdown brief: relevant items first, ordered by urgency then deadline."""
from __future__ import annotations

from datetime import date

from .models import Item

ORDER = {"act_now": 0, "this_month": 1, "monitor": 2}
HEADINGS = {"act_now": "Act now", "this_month": "This month", "monitor": "Monitor"}


def render(items: list[tuple[Item, dict]], week_start: date, week_end: date, client: str,
           source_status: dict[str, str], total_screened: int, variants: dict[str, int] | None = None) -> str:
    variants = variants or {}
    relevant = [(i, v) for i, v in items if v["relevant"]]
    relevant.sort(key=lambda p: (ORDER.get(p[1]["urgency"], 9), p[0].deadline or "9999", p[0].title))
    iso = week_end.isocalendar()
    out = [
        f"# EU policy brief for {client}: week {iso.year}-W{iso.week:02d}",
        "",
        f"_Window: {week_start.isoformat()} to {week_end.isoformat()} · {total_screened} items screened · "
        f"{len(relevant)} flagged relevant · machine-generated, verify every item against its source._",
        "",
    ]
    if not relevant:
        out += ["No relevant items this week.", ""]
    for key in ("act_now", "this_month", "monitor"):
        group = [p for p in relevant if p[1]["urgency"] == key]
        if not group:
            continue
        out += [f"## {HEADINGS[key]} ({len(group)})", ""]
        for it, v in group:
            meta = [it.doc_type or "", f"published {it.published}" if it.published else "",
                    f"**deadline {it.deadline}**" if it.deadline else "", f"{it.tier} source"]
            n = variants.get(it.uid, 1)
            if n > 1:
                meta.insert(1, f"{n} versions tabled by different political groups")
            out.append(f"- **[{it.title}]({it.url})**  ")
            out.append(f"  {' · '.join(m for m in meta if m)}  ")
            out.append(f"  _Why:_ {v['reason']}")
        out.append("")
    out += ["## Source health", ""]
    out += [f"- `{sid}`: {st}" for sid, st in source_status.items()]
    out.append("")
    return "\n".join(out)
