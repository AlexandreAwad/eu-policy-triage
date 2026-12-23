"""Command line entry point.

  python -m triage.cli fetch          # pull new items from allowlisted official sources
  python -m triage.cli texts          # download a bounded excerpt of each new document (data/texts.jsonl)
  python -m triage.cli classify       # LLM verdicts per client for this week's items (Claude subscription, Anthropic API or free Gemini tier)
  python -m triage.cli brief          # write briefs/<client>/YYYY-Www.md
  python -m triage.cli brief --due-only   # only clients whose alert day is today (what the scheduled job runs)
  python -m triage.cli due            # list clients whose alert day is today (the job skips the run if none)
  python -m triage.cli run            # fetch + texts + classify + brief (what the weekly job runs)
  python -m triage.cli new-client company.pdf   # draft config/clients/<name>.yaml from an annual report or client brief
  python -m triage.cli label-sheet --sample 100   # blind sheet eval/labels.xlsx for hand labelling
  python -m triage.cli eval           # precision / recall against your labels (SecureCo)
  python -m triage.cli classify --eval-items   # re-classify only the labelled items (before/after a prompt change)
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
from .clients import load_clients
from .dedupe import canonical_map
from .evaluate import LABELS, load_labels, score
from .onboarding import DAYS, alert_days, is_due, window_days
from .sources import fetch_all

log = logging.getLogger("triage")
CONFIG = Path("config")
# classify looks back further than one brief window, so documents a run could not classify
# (model quota, outage, time limit) are picked up by the next run instead of being dropped.
CLASSIFY_DAYS = 14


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


def cmd_texts(today: date, uids: set[str] | None = None) -> int:
    """Download the opening text of documents that do not have one yet (bounded, cached)."""
    from .doctext import fetch_text

    items = store.load_items()
    have = store.load_texts()
    pool = {u: items[u] for u in uids if u in items} if uids is not None else _week_items(items, today)
    todo = [it for uid, it in pool.items() if uid not in have]
    rows, failed = [], 0
    for n, it in enumerate(todo, 1):
        try:
            text = fetch_text(it)
        except Exception as e:  # noqa: BLE001 - one missing text must not stop the run; the title is still classified
            log.warning("No text for %s (%s): %s", it.external_id, it.source_id, e)
            failed += 1
            continue
        rows.append({"uid": it.uid, "text": text or "", "fetched_on": today.isoformat()})
        if len(rows) >= 20:
            store.save_texts(rows)
            rows = []
            log.info("Texts %d/%d", n, len(todo))
    store.save_texts(rows)
    log.info("Fetched text for %d of %d documents (%d failed, classified on title only)",
             len(todo) - failed, len(todo), failed)
    return len(todo)


def _week_items(items: dict, today: date, days: int = 7) -> dict:
    """Items fetched in the `days` days ending today (bounded above too, so --date backfills
    do not pick up documents fetched after that date)."""
    week_start, end = (today - timedelta(days=days - 1)).isoformat(), today.isoformat()
    return {uid: it for uid, it in items.items() if week_start <= (it.extra.get("fetched_on") or "") <= end}


def _groups(pool: dict) -> dict[str, list[str]]:
    """Representative uid -> all uids in its duplicate group (representative first)."""
    groups: dict[str, list[str]] = {}
    for uid, rep in canonical_map(list(pool.values())).items():
        groups.setdefault(rep, [rep])
        if uid != rep:
            groups[rep].append(uid)
    return groups


def cmd_classify(today: date, limit: int | None = None, client: str | None = None, eval_items: bool = False) -> int:
    """Classify this week's items for every enabled client. Items are grouped first so
    the five group versions of one EP resolution cost one verdict, copied to the others."""
    from .classifier import PROMPT_VERSION, Classifier, QuotaExhausted, verdict_row

    all_items = store.load_items()
    if eval_items:
        pool = {uid: all_items[uid] for uid in load_labels() if uid in all_items}
        clients = load_clients(client or store.DEFAULT_CLIENT)
    else:
        pool = _week_items(all_items, today, CLASSIFY_DAYS)
        clients = load_clients(client)
    texts = {uid: r["text"] for uid, r in store.load_texts().items() if r.get("text")}
    groups = _groups(pool)
    total = 0
    for cid, profile in clients.items():
        # A weekly run classifies only documents with no verdict at all: the lookback is 14 days, and
        # a document already judged (by any prompt version) keeps the verdict its brief showed.
        # An eval run re-classifies every labelled item that has no verdict from the current prompt.
        verdicts = store.load_client_verdicts(cid, PROMPT_VERSION if eval_items else None,
                                              skip_eval=not eval_items)
        todo, copied = [], []
        for rep, members in groups.items():
            judged = next((m for m in members if m in verdicts), None)
            if judged is None:
                todo.append(all_items[rep])
            elif not eval_items:  # a new duplicate of an already judged document: copy, no model call
                copied += [{**verdicts[judged], "uid": m, "duplicate_of": judged, "classified_on": today.isoformat()}
                           for m in members if m not in verdicts]
        store.save_verdicts(copied)
        if limit:
            todo = todo[:limit]
        log.info("Client %s: %d documents to classify (%d with text)", cid, len(todo),
                 sum(it.uid in texts for it in todo))
        clf = Classifier(profile)
        done = failed_batches = 0
        for start in range(0, len(todo), clf.batch_size):
            chunk = todo[start:start + clf.batch_size]
            try:
                got = clf.classify_many(chunk, today, texts)
            except QuotaExhausted as e:
                log.warning("%s. Stopping after %d items; the rest will be classified next run.", e, done)
                return total + done
            except Exception as e:  # noqa: BLE001 - e.g. provider overloaded after retries: skip this batch, keep going
                log.warning("Batch of %d skipped (%s); it will be retried next run.", len(chunk), e)
                failed_batches += 1
                if failed_batches >= 3:
                    # Stop, but do not crash: the brief step still runs with what was classified.
                    log.warning("Provider failed 3 batches. Stopping after %d items; the rest will be "
                                "classified next run.", done)
                    break
                continue
            rows = []
            for it, v in zip(chunk, got):
                if v is None:
                    continue
                row = verdict_row(it, v, today, cid, it.uid in texts)
                if eval_items:
                    row["eval"] = True
                rows.append(row)
                for dup in groups[it.uid][1:]:
                    if eval_items or dup not in verdicts:  # never overwrite a verdict a brief already showed
                        rows.append({**row, "uid": dup, "duplicate_of": it.uid})
            store.save_verdicts(rows)
            done += len(chunk)
            log.info("Client %s: classified %d/%d", cid, done, len(todo))
        total += done
    return total


def cmd_due(today: date) -> list[str]:
    """Client ids whose alert day is today. Printed one per line for the workflow."""
    due = [cid for cid, p in load_clients().items() if is_due(p, today)]
    print("\n".join(due))
    return due


def cmd_brief(today: date, client: str | None = None, due_only: bool = False) -> list[Path]:
    """One brief per client. A client with several alert days a week gets one brief per alert day,
    covering the days since its previous one; with a single day it covers the last 7 days."""
    all_items = store.load_items()
    status_path = Path("data/last_fetch.json")
    status = json.loads(status_path.read_text(encoding="utf-8"))["sources"] if status_path.exists() else {}
    iso = today.isocalendar()
    paths = []
    for cid, profile in load_clients(client).items():
        if due_only and not is_due(profile, today):
            continue
        days = window_days(profile, today) if is_due(profile, today) else 7
        start, end = (today - timedelta(days=days - 1)).isoformat(), today.isoformat()
        items = _week_items(all_items, today, days)
        verdicts = store.load_client_verdicts(cid, until=end, skip_eval=True)
        first = store.first_classified(cid, until=end)
        # Fetched before this window but first classified in it, because an earlier run fell short.
        late = {uid for uid, d in first.items()
                if d >= start and uid in all_items and (all_items[uid].extra.get("fetched_on") or "") < start}
        pool = {**items, **{uid: all_items[uid] for uid in late}}
        window, variants, unclassified = [], {}, 0
        for rep, members in _groups(pool).items():
            shown = rep if rep in verdicts else next((m for m in members if m in verdicts), None)
            if shown is None:
                unclassified += 1
                continue
            window.append((all_items[shown], verdicts[shown]))
            variants[shown] = len(members)
        open_deadlines = [(all_items[uid], v) for uid, v in verdicts.items()
                          if v["relevant"] and uid in all_items and uid not in pool and not v.get("duplicate_of")
                          and (all_items[uid].deadline or "") >= end
                          and (all_items[uid].extra.get("fetched_on") or "") <= end]
        suffix = f"-{DAYS[today.weekday()]}" if len(alert_days(profile)) > 1 and is_due(profile, today) else ""
        path = Path("briefs") / cid / f"{iso.year}-W{iso.week:02d}{suffix}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(window, today - timedelta(days=days - 1), today, profile["name"], status,
                               len(items), variants, open_deadlines=open_deadlines,
                               unclassified=unclassified, late=late), encoding="utf-8")
        log.info("Wrote %s", path)
        paths.append(path)
    return paths


def cmd_new_client(source: Path, client_id: str | None) -> Path:
    from .classifier import generate
    from .clients import draft_profile, write_profile

    if not source.exists():
        sys.exit(f"File not found: {source}")
    path = write_profile(draft_profile(source, generate), client_id)
    print(f"Draft profile written to {path}.\nRead it, fix anything wrong, set 'enabled: true', then commit it. "
          f"From the next run, the brief for this client goes to briefs/{path.stem}/.")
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


def cmd_eval(today: date, prompt_version: str | None = None, labels_path: str | None = None) -> dict:
    """Labels were made for SecureCo, so this always scores SecureCo's verdicts.
    --prompt-version v1 reproduces the title-only baseline; default = latest verdict per item."""
    labels = load_labels(Path(labels_path) if labels_path else None)
    if not labels:
        sys.exit(f"No labelled rows in {LABELS} yet. Fill label_relevant (yes/no) on the 'Label here' sheet.")
    result = score(labels, store.load_client_verdicts(store.DEFAULT_CLIENT, prompt_version))
    tag = f"-{prompt_version}" if prompt_version else ""
    out = Path("eval/results") / f"{today.isoformat()}{tag}.json"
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
    p.add_argument("command", choices=["fetch", "texts", "classify", "brief", "due", "run", "new-client", "label-sheet", "eval"])
    p.add_argument("path", nargs="?", help="new-client: PDF (or .txt/.md) about the client")
    p.add_argument("--client", help="Only this client id (file name in config/clients/, without .yaml)")
    p.add_argument("--due-only", action="store_true", help="brief: only clients whose alert day is today")
    p.add_argument("--eval-items", action="store_true", help="classify: only the items labelled in eval/labels.xlsx")
    p.add_argument("--prompt-version", help="eval: score only verdicts from this prompt version (v1 = title only)")
    p.add_argument("--labels", help="eval: another label file, e.g. eval/labels_blind_v1.xlsx")
    p.add_argument("--date", help="Override today's date (YYYY-MM-DD), for backfills and tests")
    p.add_argument("--limit", type=int, help="Classify at most N items (cost control while testing)")
    p.add_argument("--lookback-days", type=int, help="fetch: look back N days instead of sources.yaml (backfills)")
    p.add_argument("--sample", type=int, default=100, help="label-sheet: number of items to sample")
    p.add_argument("--seed", type=int, default=42, help="label-sheet: random seed, for a reproducible sample")
    a = p.parse_args(argv)
    today = date.fromisoformat(a.date) if a.date else date.today()
    if a.command == "fetch":
        cmd_fetch(today, a.lookback_days)
    elif a.command == "texts":
        cmd_texts(today, set(load_labels()) if a.eval_items else None)
    elif a.command == "classify":
        cmd_classify(today, a.limit, a.client, a.eval_items)
    elif a.command == "brief":
        cmd_brief(today, a.client, a.due_only)
    elif a.command == "due":
        cmd_due(today)
    elif a.command == "run":
        cmd_fetch(today, a.lookback_days)
        cmd_texts(today)
        cmd_classify(today, a.limit, a.client)
        cmd_brief(today, a.client)
    elif a.command == "new-client":
        if not a.path:
            p.error("new-client needs a file: python -m triage.cli new-client path/to/company.pdf")
        cmd_new_client(Path(a.path), a.client)
    elif a.command == "label-sheet":
        cmd_label_sheet(a.sample, a.seed)
    elif a.command == "eval":
        cmd_eval(today, a.prompt_version, a.labels)


if __name__ == "__main__":
    main()
