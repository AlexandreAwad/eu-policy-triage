from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from enum import Enum

from pydantic import BaseModel, Field


@dataclass
class Item:
    """One policy document or procedural update, normalised across sources."""

    source_id: str
    source_name: str
    tier: str  # "official" | "secondary"
    external_id: str
    title: str
    url: str
    published: str | None = None  # ISO date
    doc_type: str | None = None
    summary: str | None = None
    deadline: str | None = None  # ISO date, e.g. consultation close
    extra: dict = field(default_factory=dict)

    @property
    def uid(self) -> str:
        raw = f"{self.source_id}:{self.external_id}"
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["uid"] = self.uid
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Item":
        d = {k: v for k, v in d.items() if k != "uid"}
        return cls(**d)


class Urgency(str, Enum):
    act_now = "act_now"
    this_month = "this_month"
    monitor = "monitor"
    none = "none"


class Verdict(BaseModel):
    """Structured output the LLM must return for each item."""

    relevant: bool = Field(description="True if this item plausibly affects the client's policy interests.")
    urgency: Urgency = Field(description="act_now, this_month or monitor if relevant; none if not relevant.")
    reason: str = Field(description="One sentence explaining the verdict, grounded only in the item text.")
