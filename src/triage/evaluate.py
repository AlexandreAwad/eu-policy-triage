"""Compare agent verdicts with hand labels (eval/labels.csv)."""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

LABELS = Path("eval/labels.csv")


def load_labels(path: Path = LABELS) -> dict[str, dict]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("label_relevant") or "").strip()]
    return {r["uid"]: r for r in rows}


def _truthy(s: str) -> bool:
    return s.strip().lower() in {"1", "y", "yes", "true", "relevant"}


def score(labels: dict[str, dict], verdicts: dict[str, dict]) -> dict:
    c = Counter()
    urgency_match = urgency_total = 0
    errors = {"false_negatives": [], "false_positives": []}
    for uid, lab in labels.items():
        if uid not in verdicts:
            c["missing_verdict"] += 1
            continue
        gold = _truthy(lab["label_relevant"])
        pred = bool(verdicts[uid]["relevant"])
        c[("tp" if pred else "fn") if gold else ("fp" if pred else "tn")] += 1
        if gold and not pred:
            errors["false_negatives"].append(uid)
        if pred and not gold:
            errors["false_positives"].append(uid)
        if gold and pred and (lab.get("label_urgency") or "").strip():
            urgency_total += 1
            urgency_match += lab["label_urgency"].strip() == verdicts[uid]["urgency"]
    tp, fp, fn = c["tp"], c["fp"], c["fn"]
    return {
        "n": tp + fp + fn + c["tn"],
        "tp": tp, "fp": fp, "fn": fn, "tn": c["tn"],
        "missing_verdict": c["missing_verdict"],
        "recall": tp / (tp + fn) if tp + fn else None,
        "precision": tp / (tp + fp) if tp + fp else None,
        "urgency_agreement": urgency_match / urgency_total if urgency_total else None,
        **errors,
    }
