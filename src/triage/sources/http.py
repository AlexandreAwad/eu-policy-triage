import requests

HEADERS = {"User-Agent": "eu-policy-triage/0.1 (portfolio research project)"}
TIMEOUT = 60


def get_json(url: str, params: dict | None = None, headers: dict | None = None):
    r = requests.get(url, params=params, headers={**HEADERS, **(headers or {})}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def get_text(url: str, params: dict | None = None) -> str:
    r = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.text
