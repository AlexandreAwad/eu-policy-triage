"""LLM relevance + urgency classification, one structured call per item."""
from __future__ import annotations

import logging
import os
from datetime import date

import time

import requests
import yaml

from .models import Item, Urgency, Verdict

log = logging.getLogger(__name__)

PROVIDER = os.environ.get("TRIAGE_PROVIDER") or "gemini"  # "gemini" (free tier) or "anthropic" (paid)
DEFAULT_MODELS = {"gemini": "gemini-flash-latest", "anthropic": "claude-opus-5-5"}
MODEL = os.environ.get("TRIAGE_MODEL") or DEFAULT_MODELS.get(PROVIDER, "")
MIN_INTERVAL = float(os.environ.get("TRIAGE_MIN_INTERVAL", "6"))  # seconds between calls, to respect free-tier RPM
EFFORT = os.environ.get("TRIAGE_EFFORT", "low")  # Anthropic only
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


class QuotaExhausted(RuntimeError):
    """Free-tier daily quota used up: stop cleanly, the next run continues."""


class GeminiBackend:
    """Google Gemini free tier through its OpenAI-compatible endpoint (needs GEMINI_API_KEY)."""

    URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

    def __init__(self, system: str, token: str | None = None, session=None, min_interval: float = MIN_INTERVAL):
        self.system = system
        self.token = token or os.environ.get("GEMINI_API_KEY")
        if not self.token:
            raise RuntimeError("GEMINI_API_KEY is not set (repo Settings > Secrets and variables > Actions).")
        self.http = session or requests.Session()
        self.min_interval, self._last = min_interval, 0.0

    def _post(self, body: dict, headers: dict):
        """POST, re-POSTing on redirects (requests would turn a redirected POST into a GET)."""
        url = self.URL
        for _ in range(3):
            r = self.http.post(url, json=body, headers=headers, timeout=90, allow_redirects=False)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = requests.compat.urljoin(url, r.headers["location"])
                continue
            return r
        return r

    def __call__(self, user: str) -> Verdict | None:
        body = {
            "model": MODEL,
            "messages": [{"role": "system", "content": self.system}, {"role": "user", "content": user}],
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "verdict", "strict": True, "schema": VERDICT_SCHEMA},
            },
        }
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        for attempt in range(4):
            time.sleep(max(0.0, self.min_interval - (time.monotonic() - self._last)))
            r = self._post(body, headers)
            self._last = time.monotonic()
            if r.status_code != 429:
                break
            wait = int(float(r.headers.get("retry-after", "0") or 0))
            if wait > 120 or attempt == 3:  # daily quota, not a per-minute burst
                raise QuotaExhausted(f"Gemini free-tier quota reached (retry-after={wait}s)")
            time.sleep(max(wait, 30))
        try:
            payload = r.json()
        except ValueError:
            payload = None
        if r.status_code >= 400 or not isinstance(payload, dict) or "choices" not in payload:
            raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:300]!r}")
        text = payload["choices"][0]["message"].get("content") or ""
        try:
            return Verdict.model_validate_json(text)
        except ValueError:
            log.warning("Unparseable model output: %r", text[:200])
            return None


class AnthropicBackend:
    """Paid option: Claude via the Anthropic API (needs ANTHROPIC_API_KEY)."""

    def __init__(self, system: str, client=None):
        import anthropic

        self.client = client or anthropic.Anthropic()
        self.system = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]

    def __call__(self, user: str) -> Verdict | None:
        resp = self.client.beta.messages.parse(
            model=MODEL,
            max_tokens=2000,
            system=self.system,
            messages=[{"role": "user", "content": user}],
            output_format=Verdict,
            output_config={"effort": EFFORT},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            return None
        return resp.parsed_output


VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "urgency": {"type": "string", "enum": [u.value for u in Urgency]},
        "reason": {"type": "string"},
    },
    "required": ["relevant", "urgency", "reason"],
    "additionalProperties": False,
}


class Classifier:
    def __init__(self, profile: dict, backend=None):
        system = build_system(profile)
        if backend is None:
            backend = AnthropicBackend(system) if PROVIDER == "anthropic" else GeminiBackend(system)
        self.backend = backend

    def classify(self, item: Item, today: date) -> Verdict | None:
        v = self.backend(render_item(item, today))
        if v is None:
            log.warning("No verdict for item %s", item.uid)
            return None
        if not v.relevant:
            v.urgency = Urgency.none
        return v


def verdict_row(item: Item, v: Verdict, today: date) -> dict:
    return {
        "uid": item.uid,
        "relevant": v.relevant,
        "urgency": v.urgency.value,
        "reason": v.reason,
        "provider": PROVIDER,
        "model": MODEL,
        "prompt_version": PROMPT_VERSION,
        "classified_on": today.isoformat(),
    }
