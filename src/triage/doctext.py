"""Fetch the opening text of each document, so the classifier reads content, not only titles.

Whole documents can run to 100+ pages, and every character sent to the model uses
the Claude plan's usage limits. So we keep a bounded excerpt (TRIAGE_TEXT_CHARS,
default 4000 characters, roughly 1,000 tokens) taken from the most informative part:

- EUR-Lex (COM proposals, communications): the start of the Explanatory Memorandum
  ("Context of the proposal: reasons and objectives"), which is the Commission's own
  plain-language summary of what the act does. Downloaded from the Publications
  Office Cellar, which serves the same document as EUR-Lex.
- Have Your Say: the initiative's official summary (dossierSummary).
- European Parliament: the opening of the document itself (recitals and first
  paragraphs of a resolution or report), from the Open Data API's DOCX file.

Excerpts are cached in data/texts.jsonl, so each document is downloaded once.
"""
from __future__ import annotations

import html
import io
import logging
import os
import re
import zipfile

import requests

from .models import Item
from .sources.http import HEADERS, TIMEOUT, get_json

log = logging.getLogger(__name__)

MAX_CHARS = int(os.environ.get("TRIAGE_TEXT_CHARS", "4000"))
MAX_DOWNLOAD = 3_000_000  # bytes; the memorandum is at the start, so stop early on huge acts
CELLAR = "https://publications.europa.eu/resource/celex/{celex}"
HYS_DETAIL = "https://ec.europa.eu/info/law/better-regulation/brpapi/groupInitiatives/{id}"
EP_API = "https://data.europarl.europa.eu/api/v2"
EP_FILES = "https://data.europarl.europa.eu/"


def clean(text: str) -> str:
    return " ".join(text.replace("\ufeff", " ").split())


def html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", markup)
    return html.unescape(re.sub(r"<[^>]+>", " ", markup))


def docx_to_text(data: bytes) -> str:
    xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    text = html.unescape(re.sub(r"<[^>]+>", "", xml))
    # EP templates leave their own markup in the text, e.g. <TitreType>MOTION FOR A RESOLUTION</TitreType>
    return re.sub(r"</?[A-Za-z][\w-]*>|\{[^}]{1,40}\}", " ", text)


def excerpt(text: str, start_markers: tuple[str, ...] = (), limit: int | None = None) -> str:
    """Whitespace-normalised text from the first marker found (or the start), cut at a word boundary."""
    limit = limit or MAX_CHARS
    text = clean(text)
    for marker in start_markers:
        i = text.find(marker)
        if i >= 0:
            text = text[i:]
            break
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + " […]"


def _download(url: str, accept: str | None = None) -> tuple[bytes, str]:
    headers = {**HEADERS, **({"Accept": accept, "Accept-Language": "eng"} if accept else {})}
    with requests.get(url, headers=headers, timeout=TIMEOUT, stream=True) as r:
        if r.status_code != 300:
            r.raise_for_status()
        chunks, size = [], 0
        for chunk in r.iter_content(65536):
            chunks.append(chunk)
            size += len(chunk)
            if size >= MAX_DOWNLOAD:
                break
        return b"".join(chunks), r.headers.get("content-type", "")


# ---- EUR-Lex ------------------------------------------------------------------------------

MEMO_MARKERS = ("EXPLANATORY MEMORANDUM", "1. CONTEXT OF THE PROPOSAL", "1. INTRODUCTION", "INTRODUCTION")


def eurlex_text(item: Item) -> str | None:
    """Cellar answers a CELEX URI with a '300 Multiple Choices' list of files (DOC_1 = main
    document, DOC_2.. = annexes) or, for single-file acts, the document itself."""
    body, ctype = _download(CELLAR.format(celex=item.external_id), accept="text/html, application/xhtml+xml")
    page = body.decode("utf-8", "ignore")
    links = re.findall(r'href="([^"]+/DOC_\d+)"', page)
    if links:
        body, ctype = _download(sorted(links, key=lambda u: int(u.rsplit("_", 1)[1]))[0])
        page = body.decode("utf-8", "ignore")
    if "html" not in ctype and "<html" not in page[:2000].lower():
        return None
    text = html_to_text(page)
    return excerpt(text, MEMO_MARKERS) or None


# ---- Have Your Say ------------------------------------------------------------------------

def hys_text(item: Item) -> str | None:
    rid = item.external_id.split(":", 1)[0]
    d = get_json(HYS_DETAIL.format(id=rid), params={"language": "EN"})
    parts = [d.get("dossierSummary") or ""]
    for pub in d.get("publications") or []:
        if pub.get("consultationObjective"):
            parts.append(f"Consultation objective: {pub['consultationObjective']}")
            break
    text = html_to_text("\n".join(p for p in parts if p))
    return excerpt(text) or None


# ---- European Parliament ------------------------------------------------------------------

def ep_docx_url(detail: dict) -> str | None:
    """English DOCX manifestation from an /documents/{id} detail record."""
    for e in detail.get("is_realized_by") or []:
        if not str(e.get("language", "")).endswith("ENG"):
            continue
        for m in e.get("is_embodied_by") or []:
            path = m.get("is_exemplified_by") or ""
            if path.lower().endswith(".docx"):
                return path if path.startswith("http") else EP_FILES + path.lstrip("/")
    return None


EP_MARKERS = ("The European Parliament,", "MOTION FOR A EUROPEAN PARLIAMENT RESOLUTION", "SUGGESTIONS", "AMENDMENTS")


def ep_text(item: Item) -> str | None:
    url = item.extra.get("docx")
    if not url:
        d = get_json(f"{EP_API}/documents/{item.extra.get('document') or item.external_id}", params={"format": "application/ld+json", "language": "en"})
        data = d.get("data") or []
        url = ep_docx_url(data[0]) if data else None
    if not url:
        return None
    body, _ = _download(url)
    # Keep the cover lines (type, title, procedure, rapporteur) and then the body.
    text = clean(docx_to_text(body))
    head = text[:400]
    for marker in EP_MARKERS:
        i = text.find(marker, 200)
        if i > 0:
            return excerpt(head + " […] " + text[i:])
    return excerpt(text)


FETCHERS = {"eurlex_preparatory": eurlex_text, "have_your_say": hys_text, "ep_procedures": ep_text,
            "ep_committees": ep_text}


def fetch_text(item: Item) -> str | None:
    fn = FETCHERS.get(item.source_id)
    if fn is None:
        return item.summary
    return fn(item)
