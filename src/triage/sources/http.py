import time

import requests

HEADERS = {"User-Agent": "eu-policy-triage/0.1 (portfolio research project)"}
TIMEOUT = 60
RETRY_STATUS = {429, 502, 503, 504}


def _get(url: str, params: dict | None, headers: dict, tries: int = 5) -> requests.Response:
    """GET with polite backoff on rate limits and transient server errors."""
    for attempt in range(tries):
        r = requests.get(url, params=params, headers=headers, timeout=TIMEOUT)
        if r.status_code not in RETRY_STATUS or attempt == tries - 1:
            r.raise_for_status()
            return r
        wait = r.headers.get("Retry-After")
        time.sleep(min(float(wait), 60) if wait and wait.isdigit() else 2 ** (attempt + 1))
    raise RuntimeError("unreachable")


def get_json(url: str, params: dict | None = None, headers: dict | None = None):
    return _get(url, params, {**HEADERS, **(headers or {})}).json()


def get_text(url: str, params: dict | None = None) -> str:
    return _get(url, params, HEADERS).text
