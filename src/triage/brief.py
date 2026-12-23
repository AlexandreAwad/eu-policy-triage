"""Markdown brief per client: what needs action first, then what changed, then what is still open.

Layout (modelled on how public affairs teams read a monitoring brief):
1. At a glance: counts per urgency, the nearest deadlines, and any gap in coverage
   (a source that failed, documents not classified yet), so a partial brief never
   looks complete.
2. This window's relevant items by urgency. Documents on the same legislative
   procedure (e.g. a committee report and the amendments to it) are shown as one
   entry, so a file appears once with everything that moved on it.
3. Deadlines still open from earlier briefs: each item is classified once, when it
   is fetched, so without this section a consultation found weeks ago would never
   come back as its closing date nears.
4. Source health.

Everything here is formatting and arithmetic on dates: the model's verdicts
(relevant, urgency, reason) are shown as they were given, never changed.
"""
from __future__ import annotations

import re
from datetime import date

from .models import Item

ORDER = {"act_now": 0, "this_month": 1, "monitor": 2}
HEADINGS = {"act_now": "Act now", "this_month": "This month", "monitor": "Monitor"}
SOON_DAYS = 14  # a deadline this close is flagged at the top, whatever urgency the item was given
MAX_TITLE = 140

# ---- short titles -------------------------------------------------------------------------------
# Official titles carry the full legal form ("Proposal for a REGULATION OF THE EUROPEAN PARLIAMENT AND
# OF THE COUNCIL ... amending Regulations (EU) No 305/2011, (EU) 2016/425, ..."). Half the items are
# longer than 150 characters. The brief links a short form and keeps the full title as the link's
# tooltip; the source page is one click away. Rules, in order:
# 1. A trailing name in brackets ("(Cybersecurity Act 2)", "(Digital Fairness Act)") is what readers
#    call the file: "<document kind>: <name>".
# 2. Otherwise drop fixed boilerplate (addressees, "of the European Parliament and of the Council",
#    long amending/repealing lists), put shouted words in sentence case, and cut at a word.

_INSTITUTION = (r"(?:the\s+)?(?:European\s+Parliament|European\s+Council|Council(?:\s+of\s+the\s+European\s+Union)?|"
                r"European\s+Economic\s+and\s+Social\s+Committee|Committee\s+of\s+the\s+Regions|"
                r"European\s+Central\s+Bank|European\s+Investment\s+Bank|Court\s+of\s+Auditors|Commission)")
_BOILERPLATE = re.compile(
    r"\s*\b(?:from\s+the\s+(?:Commission|High\s+Representative[\w\s]*?Policy)(?:\s+and\s+the\s+(?:Commission|Council))?"
    rf"|to\s+{_INSTITUTION}(?:\s*(?:,|and)\s*{_INSTITUTION})*"
    r"|of\s+the\s+European\s+Parliament\s+and\s+of\s+the\s+Council"
    r"|resulting\s+from\s+interinstitutional\s+negotiations)\b", re.I)
_TAIL = re.compile(r",?\s+(?:and\s+)?(?:amending|repealing)\s+(?:Council\s+)?(?:Regulations?|Directives?|Decisions?)\b.*$")
_EP_PROPOSAL = re.compile(r"\bon the proposal for an? (regulation|directive|decision)\b(?: on\b)?\s*", re.I)
_KIND = re.compile(r"^.{0,60}?\b(?:regulation|directive|decision|recommendation|report|opinion|resolution|"
                   r"communication|agreement)\b", re.I)
_NAME = re.compile(r"\(([^()]*\s[^()]*)\)\s*$")  # trailing "(Two or more words)"
# Shouted institution names keep a capital ("THE EUROPEAN PARLIAMENT" -> "the European Parliament").
_PROPER = {w: w.capitalize() for w in ("COUNCIL", "COMMISSION", "PARLIAMENT", "EUROPEAN", "UNION", "COURT", "JUSTICE",
                                        "AUDITORS", "BANK", "CENTRAL", "ECONOMIC", "SOCIAL", "COMMITTEE", "REGIONS")}
