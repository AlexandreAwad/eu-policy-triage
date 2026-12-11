"""Offline tests: parsers, allowlist, scoring, brief and classifier wiring.
Payloads below are minimal shapes for unit testing, not real EU data."""
from datetime import date
from types import SimpleNamespace

from triage.allowlist import filter_items, host_allowed
from triage.brief import render
import pytest

from triage.classifier import Classifier, GitHubModelsBackend, QuotaExhausted
from triage.evaluate import score
from triage.models import Item, Urgency, Verdict
from triage.sources import eurlex, have_your_say, rss

SRC = {"id": "s", "name": "Test source", "tier": "official"}
SINCE = date(2026, 12, 4)


def item(**kw):
    base = dict(source_id="s", source_name="Test", tier="official", external_id="1", title="T",
                url="https://eur-lex.europa.eu/x")
    return Item(**{**base, **kw})


def test_allowlist():
    assert host_allowed("https://eur-lex.europa.eu/a", ["europa.eu"])
    assert host_allowed("https://europa.eu/a", ["europa.eu"])
    assert not host_allowed("https://europa.eu.evil.com/a", ["europa.eu"])
    assert not host_allowed("http://eur-lex.europa.eu/a", ["europa.eu"])  # https only
    kept, dropped = filter_items([item(), item(url="https://blog.example.com/x")], {"official": ["europa.eu"]})
    assert len(kept) == 1 and dropped == 1


def test_eurlex_parse_dedupes_and_types():
    b = lambda c, t: {"celex": {"value": c}, "date": {"value": "2026-12-08"}, "title": {"value": t}}  # noqa: E731
    items = eurlex.parse([b("52026PC0101", "Proposal A"), b("52026PC0101", "dup"), b("52026DC0007", "Comm B")], SRC)
    assert [i.external_id for i in items] == ["52026PC0101", "52026DC0007"]
    assert items[0].doc_type.startswith("Commission proposal")
    assert items[0].url.endswith("CELEX:52026PC0101")


def test_have_your_say_keeps_open_and_new():
    payload = {"_embedded": {"initiativeResultDtoes": [
        {"id": 1, "shortTitle": "Open consultation", "currentStatuses": [
            {"receivingFeedbackStatus": "OPEN", "feedbackStartDate": "2026/11/01 00:00:00",
             "feedbackEndDate": "2026/12/20 23:59:59", "stage": "PUBLIC_CONSULTATION"}]},
        {"id": 2, "shortTitle": "Old closed", "currentStatuses": [
            {"receivingFeedbackStatus": "CLOSED", "feedbackStartDate": "2025/01/01 00:00:00"}]},
    ]}}
    items = have_your_say.parse(payload, SRC, SINCE)
    assert len(items) == 1
    assert items[0].deadline == "2026-12-20"
    assert "1_en" in items[0].url


def test_rss_parse_filters_old():
    xml = """<rss version="2.0"><channel><title>x</title>
    <item><title>New</title><link>https://www.enisa.europa.eu/n1</link><pubDate>Tue, 08 Dec 2026 10:00:00 GMT</pubDate></item>
    <item><title>Old</title><link>https://www.enisa.europa.eu/n0</link><pubDate>Tue, 01 Dec 2026 10:00:00 GMT</pubDate></item>
    </channel></rss>"""
    assert [i.title for i in rss.parse(xml, SRC, SINCE)] == ["New"]


def test_score():
    labels = {"a": {"label_relevant": "yes", "label_urgency": "act_now"}, "b": {"label_relevant": "no"},
              "c": {"label_relevant": "yes"}}
    verdicts = {"a": {"relevant": True, "urgency": "act_now"}, "b": {"relevant": True, "urgency": "monitor"},
                "c": {"relevant": False, "urgency": "none"}}
    r = score(labels, verdicts)
    assert (r["tp"], r["fp"], r["fn"]) == (1, 1, 1)
    assert r["recall"] == 0.5 and r["precision"] == 0.5 and r["urgency_agreement"] == 1.0
    assert r["false_negatives"] == ["c"]


def test_brief_orders_by_urgency():
    a, b = item(external_id="a", title="Later"), item(external_id="b", title="Urgent", deadline="2026-12-15")
    md = render([(a, {"relevant": True, "urgency": "monitor", "reason": "r1"}),
                 (b, {"relevant": True, "urgency": "act_now", "reason": "r2"})],
                date(2026, 12, 5), date(2026, 12, 11), "SecureCo", {"s": "ok: 2 items"}, 2)
    assert md.index("Urgent") < md.index("Later")
    assert "deadline 2026-12-15" in md and "Source health" in md


class FakeBackend:
    def __init__(self, verdict):
        self.verdict, self.calls = verdict, []

    def __call__(self, user):
        self.calls.append(user)
        return self.verdict


def test_classifier_forces_none_urgency_when_irrelevant():
    fake = FakeBackend(Verdict(relevant=False, urgency=Urgency.monitor, reason="Fisheries."))
    v = Classifier({"name": "SecureCo"}, backend=fake).classify(item(title="Fish quotas"), date(2026, 12, 11))
    assert v.urgency == Urgency.none
    assert "Fish quotas" in fake.calls[0]


def test_classifier_no_verdict_returns_none():
    assert Classifier({"name": "X"}, backend=FakeBackend(None)).classify(item(), date(2026, 12, 11)) is None


class FakeResp:
    def __init__(self, status, payload=None, headers=None):
        self.status_code, self._p, self.headers = status, payload, headers or {}

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, responses):
        self.responses, self.bodies = list(responses), []

    def post(self, url, json, headers, timeout):
        self.bodies.append(json)
        return self.responses.pop(0)


def test_github_models_backend_parses_json_schema_output():
    content = '{"relevant": true, "urgency": "act_now", "reason": "CRA consultation closes soon."}'
    sess = FakeSession([FakeResp(200, {"choices": [{"message": {"content": content}}]})])
    v = GitHubModelsBackend("sys", token="t", session=sess)("user text")
    assert v.relevant and v.urgency == Urgency.act_now
    assert sess.bodies[0]["response_format"]["json_schema"]["strict"] is True


def test_github_models_backend_daily_quota_raises():
    sess = FakeSession([FakeResp(429, headers={"retry-after": "40000"})])
    with pytest.raises(QuotaExhausted):
        GitHubModelsBackend("sys", token="t", session=sess)("x")
