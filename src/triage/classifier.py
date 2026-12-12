"""LLM relevance + urgency classification, one structured call per item."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from datetime import date

import requests
import yaml

from .models import Item, Urgency, Verdict

log = logging.getLogger(__name__)



def pick_provider(env=os.environ) -> str:
    """TRIAGE_PROVIDER wins. Otherwise use whichever credential is present:
    Claude subscription token > Anthropic API key > free Gemini tier."""
    if env.get("TRIAGE_PROVIDER"):
        return env["TRIAGE_PROVIDER"]
    if env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return "claude-code"
    if env.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    return "gemini"


# "claude-code" = Claude Pro/Max subscription through the Claude Code CLI (needs CLAUDE_CODE_OAUTH_TOKEN)
# "anthropic"   = pay-per-token Anthropic API (needs ANTHROPIC_API_KEY)
# "gemini"      = Google Gemini free tier (needs GEMINI_API_KEY)
PROVIDER = pick_provider()
DEFAULT_MODELS = {"gemini": "gemini-flash-latest", "anthropic": "claude-opus-5-5", "claude-code": "claude-opus-5-5"}
MODEL = os.environ.get("TRIAGE_MODEL") or DEFAULT_MODELS.get(PROVIDER, "")
MIN_INTERVAL = float(os.environ.get("TRIAGE_MIN_INTERVAL", "6"))  # seconds between calls, to respect free-tier RPM
EFFORT = os.environ.get("TRIAGE_EFFORT", "low")  # Claude providers only
BATCH = int(os.environ.get("TRIAGE_BATCH", "10"))  # items per call (claude-code and gemini)
PROMPT_VERSION = "v2"  # v2: the model also reads an excerpt of the document text

SYSTEM_TEMPLATE = """You are a public affairs analyst triaging EU policy documents for one client.
Decide, for a single document, whether it is relevant to the client and how urgently they should act.

Rules:
- Judge only from the document metadata and text provided. Do not invent facts, dates or content.
- When a document excerpt is given, base the verdict on what the document actually does (its scope, who gets
  obligations), not on the title alone: titles often hide the digital or security angle, or overstate it.
  The excerpt is only the opening of the document, so absence of a topic in it is weak evidence.
- Relevant means it plausibly affects one of the client's policy interests, directly or indirectly
  (e.g. a horizontal rule that changes obligations for digital product makers or IT suppliers).
- Missing a relevant item is worse than flagging a borderline one: when genuinely unsure, mark it relevant with urgency "monitor".
- If not relevant, urgency must be "none".
- The reason is one sentence a busy analyst can verify against the source. Name the specific interest it touches.
- "monitor" is for items that genuinely touch an interest but have no action window. A document that only
  mentions digital, data or security in passing, without changing obligations, costs or opportunities for
  this client, is not relevant.

Client profile:
{profile}
"""


def build_system(profile: dict) -> str:
    from .clients import for_prompt

    return SYSTEM_TEMPLATE.format(profile=yaml.safe_dump(for_prompt(profile), sort_keys=False, allow_unicode=True))


def render_item(item: Item, today: date, text: str | None = None) -> str:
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
    if item.summary and not (text and item.summary[:200] in text):
        lines.append(f"Summary: {item.summary}")
    if text:
        lines.append(f"Document excerpt (opening of the official text, may be cut):\n{text}")
    return "\n".join(lines)


BATCH_RULES = """
You will receive several numbered documents. Judge each one independently, using the rules above.
Return exactly one verdict per document, with "id" set to the document's number."""


def parse_batch(out: dict, n_docs: int) -> list[Verdict | None]:
    verdicts: list[Verdict | None] = [None] * n_docs
    for row in out.get("verdicts", []) if isinstance(out, dict) else []:
        n = row.pop("id", None)
        if isinstance(n, int) and 1 <= n <= n_docs:
            try:
                verdicts[n - 1] = Verdict.model_validate(row)
            except ValueError:
                log.warning("Bad verdict for document %s: %r", n, row)
    return verdicts


class QuotaExhausted(RuntimeError):
    """Free-tier daily quota used up: stop cleanly, the next run continues."""


