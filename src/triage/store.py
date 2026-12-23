"""Plain JSON/JSONL files committed to the repo: easy to audit, no database."""
from __future__ import annotations

import json
from pathlib import Path

from .models import Item

DATA = Path("data")


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def seen_uids() -> set[str]:
    return {r["uid"] for r in _read_jsonl(DATA / "items.jsonl")}


def save_items(items: list[Item]) -> None:
    _append_jsonl(DATA / "items.jsonl", [i.to_dict() for i in items])


def load_items() -> dict[str, Item]:
    return {r["uid"]: Item.from_dict(r) for r in _read_jsonl(DATA / "items.jsonl")}


def load_verdicts() -> dict[str, dict]:
    """Latest verdict per item uid (later lines win)."""
    return {r["uid"]: r for r in _read_jsonl(DATA / "verdicts.jsonl")}


def save_verdicts(rows: list[dict]) -> None:
    _append_jsonl(DATA / "verdicts.jsonl", rows)


DEFAULT_CLIENT = "secureco"  # verdicts written before multi-client support belong to this client


def load_texts() -> dict[str, dict]:
    """Cached document excerpts per item uid (see doctext.py)."""
    return {r["uid"]: r for r in _read_jsonl(DATA / "texts.jsonl")}


def save_texts(rows: list[dict]) -> None:
    _append_jsonl(DATA / "texts.jsonl", rows)


def _client_rows(client: str, until: str | None, skip_eval: bool):
    for r in _read_jsonl(DATA / "verdicts.jsonl"):
        if r.get("client", DEFAULT_CLIENT) != client:
            continue
        if until and (r.get("classified_on") or "") > until:  # --date backfills must not read the future
            continue
        if skip_eval and r.get("eval"):  # eval re-runs (any provider) never feed a client's brief
            continue
        yield r


def first_classified(client: str, until: str | None = None) -> dict[str, str]:
    """uid -> date of the first (non-eval) verdict for this client, to spot documents classified
    after the brief that should have carried them (a previous run fell short)."""
    out: dict[str, str] = {}
    for r in _client_rows(client, until, skip_eval=True):
        if r.get("classified_on"):
            out[r["uid"]] = min(out.get(r["uid"], r["classified_on"]), r["classified_on"])
    return out


def load_client_verdicts(client: str, prompt_version: str | None = None, until: str | None = None,
                         skip_eval: bool = False) -> dict[str, dict]:
    """Latest verdict per item uid for one client (optionally one prompt version only, only verdicts
    written up to a date, or without eval re-runs)."""
    out = {}
    for r in _client_rows(client, until, skip_eval):
        if prompt_version and r.get("prompt_version") != prompt_version:
            continue
        out[r["uid"]] = r
    return out