_DOC_WORDS = {"REGULATION", "DIRECTIVE", "DECISION", "RECOMMENDATION", "REPORT", "COMMUNICATION", "OPINION",
              "RESOLUTION", "MOTION", "AGREEMENT", "PROPOSAL", "DRAFT", "JOINT", "IMPLEMENTING", "DELEGATED"}


def _sentence_case(t: str) -> str:
    """Lower-case shouted phrases and document-type words; keep lone acronyms (EU, NIS2, OECD, ENISA)."""
    words = t.split(" ")
    core = [w.strip(",.;:()'’") for w in words]
    caps = [c.isalpha() and c.isupper() and len(c) > 1 or c == "A" for c in core]
    for i, w in enumerate(words):
        if not caps[i] or "(" in w or ")" in w:  # "(EEC, Euratom)" stays as written
            continue
        in_run = (i > 0 and caps[i - 1]) or (i + 1 < len(words) and caps[i + 1])
        if core[i] in _DOC_WORDS or in_run:
            words[i] = w.replace(core[i], _PROPER.get(core[i], core[i].lower()))
    t = " ".join(words)
    return t[:1].upper() + t[1:]


def _drop_repeated_kind(t: str) -> str:
    """"Report Report on X" / "Report annual report 2025" -> the subject alone; "Report Evaluation of X" ->
    "Report: Evaluation of X" (the subject starts with a capital after the boilerplate was removed)."""
    m = re.match(r"^((?:Joint )?(?:Report|Communication))\s+(.*)$", t)
    if not m:
        return t
    if re.match(r"(?i)(on|of|to|from|for|and|pursuant|concerning)\b", m.group(2)):
        return f"{m.group(1)} {m.group(2)[:1].lower()}{m.group(2)[1:]}"  # "Communication On the" -> "on the"
    rest = m.group(2)
    if re.search(rf"(?i)\b{m.group(1).split()[-1]}\b", " ".join(rest.split()[:8])):
        return rest[:1].upper() + rest[1:]
    return f"{m.group(1)}: {rest}"


def short_title(title: str) -> str:
    raw = " ".join(title.split())
    kind = _KIND.match(raw)
    name = _NAME.search(raw)
    if name and kind and len(name.group(1)) <= 60 and len(raw) > MAX_TITLE // 2:
        return f"{_sentence_case(kind.group(0))}: {name.group(1)}"
    t = _BOILERPLATE.sub("", raw)
    t = _drop_repeated_kind(_sentence_case(" ".join(t.split())))
    t = re.sub(r"^Provisional agreement Proposal for an? (regulation|directive|decision)\b",
               r"Provisional agreement on proposed \1:", t)
    t = _EP_PROPOSAL.sub(lambda m: f"on proposed {m.group(1).lower()}: ", t)
    cut = _TAIL.sub("", t)
    if len(cut) >= 60:  # "Proposal for a directive amending Directive 2016/943 on trade secrets" keeps its subject
        t = cut
    if len(t) > MAX_TITLE:
        t = t[:MAX_TITLE].rsplit(" ", 1)[0].rstrip(",;:") + " …"
    return t


# Have Your Say act-type codes, shown in words (the stored doc_type, which the model reads, is unchanged).
ACT_TYPES = {
    "PROP_REG": "proposed regulation", "PROP_DIR": "proposed directive", "PROP_DEC": "proposed decision",
    "REG_IMPL": "implementing regulation", "REG_DEL": "delegated regulation", "DIR_IMPL": "implementing directive",
    "DIR_DEL": "delegated directive", "DEC_IMPL": "implementing decision", "DEC_DEL": "delegated decision",
    "REG": "regulation", "DIR": "directive", "DEC": "decision", "RECO": "recommendation", "REPORT": "report",
    "COMMUNIC": "communication", "EVL": "evaluation", "ACT": "act",
}
_ACT_CODE = re.compile(r"\(([A-Z_]+)\)$")


