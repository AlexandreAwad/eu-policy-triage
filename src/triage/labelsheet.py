"""Blind label sheet (eval/labels.xlsx) for measuring recall and precision.

The model's verdicts are deliberately NOT written to the sheet, so hand labels
are not anchored on the model's answer. Excel is used instead of CSV because a
CSV round-trips badly through Excel on non-English Windows (semicolons,
ANSI encoding); an .xlsx reads back the same everywhere.
"""
from __future__ import annotations

import random
import re
from collections import defaultdict

from .models import Item

COLUMNS = [  # (header, width)
    ("uid", 18), ("source", 16), ("published", 11), ("doc_type", 28), ("title", 70),
    ("link", 14), ("context", 50), ("label_relevant", 15), ("label_urgency", 15), ("notes", 40),
]
SOURCE_SHORT = {"eurlex_preparatory": "EUR-Lex", "have_your_say": "Have Your Say", "ep_procedures": "EP documents",
                "ep_committees": "EP committees", "enisa_publications": "ENISA"}

# Broad terms used ONLY to make sure the sample is not 95% obviously irrelevant
# (agriculture, fisheries...). Wider than the client's topics on purpose, so the
# sample still contains plenty of hard "near misses". Independent of the model.
DIGITAL = re.compile(
    r"cyber|digital|data|software|\bict\b|network|telecom|electronic|internet|online|platform|"
    r"artificial intelligence|\bai\b|algorithm|cloud|semiconductor|chip|product|standard|"
    r"security|resilien|critical|infrastructure|encrypt|identity|surveillance|communication",
    re.I,
)

GUIDE = [
    ("How to label (about 1 hour)", True),
    ("", False),
    ("The rule: mark 'yes' if SecureCo's public affairs lead would want this item in Friday's brief because it "
     "could change obligations, costs or opportunities for SecureCo. Judge for this client only, not 'relevant in "
     "general': the agent was given the same profile (config/clients/secureco.yaml).", False),
    ("", False),
    ("SecureCo: Spanish cybersecurity company, about 400 staff; sells ML-based network-detection software and "
     "managed security services to companies and public administrations.", False),
    ("Interests: NIS2; Cyber Resilience Act; AI Act (esp. detection AI); EU cybersecurity certification "
     "(Cybersecurity Act, EUCC, EUCS); public procurement of IT/security services and digital sovereignty; data rules "
     "affecting security operations (GDPR enforcement, Data Act, incident data sharing); EU cyber funding "
     "(Digital Europe, Cyber Solidarity Act).", False),
    ("Not interested: agriculture, fisheries, transport safety, health products, financial prudential rules "
     "(unless they create ICT-risk obligations for suppliers), anything with no plausible link to cybersecurity, "
     "digital products, AI or IT procurement.", False),
    ("", False),
    ("Steps", True),
    ("1. Go to the 'Label here' sheet. For each row, read the title (open the link if the title is not enough).", False),
    ("2. Pick yes or no in label_relevant. Every row needs one. When unsure, decide anyway and write why in notes.", False),
    ("3. Optional: for 'yes' rows, pick label_urgency (act_now / this_month / monitor). This measures urgency agreement.", False),
    ("4. Do not look at the brief or data/verdicts.jsonl before you finish: the point is a blind judgement.", False),
    ("5. Save (keep .xlsx format), then run the command below.", False),
    ("", False),
    ("Borderline cases: decide once, write the rule in notes, apply it consistently", True),
    ("- Broad digital files that touch security obligations (e.g. product rules, standardisation, critical "
     "communications, data spaces with security requirements): yes only if they plausibly create or change "
     "obligations for the client.", False),
    ("- Pure implementation or statistics reports with no new obligation: usually no.", False),
    ("- Consultations open on the client's laws (NIS2, CRA, AI Act) are yes even if technical.", False),
    ("", False),
    ("Urgency", True),
    ("act_now = a deadline or vote within about 2 weeks, or a consultation closing soon on a core file. "
     "this_month = matters within about a month. monitor = relevant but no near deadline.", False),
    ("", False),
    ("After labelling (PowerShell, in the repo folder)", True),
    ("git pull   (gets the agent's verdicts, which stay hidden until now)", False),
    ("pip install -r requirements.txt   (once; adds openpyxl to read this file)", False),
    ("$env:PYTHONPATH = 'src'", False),
    ("python -m triage.cli eval", False),
    ("It prints recall, precision and urgency agreement and saves eval/results/<date>.json "
     "(lists the uids of misses and false alarms for error analysis).", False),
]