class GeminiBackend:
    """Google Gemini free tier through its OpenAI-compatible endpoint (needs GEMINI_API_KEY)."""

    URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

    def __init__(self, system: str, token: str | None = None, session=None, min_interval: float = MIN_INTERVAL,
                 batch_size: int = BATCH):
        self.system = system
        self.batch_size = max(1, batch_size)
        self.token = token or os.environ.get("GEMINI_API_KEY")
        if not self.token:
            raise RuntimeError("GEMINI_API_KEY is not set (repo Settings > Secrets and variables > Actions).")
        self.http = session or requests.Session()
        self.min_interval, self._last = min_interval, 0.0
        self.overload_wait = 15  # seconds, doubled on each retry after a 5xx

    def _post(self, body: dict, headers: dict):
        """POST, re-POSTing on redirects (requests would turn a redirected POST into a GET)."""
        url = self.URL
        for _ in range(3):
            try:
                r = self.http.post(url, json=body, headers=headers, timeout=180, allow_redirects=False)
            except requests.exceptions.RequestException as e:  # timeouts, dropped connections: treat as overload
                log.warning("Gemini request failed: %s", e)
                return _Overloaded()
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = requests.compat.urljoin(url, r.headers["location"])
                continue
            return r
        return r

    def __call__(self, user: str) -> Verdict | None:
        text = self._complete(self.system, user, "verdict", VERDICT_SCHEMA)
        try:
            return Verdict.model_validate_json(text)
        except ValueError:
            log.warning("Unparseable model output: %r", text[:200])
            return None

    def batch(self, users: list[str]) -> list[Verdict | None]:
        """Several documents per request: the free tier caps requests per day, not documents."""
        if len(users) == 1:
            return [self(users[0])]
        prompt = "\n\n".join(f"### Document {n}\n{u}" for n, u in enumerate(users, 1))
        text = self._complete(self.system + BATCH_RULES, prompt, "verdicts", BATCH_SCHEMA)
        try:
            return parse_batch(json.loads(text), len(users))
        except ValueError:
            log.warning("Unparseable batch output: %r", text[:200])
            return [None] * len(users)

    def generate(self, system: str, user: str, model_cls):
        return model_cls.model_validate_json(self._complete(system, user, model_cls.__name__, model_cls.model_json_schema()))

    def _complete(self, system: str, user: str, name: str, schema: dict) -> str:
        body = {
            "model": MODEL,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": name, "strict": True, "schema": schema},
            },
        }
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        for attempt in range(6):
            time.sleep(max(0.0, self.min_interval - (time.monotonic() - self._last)))
            r = self._post(body, headers)
            self._last = time.monotonic()
            if r.status_code in (500, 502, 503, 504) and attempt < 5:
                # "model is currently experiencing high demand": temporary, back off and retry
                log.warning("Gemini HTTP %s, retrying in %ss", r.status_code, self.overload_wait * 2 ** attempt)
                time.sleep(self.overload_wait * 2 ** attempt)
                continue
            if r.status_code != 429:
                break
            wait = int(float(r.headers.get("retry-after", "0") or 0))
            if wait > 120 or attempt >= 3:  # daily quota, not a per-minute burst
                raise QuotaExhausted(f"Gemini free-tier quota reached (retry-after={wait}s)")
            time.sleep(max(wait, 30))
        try:
            payload = r.json()
        except ValueError:
            payload = None
        if r.status_code >= 400 or not isinstance(payload, dict) or "choices" not in payload:
            raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:300]!r}")
        return payload["choices"][0]["message"].get("content") or ""