def doc_type_label(doc_type: str | None) -> str:
    """Spell out Have Your Say codes; anything else (e.g. "(COM)") is left as it is."""
    t = (doc_type or "").replace("opc launched", "public consultation launched")
    return _ACT_CODE.sub(lambda m: f"({ACT_TYPES[m.group(1)]})" if m.group(1) in ACT_TYPES else m.group(0), t)


def _link(it: Item) -> str:
    text = short_title(it.title).replace("[", "(").replace("]", ")")
    full = " ".join(it.title.split()).replace('"', "'")
    tip = f' "{full}"' if text != full else ""
    return f"[{text}]({it.url}{tip})"


def _day(iso: str, today: date) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b}" + (f" {d.year}" if d.year != today.year else "")


def _days_left(iso: str, today: date) -> int:
    return (date.fromisoformat(iso) - today).days


def _deadline(it: Item, today: date) -> str:
    if not it.deadline:
        return ""
    left = _days_left(it.deadline, today)
    when = "closed" if left < 0 else "closes today" if left == 0 else f"{left} day{'s' * (left != 1)} left"
    text = f"deadline {_day(it.deadline, today)} ({when})"
    return f"**{text}**" if 0 <= left <= SOON_DAYS else text


def _meta(it: Item, today: date, variants: dict[str, int], extra: str = "") -> str:
    meta = [doc_type_label(it.doc_type), f"published {_day(it.published, today)}" if it.published else "",
            _deadline(it, today), "secondary source" if it.tier == "secondary" else "", extra]
    n = variants.get(it.uid, 1)
    if n > 1:
        meta.insert(1, f"{n} versions tabled by different political groups")
    return " · ".join(m for m in meta if m)


def _code(it: Item) -> str:
    """Document number, to tell apart documents on the same file (e.g. two committees' draft opinions)."""
    return it.external_id.rsplit(":", 1)[-1] if it.source_id.startswith("ep_") else it.external_id


def _groups(relevant: list[tuple[Item, dict]]) -> list[list[tuple[Item, dict]]]:
    """Items on the same procedure (extra['procedure'], e.g. 2026/0123(COD)) form one group, led by its
    most urgent item; the group is listed under that urgency."""
    by_proc: dict[str, list] = {}
    groups = []
    for pair in relevant:
        proc = pair[0].extra.get("procedure")
        if proc:
            if proc not in by_proc:
                by_proc[proc] = []
                groups.append(by_proc[proc])
            by_proc[proc].append(pair)
        else:
            groups.append([pair])
    key = lambda p: (ORDER.get(p[1]["urgency"], 9), p[0].deadline or "9999", p[0].title)  # noqa: E731
    for g in groups:
        g.sort(key=key)
    groups.sort(key=lambda g: key(g[0]))
    return groups