def sample(items: dict[str, Item], eligible: set[str], n: int, seed: int) -> list[Item]:
    """Stratified sample: an equal share per source, and inside each source about
    half from broadly digital titles and half from the rest, chosen at random."""
    rng = random.Random(seed)
    by_src: dict[str, list[Item]] = defaultdict(list)
    for uid, it in sorted(items.items()):
        if uid in eligible:
            by_src[it.source_id].append(it)
    picked: list[Item] = []
    sources = sorted(by_src, key=lambda s: len(by_src[s]))
    for i, src in enumerate(sources):
        quota = (n - len(picked)) // (len(sources) - i)  # smaller sources hand spare quota on
        pool = by_src[src]
        dig = [it for it in pool if DIGITAL.search(f"{it.title} {it.summary or ''}")]
        rest = [it for it in pool if it not in dig]
        rng.shuffle(dig)
        rng.shuffle(rest)
        take_d = min(len(dig), max(quota - len(rest), quota // 2))
        chosen = dig[:take_d] + rest[: quota - take_d]
        picked += chosen
    rng.shuffle(picked)  # mix sources so labelling order carries no signal
    return picked


def _context(it: Item) -> str:
    bits = []
    if it.deadline:
        bits.append(f"Feedback deadline: {it.deadline}")
    if it.extra.get("procedure"):
        bits.append(f"Procedure: {it.extra['procedure']}")
    if it.summary and it.summary.strip() != it.title.strip():
        bits.append(it.summary.strip()[:300])
    return " | ".join(bits)


def write(path, rows: list[Item], existing: list[dict] | None = None) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Label here"
    ws.append([h for h, _ in COLUMNS])
    for r in existing or []:
        ws.append([r.get(h, "") for h, _ in COLUMNS])
    for it in rows:
        ws.append([it.uid, SOURCE_SHORT.get(it.source_id, it.source_id), it.published or "", it.doc_type or "",
                   it.title, "open", _context(it), "", "", ""])
    link_col = [h for h, _ in COLUMNS].index("link") + 1
    for row in range(2, ws.max_row + 1):
        uid = ws.cell(row, 1).value
        it = next((x for x in rows if x.uid == uid), None)
        if it:
            c = ws.cell(row, link_col)
            c.hyperlink = it.url
            c.style = "Hyperlink"
    for i, (_, w) in enumerate(COLUMNS, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    head = PatternFill("solid", fgColor="1F3864")
    todo = PatternFill("solid", fgColor="FFF2CC")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head
    rel = [h for h, _ in COLUMNS].index("label_relevant") + 1
    urg = rel + 1
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        row[rel - 1].fill = todo
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    last = ws.max_row
    dv_rel = DataValidation(type="list", formula1='"yes,no"', allow_blank=True)
    dv_urg = DataValidation(type="list", formula1='"act_now,this_month,monitor"', allow_blank=True)
    ws.add_data_validation(dv_rel)
    ws.add_data_validation(dv_urg)
    L = ws.cell(1, rel).column_letter
    U = ws.cell(1, urg).column_letter
    dv_rel.add(f"{L}2:{L}{last}")
    dv_urg.add(f"{U}2:{U}{last}")

    g = wb.create_sheet("Guide", 0)
    g.column_dimensions["A"].width = 120
    for text, bold in GUIDE:
        g.append([text])
        c = g.cell(g.max_row, 1)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        if bold:
            c.font = Font(bold=True, size=12)
    wb.active = 0
    wb.save(path)


def read(path) -> list[dict]:
    from openpyxl import load_workbook

    ws = load_workbook(path, read_only=True, data_only=True)["Label here"]
    rows = ws.iter_rows(values_only=True)
    header = [str(h or "").strip() for h in next(rows)]
    return [{h: ("" if v is None else str(v)) for h, v in zip(header, r)} for r in rows if any(r)]
