"""Command line entry point.

  python -m triage.cli fetch          # pull new items from allowlisted official sources
  python -m triage.cli classify       # LLM verdicts for items that have none (Claude subscription, Anthropic API or free Gemini tier)
  python -m triage.cli brief          # write briefs/YYYY-Www.md
  python -m triage.cli run            # fetch + classify + brief (what the weekly job runs)
  python -m triage.cli label-sheet    # add new items to eval/labels.csv for hand labelling
  python -m triage.cli eval           # precision / recall against your labels
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml

from . import store
from .allowlist import filter_items
from .brief import render
from .evaluate import LABELS, load_labels, score
from .sources import fetch_all

log = logging.getLogger("triage")
CONFIG = Path("config")


def _yaml(name: str) -> dict:
    return yaml.safe_load((CONFIG / name).read_text(encoding="utf-8"))


def cmd_fetch(today: date) -> dict:
    cfg = _yaml("sources.yaml")
    since = today - timedelta(days=int(cfg.get("lookback_days", 7)))
    items, status = fetch_all(cfg["sources"], since)
    items, dropped = filter_items(items, cfg["allowed_domains"])
    seen = store.seen_uids()
    new, batch_uids = [], set()
    for it in items:
        if it.uid in seen or it.uid in batch_uids:
            continue
        it.extra["fetched_on"] = today.isoformat()
        new.append(it)
        batch_uids.add(it.uid)
    store.save_items(new)
    report = {"date": today.isoformat(), "since": since.isoformat(), "sources": status,
              "fetched": len(items), "dropped_not_allowlisted": dropped, "new": len(new)}
    Path("data").mkdir(exist_ok=True)
    Path("data/last_fetch.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    log.info("Fetch report: %s", json.dumps(report))
    return report


def cmd_classify(today: date, limit: int | None = None) -> int:
    from .classifier import PROMPT_VERSION, Classifier, QuotaExhausted, verdict_row

    items = store.load_items()
    verdicts = store.load_verdicts()
    todo = [it for uid, it in items.items()
            if uid not in verdicts or verdicts[uid].get("prompt_version") != PROMPT_VERSION]
    if limit:
        todo = todo[:limit]
    clf = Classifier(_yaml("client_profile.yaml"))
    rows, done, unsaved = [], 0, 0
    step = clf.batch_size
    for start in range(0, len(todo), step):
        chunk = todo[start:start + step]
        try:
            verdicts = clf.classify_many(chunk, today)
        except QuotaExhausted as e:
            log.warning("%s. Stopping after %d items; the rest will be classified next run.", e, done)
            break
        done += len(chunk)
        for it, v in zip(chunk, verdicts):
            if v is not None:
                rows.append(verdict_row(it, v, today))
        unsaved += len(chunk)
        if unsaved >= 10:
            store.save_verdicts(rows)
            rows, unsaved = [], 0
            log.info("Classified %d/%d", done, len(todo))
    store.save_verdicts(rows)
    log.info("Classified %d of %d items", done, len(todo))
    return len(todo)


def cmd_brief(today: date) -> Path:
    profile = _yaml("client_profile.yaml")
    week_start = today - timedelta(days=6)
    items = store.load_items()
    verdicts = store.load_verdicts()
    window = [(it, verdicts[uid]) for uid, it in items.items()
              if uid in verdicts and (it.extra.get("fetched_on") or "") >= week_start.isoformat()]
    status_path = Path("data/last_fetch.json")
    status = json.loads(status_path.read_text())["sources"] if status_path.exists() else {}
    iso = today.isocalendar()
    path = Path("briefs") / f"{iso.year}-W{iso.week:02d}.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(render(window, week_start, today, profile["name"], status, len(window)), encoding="utf-8")
    log.info("Wrote %s", path)
    return path


FIELDS = ["uid", "source_id", "published", "title", "url", "label_relevant", "label_urgency", "notes"]


def cmd_label_sheet() -> int:
    """Append unlabelled items to the CSV. The agent's verdict is deliberately NOT shown,
    so the labels are not anchored on the model's answer."""
    existing: list[dict] = []
    if LABELS.exists():
        with LABELS.open(encoding="utf-8") as f:
            existing = list(csv.DictReader(f))
    have = {r["uid"] for r in existing}
    added = [{"uid": it.uid, "source_id": it.source_id, "published": it.published or "", "title": it.title,
              "url": it.url, "label_relevant": "", "label_urgency": "", "notes": ""}
             for uid, it in store.load_items().items() if uid not in have]
    LABELS.parent.mkdir(exist_ok=True)
    with LABELS.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(existing + added)
    log.info("Added %d rows to %s", len(added), LABELS)
    return len(added)


def cmd_eval(today: date) -> dict:
    labels = load_labels()
    if not labels:
        sys.exit("No labelled rows in eval/labels.csv yet. Run `label-sheet` and fill label_relevant (yes/no).")
    result = score(labels, store.load_verdicts())
    out = Path("eval/results") / f"{today.isoformat()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    fmt = lambda x: "n/a" if x is None else f"{x:.0%}"  # noqa: E731
    print(f"n={result['n']}  recall={fmt(result['recall'])}  precision={fmt(result['precision'])}  "
          f"urgency_agreement={fmt(result['urgency_agreement'])}  (tp={result['tp']} fp={result['fp']} "
          f"fn={result['fn']} tn={result['tn']}, missing={result['missing_verdict']})")
    return result


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="triage")
    p.add_argument("command", choices=["fetch", "classify", "brief", "run", "label-sheet", "eval"])
    p.add_argument("--date", help="Override today's date (YYYY-MM-DD), for backfills and tests")
    p.add_argument("--limit", type=int, help="Classify at most N items (cost control while testing)")
    a = p.parse_args(argv)
    today = date.fromisoformat(a.date) if a.date else date.today()
    if a.command == "fetch":
        cmd_fetch(today)
    elif a.command == "classify":
        cmd_classify(today, a.limit)
    elif a.command == "brief":
        cmd_brief(today)
    elif a.command == "run":
        cmd_fetch(today)
        cmd_classify(today, a.limit)
        cmd_brief(today)
    elif a.command == "label-sheet":
        cmd_label_sheet()
    elif a.command == "eval":
        cmd_eval(today)


if __name__ == "__main__":
    main()
