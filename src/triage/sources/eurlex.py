"""EUR-Lex preparatory acts via the Publications Office Cellar SPARQL endpoint.

CELEX sector 5 = preparatory documents. We keep COM proposals (PC), COM other
documents/communications (DC) and joint documents (JC) dated within the window.
"""
from __future__ import annotations

import re
from datetime import date

from ..models import Item
from .http import get_json

QUERY = """
PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?celex ?date ?title WHERE {{
  ?work cdm:resource_legal_id_celex ?celex ;
        cdm:work_date_document ?date .
  FILTER(REGEX(STR(?celex), "^5[0-9]{{4}}(PC|DC|JC)"))
  FILTER(?date >= "{since}"^^xsd:date)
  ?expr cdm:expression_belongs_to_work ?work ;
        cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/ENG> ;
        cdm:expression_title ?title .
}}
ORDER BY DESC(?date)
LIMIT 500
"""

DOC_TYPES = {"PC": "Commission proposal (COM)", "DC": "Commission communication/report (COM)", "JC": "Joint document (JOIN)"}


def parse(bindings: list[dict], src: dict) -> list[Item]:
    items: dict[str, Item] = {}
    for b in bindings:
        celex = b["celex"]["value"]
        if celex in items:
            continue
        m = re.match(r"^5\d{4}(PC|DC|JC)", celex)
        items[celex] = Item(
            source_id=src["id"],
            source_name=src["name"],
            tier=src["tier"],
            external_id=celex,
            title=b["title"]["value"].strip(),
            url=f"https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:{celex}",
            published=b["date"]["value"][:10],
            doc_type=DOC_TYPES.get(m.group(1)) if m else None,
        )
    return list(items.values())


def fetch(src: dict, since: date) -> list[Item]:
    data = get_json(
        src["endpoint"],
        params={"query": QUERY.format(since=since.isoformat()), "format": "application/sparql-results+json"},
    )
    return parse(data["results"]["bindings"], src)
