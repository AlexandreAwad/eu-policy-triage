"""LLM relevance + urgency classification, one structured call per item."""
from __future__ import annotations

import logging
import os
from datetime import date

import anthropic
import yaml

from .models import Item, Urgency, Verdict

log = logging.getLogger(__name__)

MODEL = os.environ.get("TRIAGE_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("TRIAGE_EFFORT", "low")
PROMPT_VERSION = "v1"

SYSTEM_TEMPLATE = """You are a public affairs analyst triaging EU policy documents for one client.
Decide, for a single document, whether it is relevant to the client and how urgently they should act.

Rules:
- Judge only from the document metadata and text provided. Do not invent facts, dates or content.
- Relevant means it plausibly affects one of the client's policy interests, directly or indirectly
  (e.g. a horizontal rule that changes obligations for digital product makers or IT suppliers).
- Missing a relevant item is worse than flagging a borderline one: when genuinely unsure, mark it relevant with urgency "monitor".
- If not relevant, urgency must be "none".
- The reason is one sentence a busy analyst can verify against the source. Name the specific interest it touches.

Client profile:
{profile}
"""


def build_system(profile: dict) -> str:
    return SYSTEM_TEMPLATE.format(profile=yaml.safe_dump(profile, sort_keys=False, allow_unicode=True))


def render_item(item: Item, today: date) -> str:
    lines = [
        f"Today's date: {today.isoformat()}",
        f"Source: {item.source_name} ({item.tier} source)",
        f"Document type: {item.doc_type or 'unknown'}",
        f"Title: {item.title}",
    ]
    if item.published:
        lines.append(f"Published: {item.published}")
    if item.deadline:
        lines.append(f"Deadline / feedback closes: {item.deadline}")
    if item.extra.get("topics"):
        lines.append(f"Topics: {item.extra['topics']}")
    if item.summary:
        lines.append(f"Summary: {item.summary}")
    return "\n".join(lines)


class Classifier:
    def __init__(self, profile: dict, client: anthropic.Anthropic | None = None):
        self.client = client or anthropic.Anthropic()
        self.system = [{"type": "text", "text": build_system(profile), "cache_control": {"type": "ephemeral"}}]

    def classify(self, item: Item, today: date) -> Verdict | None:
        resp = self.client.beta.messages.parse(
            model=MODEL,
            max_tokens=2000,
            system=self.system,
            messages=[{"role": "user", "content": render_item(item, today)}],
            output_format=Verdict,
            output_config={"effort": EFFORT},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            log.warning("Model declined item %s", item.uid)
            return None
        v = resp.parsed_output
        if v is not None and not v.relevant:
            v.urgency = Urgency.none
        return v


def verdict_row(item: Item, v: Verdict, today: date) -> dict:
    return {
        "uid": item.uid,
        "relevant": v.relevant,
        "urgency": v.urgency.value,
        "reason": v.reason,
        "model": MODEL,
        "effort": EFFORT,
        "prompt_version": PROMPT_VERSION,
        "classified_on": today.isoformat(),
    }
