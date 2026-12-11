"""Command line entry point.

  python -m triage.cli fetch          # pull new items from allowlisted official sources
  python -m triage.cli classify       # LLM verdicts for items that have none (Claude subscription, Anthropic API or free Gemini tier)
  python -m triage.cli brief          # write briefs/YYYY-Www.md
  python -m triage.cli run            # fetch + classify + brief (what the weekly job runs)
  python -m triage.cli label-sheet --sample 100   # blind sheet eval/labels.xlsx for hand labelling
  python -m triage.cli eval           # precision / recall against your labels
"""
from __future__ import annotations

import argparse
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


def cmd_fetch(today: date, lookback_days: int | None = None) -> dict:
    cfg = _yaml("sources.yaml")
    since = today - timedelta(days=lookback_days or int(cfg.get("lookback_days", 7)))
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


def cmd_label_sheet(n: int, seed: int) -> int:
    """Write a blind, stratified sample of classified items to eval/labels.xlsx.
    The agent's verdict is deliberately NOT shown, so labels are not anchored on it.
    Refuses to overwrite a sheet that already has labels."""
    from . import labelsheet

    if LABELS.exists() and load_labels(LABELS):
        sys.exit(f"{LABELS} already has labels; move it away first if you really want a new sample.")
    items = store.load_items()
    eligible = set(store.load_verdicts())  # eval can only score items the agent has classified
    rows = labelsheet.sample(items, eligible & set(items), n, seed)
    LABELS.parent.mkdir(exist_ok=True)
    labelsheet.write(LABELS, rows)
    log.info("Wrote %d rows to %s", len(rows), LABELS)
    return len(rows)


def cmd_eval(today: date) -> dict:
    labels = load_labels()
    if not labels:
        sys.exit(f"No labelled rows in {LABELS} yet. Fill label_relevant (yes/no) on the 'Label here' sheet.")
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
    p.add_argument("--lookback-days", type=int, help="fetch: look back N days instead of sources.yaml (backfills)")
    p.add_argument("--sample", type=int, default=100, help="label-sheet: number of items to sample")
    p.add_argument("--seed", type=int, default=42, help="label-sheet: random seed, for a reproducible sample")
    a = p.parse_args(argv)
    today = date.fromisoformat(a.date) if a.date else date.today()
    if a.command == "fetch":
        cmd_fetch(today, a.lookback_days)
    elif a.command == "classify":
        cmd_classify(today, a.limit)
    elif a.command == "brief":
        cmd_brief(today)
    elif a.command == "run":
        cmd_fetch(today, a.lookback_days)
        cmd_classify(today, a.limit)
        cmd_brief(today)
    elif a.command == "label-sheet":
        cmd_label_sheet(a.sample, a.seed)
    elif a.command == "eval":
        cmd_eval(today)


if __name__ == "__main__":
    main()
