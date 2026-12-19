"""Client profiles: one YAML file per client in config/clients/, one brief per client.

A new client can be drafted from a PDF about the company (annual report, website
print-out, capability statement...): the model reads it and proposes a profile in
the same shape as the hand-written ones. The draft is written with `enabled: false`
so a person reads it before it drives anything: the profile is the single most
important input to the classifier, and a wrong interest list silently changes
every verdict.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

CLIENTS = Path("config/clients")
MAX_PDF_CHARS = 30_000  # ~8k tokens: enough for a company description, bounded for the plan's limits

DEFAULT_URGENCY = {
    "act_now": "An open consultation, call for evidence, vote or deadline within the next 14 days that directly concerns an interest above.",
    "this_month": "Relevant procedural step (proposal adopted, committee report, trilogue, implementing act draft) where input is possible in the coming weeks.",
    "monitor": "Relevant but early-stage, informational, or no action window yet.",
}


class ClientProfile(BaseModel):
    """What the model must return when drafting a profile from a document."""

    name: str = Field(description="Company or organisation name as written in the document.")
    description: str = Field(description="3-5 sentences: sector, size, where it is based and sells, products/services, "
                                         "anything that changes which EU rules apply (e.g. uses AI, handles health data).")
    policy_interests: list[str] = Field(description="5-9 EU policy files or areas this client must follow, each "
                                                    "'Name of law or area: the specific angle that matters to them'. "
                                                    "Name concrete EU acts where you can (e.g. NIS2 Directive, AI Act).")
    not_interested_in: str = Field(description="One or two sentences listing policy areas that are clearly out of "
                                               "scope for this client, to cut false alarms.")
    evidence: list[str] = Field(description="Short quotes or facts from the document that justify the interests.")


PROFILE_SYSTEM = """You are a senior EU public affairs consultant onboarding a new client.
From the document provided, write the client's monitoring profile: who they are and which EU policy
files they must follow. Rules:
- Base every interest on something in the document (cite it in evidence). Do not invent facts about the company.
- Prefer named EU acts and live files (e.g. Cyber Resilience Act, AI Act, European Health Data Space, Data Act)
  over vague areas, and say which angle matters (obligations, funding, procurement, standards...).
- Include indirect but material exposures (e.g. a software vendor selling to hospitals is affected by health data rules).
- not_interested_in should exclude big policy areas with no plausible link, so the weekly brief stays short."""


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "client"


def load_clients(only: str | None = None, include_disabled: bool = False) -> dict[str, dict]:
    """client id (file stem) -> profile dict, enabled clients only unless asked."""
    out = {}
    for path in sorted(CLIENTS.glob("*.yaml")):
        profile = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if only and path.stem != only:
            continue
        if only or include_disabled or profile.get("enabled", True):
            out[path.stem] = profile
    if only and not out:
        raise SystemExit(f"No client '{only}' in {CLIENTS}/ (have: {', '.join(p.stem for p in CLIENTS.glob('*.yaml'))})")
    return out


# Fields that steer scheduling or record provenance; the classifier never sees them.
BOOKKEEPING = {"enabled", "generated_from", "evidence", "alert_days", "onboarded", "user_type"}


def for_prompt(profile: dict) -> dict:
    """The part of a profile the classifier sees (drop bookkeeping fields)."""
    return {k: v for k, v in profile.items() if k not in BOOKKEEPING}


def pdf_text(path: Path, limit: int = MAX_PDF_CHARS) -> str:
    from pypdf import PdfReader

    chunks, size = [], 0
    for page in PdfReader(str(path)).pages:
        t = page.extract_text() or ""
        chunks.append(t)
        size += len(t)
        if size >= limit:
            break
    text = " ".join(" ".join(chunks).split())
    if not text:
        raise SystemExit(f"No text found in {path} (scanned image PDF?). Export it with selectable text and retry.")
    return text[:limit]


def draft_profile(source: Path, generate) -> dict:
    """generate(system, user, model_cls) -> model instance; provided by the classifier backends."""
    text = pdf_text(source) if source.suffix.lower() == ".pdf" else source.read_text(encoding="utf-8")[:MAX_PDF_CHARS]
    p: ClientProfile = generate(PROFILE_SYSTEM, f"Document about the client ({source.name}):\n\n{text}", ClientProfile)
    return {
        "name": p.name,
        "enabled": False,
        "generated_from": f"{source.name} on {date.today().isoformat()}",
        "description": p.description,
        "policy_interests": p.policy_interests,
        "not_interested_in": p.not_interested_in,
        "urgency_guide": DEFAULT_URGENCY,
        "evidence": p.evidence,
    }


def write_profile(profile: dict, client_id: str | None = None) -> Path:
    CLIENTS.mkdir(parents=True, exist_ok=True)
    path = CLIENTS / f"{client_id or slug(profile['name'])}.yaml"
    if path.exists():
        raise SystemExit(f"{path} already exists; pass --client with another id or delete it first.")
    header = ("# Drafted by the model from a document about the client. READ IT before enabling:\n"
              "# every verdict for this client depends on these interests. Edit freely, then set enabled: true.\n")
    path.write_text(header + yaml.safe_dump(profile, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
    return path
