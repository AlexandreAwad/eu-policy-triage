import time

import requests

HEADERS = {"User-Agent": "eu-policy-triage/0.1 (portfolio research project)"}
TIMEOUT = 60
RETRY_STATUS = {429, 502, 503, 504}


def get(url: str, params: dict | None, headers: dict, tries: int = 5, stream: bool = False) -> requests.Response:
    """GET with polite backoff on rate limits, transient server errors and dropped connections.
    Slow reads (ReadTimeout) are not retried: five more 60 s waits would eat the job's time limit."""
    for attempt in range(tries):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=TIMEOUT, stream=stream)
        except requests.ConnectionError:  # connection refused or reset, DNS hiccup, connect timeout
            if attempt == tries - 1:
                raise
            time.sleep(2 ** (attempt + 1))
            continue
        if r.status_code not in RETRY_STATUS or attempt == tries - 1:
            r.raise_for_status()
            return r
        r.close()
        wait = r.headers.get("Retry-After")
        time.sleep(min(float(wait), 60) if wait and wait.isdigit() else 2 ** (attempt + 1))
    raise RuntimeError("unreachable")


def get_json(url: str, params: dict | None = None, headers: dict | None = None):
    return get(url, params, {**HEADERS, **(headers or {})}).json()


def get_text(url: str, params: dict | None = None) -> str:
    return get(url, params, HEADERS).text
