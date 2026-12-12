"""Group near-identical documents so each is classified and shown once.

The European Parliament publishes one motion for a resolution per political group
on the same topic (B10-0553, B10-0554, ... 'on the ICJ judgment on Myanmar'), plus
a joint motion that replaces them. They differ in wording, not in subject, so the
client needs one line in the brief, not five.
"""
from __future__ import annotations

import re
import unicodedata

from .models import Item

MOTION_TYPES = ("motion for a resolution", "joint motion for a resolution")
PREFIX = re.compile(r"^(joint )?motion for a resolution\s*(on|-)?\s*", re.I)


def _norm(title: str) -> str:
    t = unicodedata.normalize("NFKC", title).lower()
    t = re.sub(r"[‐‑‒–—―]", "-", t).replace("’", "'").replace("‘", "'")
    t = PREFIX.sub("", t)
    t = re.sub(r"\b(the|a|an)\b", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())


def key(item: Item) -> str | None:
    if item.source_id != "ep_procedures" or not (item.doc_type or "").lower().endswith(MOTION_TYPES):
        return None
    return "ep-motion:" + _norm(item.title)


def canonical_map(items: list[Item]) -> dict[str, str]:
    """uid -> uid of the item that represents its group (itself if unique).
    Prefers the joint motion, then the lowest document number."""
    groups: dict[str, list[Item]] = {}
    out = {}
    for it in items:
        k = key(it)
        if k is None:
            out[it.uid] = it.uid
        else:
            groups.setdefault(k, []).append(it)
    for members in groups.values():
        best = min(members, key=lambda i: (not i.doc_type.lower().endswith("joint motion for a resolution"),
                                           i.external_id))
        for m in members:
            out[m.uid] = best.uid
    return out