def render(items: list[tuple[Item, dict]], week_start: date, week_end: date, client: str,
           source_status: dict[str, str], total_screened: int, variants: dict[str, int] | None = None,
           *, open_deadlines: list[tuple[Item, dict]] | None = None, unclassified: int = 0,
           late: set[str] | None = None) -> str:
    """items: (item, verdict) for this window's documents (one per duplicate group).
    open_deadlines: relevant items from earlier windows whose deadline has not passed.
    unclassified: documents in the window still waiting for a verdict.
    late: uids fetched before the window but classified in it (a previous run fell short)."""
    variants, late, today = variants or {}, late or set(), week_end
    open_deadlines = sorted((p for p in open_deadlines or [] if p[0].deadline and _days_left(p[0].deadline, today) >= 0),
                            key=lambda p: p[0].deadline)
    relevant = [(i, v) for i, v in items if v["relevant"]]
    groups = _groups(relevant)
    iso = week_end.isocalendar()
    counts = {k: sum(1 for g in groups if g[0][1]["urgency"] == k) for k in ORDER}
    errors = [sid for sid, st in source_status.items() if not str(st).startswith("ok")]

    out = [
        f"# EU policy brief for {client}: week {iso.year}-W{iso.week:02d}",
        "",
        f"_Window: {_day(week_start.isoformat(), today)} to {_day(week_end.isoformat(), today)} · "
        f"{total_screened} new documents " + (f"· {len(items)} of {len(items) + unclassified} classified so far "
                                              f"(duplicates merged)" if unclassified else "screened")
        + f" · {len(groups)} relevant file{'s' * (len(groups) != 1)} · machine-generated, "
        f"verify every item against its source._",
        "",
        "## At a glance",
        "",
    ]
    if groups:
        parts = [f"{counts[k]} {HEADINGS[k].lower()}" for k in ORDER if counts[k]]
        out.append(f"- **{len(groups)} file{'s' * (len(groups) != 1)} to look at:** {', '.join(parts)}.")
    elif unclassified:
        out.append(f"- **Nothing flagged relevant among the {len(items)} classified so far** (see Incomplete below).")
    else:
        out.append("- **Nothing new flagged relevant** in this window.")
    soon = sorted({it.uid: (it, v) for it, v in relevant + open_deadlines
                   if it.deadline and 0 <= _days_left(it.deadline, today) <= SOON_DAYS}.values(),
                  key=lambda p: p[0].deadline)
    for it, _ in soon[:3]:
        out.append(f"- **Closing soon:** {_link(it)}, {_deadline(it, today).strip('*')}.")
    if len(soon) > 3:
        out.append(f"- {len(soon) - 3} more deadline{'s' * (len(soon) > 4)} within {SOON_DAYS} days below.")
    if unclassified:
        out.append(f"- **Incomplete:** {unclassified} of {unclassified + len(items)} documents in this window "
                   f"are not classified yet (model limit or outage). The next run picks them up.")
    if errors:
        out.append(f"- **Coverage gap:** {', '.join(f'`{s}`' for s in errors)} failed this run, so items from "
                   f"{'that source' if len(errors) == 1 else 'those sources'} may be missing (see Source health).")
    out.append("")

    for k in ORDER:
        section = [g for g in groups if g[0][1]["urgency"] == k]
        if not section:
            continue
        out += [f"## {HEADINGS[k]} ({len(section)})", ""]
        if k == "monitor":  # no action window: one line each, so the brief stays short
            out.append("_No action window yet, so one line each._")
            out.append("")
            for (it, v), *rest in section:
                n = variants.get(it.uid, 1)
                also = (f" ({n} versions tabled)" if n > 1 else "") + (" (classified late)" if it.uid in late else "")
                if rest:
                    also += f" (+ on this file: {', '.join(_code(o) for o, _ in rest)})"
                dl = f" · {_deadline(it, today)}" if it.deadline else ""
                out.append(f"- {_link(it)}{also}{dl}: {v['reason']}")
            out.append("")
            continue
        for (it, v), *rest in section:
            note = "classified late: fetched before this window" if it.uid in late else ""
            proc = it.extra.get("procedure")
            meta = " · ".join(m for m in (_meta(it, today, variants, note),
                                          f"{_code(it)}, procedure {proc}" if proc and rest else "") if m)
            out.append(f"- **{_link(it)}**  ")
            if meta:
                out.append(f"  {meta}  ")
            out.append(f"  _Why:_ {v['reason']}")
            for o, ov in rest:
                out.append(f"  - Same file: {_link(o)} · {_meta(o, today, variants, _code(o))}  ")
                out.append(f"    _Why:_ {ov['reason']}")
        out.append("")

    if open_deadlines:
        out += [f"## Still open from earlier briefs ({len(open_deadlines)})", ""]
        for it, v in open_deadlines:
            when = _day(v.get("classified_on") or it.published or today.isoformat(), today)
            out.append(f"- {_link(it)} · {_deadline(it, today)} · flagged {HEADINGS.get(v['urgency'], v['urgency']).lower()}  ")
            out.append(f"  _Why (as of {when}):_ {v['reason']}")
        out.append("")

    out += ["## Source health", ""]
    out += [f"- `{sid}`: {st}" for sid, st in source_status.items()] or ["- No fetch report found (data/last_fetch.json)."]
    out.append("")
    return "\n".join(out)