class _Overloaded:
    """Stands in for a response when the request itself failed, so the 5xx retry path handles it."""

    status_code, headers, text = 503, {}, "request failed (timeout or connection error)"

    def json(self):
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

    def generate(self, system: str, user: str, model_cls):
        resp = self.client.beta.messages.parse(
            model=MODEL, max_tokens=4000, system=system, messages=[{"role": "user", "content": user}],
            output_format=model_cls, output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        return resp.parsed_output


class ClaudeCodeBackend:
    """Claude through the Claude Code CLI in print mode, billed to a Claude Pro/Max subscription
    (CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token` in CI; locally a normal `claude` login also works). The subscription token only works
    through Claude Code, not through the Anthropic API SDK, hence the CLI.

    Classifies several items per call: each CLI run has fixed overhead, and fewer calls use less
    of the plan's usage limits."""

    def __init__(self, system: str, run=None, batch_size: int = BATCH, timeout: int = 600):
        self.system = system + BATCH_RULES
        self.batch_size = max(1, batch_size)
        self.timeout = timeout
        self.run = run or subprocess.run
        if run is None and not shutil.which("claude"):
            raise RuntimeError("Claude Code CLI not found (npm install -g @anthropic-ai/claude-code).")

    def _env(self) -> dict:
        env = dict(os.environ)
        # In print mode an API key outranks the subscription token, so drop it to bill the subscription.
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            env.pop(k, None)
        return env

    def _structured(self, system: str, prompt: str, schema: dict, effort: str = EFFORT) -> dict:
        cmd = ["claude", "-p", "--output-format", "json",
               "--json-schema", json.dumps(schema),
               "--system-prompt", system,
               "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
               "--no-session-persistence", "--max-turns", "5",
               "--model", MODEL, "--effort", effort]
        proc = self.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout, env=self._env())
        try:
            data = json.loads(proc.stdout or "")
        except ValueError:
            raise RuntimeError(f"claude CLI exit {proc.returncode}: {(proc.stderr or proc.stdout or '')[:300]!r}")
        out = data.get("structured_output")
        if data.get("is_error") or not isinstance(out, dict):
            msg = str(data.get("result") or data.get("subtype") or "")[:300]
            if data.get("api_error_status") == 429 or "limit" in msg.lower():
                raise QuotaExhausted(f"Claude subscription usage limit reached: {msg}")
            raise RuntimeError(f"claude CLI returned no structured output: {msg!r}")
        return out

    def generate(self, system: str, user: str, model_cls):
        return model_cls.model_validate(self._structured(system, user, model_cls.model_json_schema(), "medium"))

    def batch(self, users: list[str]) -> list[Verdict | None]:
        prompt = "\n\n".join(f"### Document {n}\n{u}" for n, u in enumerate(users, 1))
        return parse_batch(self._structured(self.system, prompt, BATCH_SCHEMA), len(users))

    def __call__(self, user: str) -> Verdict | None:
        return self.batch([user])[0]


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


BATCH_SCHEMA = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, **VERDICT_SCHEMA["properties"]},
                "required": ["id", *VERDICT_SCHEMA["required"]],
                "additionalProperties": False,
            },
        }
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}

BACKENDS = {"anthropic": AnthropicBackend, "claude-code": ClaudeCodeBackend, "gemini": GeminiBackend}


class Classifier:
    def __init__(self, profile: dict, backend=None):
        system = build_system(profile)
        if backend is None:
            if PROVIDER not in BACKENDS:
                raise RuntimeError(f"Unknown TRIAGE_PROVIDER {PROVIDER!r}; use one of {sorted(BACKENDS)}")
            backend = BACKENDS[PROVIDER](system)
        self.backend = backend
        self.batch_size = getattr(backend, "batch_size", 1)

    @staticmethod
    def _finish(item: Item, v: Verdict | None) -> Verdict | None:
        if v is None:
            log.warning("No verdict for item %s", item.uid)
            return None
        if not v.relevant:
            v.urgency = Urgency.none
        return v

    def classify(self, item: Item, today: date, text: str | None = None) -> Verdict | None:
        return self._finish(item, self.backend(render_item(item, today, text)))

    def classify_many(self, items: list[Item], today: date, texts: dict[str, str] | None = None) -> list[Verdict | None]:
        texts = texts or {}
        users = [render_item(it, today, texts.get(it.uid)) for it in items]
        if hasattr(self.backend, "batch"):
            raw = self.backend.batch(users)
        else:
            raw = [self.backend(u) for u in users]
        return [self._finish(it, v) for it, v in zip(items, raw)]


def generate(system: str, user: str, model_cls):
    """One structured call outside classification (e.g. drafting a client profile), same provider."""
    if PROVIDER not in BACKENDS:
        raise RuntimeError(f"Unknown TRIAGE_PROVIDER {PROVIDER!r}; use one of {sorted(BACKENDS)}")
    return BACKENDS[PROVIDER](system).generate(system, user, model_cls)


def verdict_row(item: Item, v: Verdict, today: date, client: str, with_text: bool = False) -> dict:
    return {
        "uid": item.uid,
        "client": client,
        "with_text": with_text,
        "relevant": v.relevant,
        "urgency": v.urgency.value,
        "reason": v.reason,
        "provider": PROVIDER,
        "model": MODEL,
        "prompt_version": PROMPT_VERSION,
        "classified_on": today.isoformat(),
    }
