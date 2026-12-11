"""Offline tests: parsers, allowlist, scoring, brief and classifier wiring.
Payloads below are minimal shapes for unit testing, not real EU data."""
from datetime import date
from types import SimpleNamespace

from triage.allowlist import filter_items, host_allowed
from triage.brief import render
import pytest

from triage.classifier import Classifier, GeminiBackend, QuotaExhausted
from triage.evaluate import score
from triage.models import Item, Urgency, Verdict
from triage.sources import ep_procedures, eurlex, have_your_say, rss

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
    # Shape as returned by brpapi/searchInitiatives (checked live, Dec 2026).
    payload = {"initiativeResultDtoPage": {"totalPages": 1, "content": [
        {"id": 20097.0, "shortTitle": "Open consultation", "foreseenActType": "PROP_REG",
         "currentStatuses": [{"frontEndStage": "PLANNING_WORKFLOW", "receivingFeedbackStatus": "OPEN",
                              "feedbackStartDate": "2026/11/01 00:00:00",
                              "feedbackEndDate": "2026/12/20 23:59:59", "isCurrent": True}],
         "topics": [{"code": "DIGIT", "label": "Digital economy and society"}]},
        {"id": 2.0, "shortTitle": "Planned this week", "currentStatuses": [
            {"frontEndStage": "INIT_PLANNED", "receivingFeedbackStatus": "DISABLED",
             "feedbackStartDate": "2026/12/09 10:00:00", "feedbackEndDate": None, "isCurrent": True}]},
        {"id": 3.0, "shortTitle": "Old closed", "currentStatuses": [
            {"receivingFeedbackStatus": "CLOSED", "feedbackStartDate": "2025/01/01 00:00:00"}]},
        {"id": 4.0, "shortTitle": "No status block"},
    ]}}
    items = have_your_say.parse(payload, SRC, SINCE)
    assert [i.title for i in items] == ["Open consultation", "Planned this week"]
    assert items[0].deadline == "2026-12-20" and items[1].deadline is None
    assert items[0].url.endswith("/initiatives/20097_en")  # float id normalised
    assert items[0].doc_type == "Have Your Say – call for evidence (PROP_REG)"
    assert items[0].extra["topics"] == "Digital economy and society"


def test_ep_feed_keeps_signal_types_only():
    feed = {"data": [
        {"identifier": "A-10-2026-0306", "work_type": "def/ep-document-types/REPORT_PLENARY"},
        {"identifier": "A-10-2026-0306-AM-001-001", "work_type": "def/ep-document-types/AMENDMENT_LIST"},
        {"identifier": "E-10-2026-001234", "work_type": "def/ep-document-types/QUESTION_WRITTEN"},
        {"identifier": "A-10-2026-0306", "work_type": "def/ep-document-types/REPORT_PLENARY"},
    ]}
    assert ep_procedures.parse_feed(feed) == [("A-10-2026-0306", "REPORT_PLENARY")]


def test_ep_detail_links_procedure_or_document():
    # Shape as returned by api/v2/documents/{id}?language=en (checked live, Dec 2026).
    def detail(ident, alt):
        return {"id": f"eli/dl/doc/{ident}", "work_type": "def/ep-document-types/REPORT_PLENARY",
                "document_date": "2026-12-08", "title_dcterms": {"en": "REPORT on  something"},
                "is_realized_by": [{"language": "http://publications.europa.eu/resource/authority/language/ENG",
                                    "title": {"en": "REPORT on something"}, "title_alternative": {"en": alt}}]}
    a = ep_procedures.parse_detail(detail("A-10-2026-0321", "REPORT - x - (11309/2026 - 2026/0182R(NLE)) - AFET"), SRC)
    assert a.title == "REPORT on something" and a.published == "2026-12-08"
    assert a.url.endswith("reference=2026/0182R(NLE)") and a.extra["procedure"] == "2026/0182R(NLE)"
    assert a.doc_type == "European Parliament – committee report tabled for plenary"
    b = ep_procedures.parse_detail(detail("ENVI-AG-798526", "PROVISIONAL AGREEMENT - Subject: x"), SRC)
    assert b.url == "https://www.europarl.europa.eu/doceo/document/ENVI-AG-798526_EN.html"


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

    text = ""

    def json(self):
        return self._p


class FakeSession:
    def __init__(self, responses):
        self.responses, self.bodies = list(responses), []

    def post(self, url, json, headers, timeout, allow_redirects=True):
        self.bodies.append(json)
        return self.responses.pop(0)


def test_gemini_backend_parses_json_schema_output():
    content = '{"relevant": true, "urgency": "act_now", "reason": "CRA consultation closes soon."}'
    sess = FakeSession([FakeResp(200, {"choices": [{"message": {"content": content}}]})])
    v = GeminiBackend("sys", token="t", session=sess, min_interval=0)("user text")
    assert v.relevant and v.urgency == Urgency.act_now
    assert sess.bodies[0]["response_format"]["json_schema"]["strict"] is True


def test_gemini_backend_daily_quota_raises():
    sess = FakeSession([FakeResp(429, headers={"retry-after": "40000"})])
    with pytest.raises(QuotaExhausted):
        GeminiBackend("sys", token="t", session=sess, min_interval=0)("x")


def test_pick_provider_prefers_subscription_then_api_then_gemini():
    from triage.classifier import pick_provider
    assert pick_provider({"CLAUDE_CODE_OAUTH_TOKEN": "t", "ANTHROPIC_API_KEY": "k"}) == "claude-code"
    assert pick_provider({"ANTHROPIC_API_KEY": "k"}) == "anthropic"
    assert pick_provider({}) == "gemini"
    assert pick_provider({"TRIAGE_PROVIDER": "gemini", "CLAUDE_CODE_OAUTH_TOKEN": "t"}) == "gemini"


class FakeRun:
    def __init__(self, payload):
        self.payload, self.calls = payload, []

    def __call__(self, cmd, input, env, **kw):
        import json
        self.calls.append((cmd, input, env))
        return SimpleNamespace(returncode=0, stdout=json.dumps(self.payload), stderr="")


def test_claude_code_backend_batches_and_maps_ids(monkeypatch):
    from triage.classifier import ClaudeCodeBackend
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-leak")
    run = FakeRun({"is_error": False, "structured_output": {"verdicts": [
        {"id": 2, "relevant": False, "urgency": "monitor", "reason": "Fisheries."},
        {"id": 1, "relevant": True, "urgency": "act_now", "reason": "CRA reporting."},
        {"id": 9, "relevant": True, "urgency": "monitor", "reason": "Out of range."},
    ]}})
    clf = Classifier({"name": "SecureCo"}, backend=ClaudeCodeBackend("sys", run=run, batch_size=5))
    assert clf.batch_size == 5
    v = clf.classify_many([item(title="CRA"), item(title="Fish", external_id="2")], date(2026, 12, 11))
    assert v[0].urgency == Urgency.act_now and v[1].urgency == Urgency.none
    cmd, prompt, env = run.calls[0]
    assert "--json-schema" in cmd and "### Document 2" in prompt and "Fish" in prompt
    assert "ANTHROPIC_API_KEY" not in env  # subscription is billed, not the API key


def test_claude_code_backend_usage_limit_is_quota():
    from triage.classifier import ClaudeCodeBackend
    run = FakeRun({"is_error": True, "result": "You've hit your usage limit · resets 3pm"})
    with pytest.raises(QuotaExhausted):
        ClaudeCodeBackend("sys", run=run)("x")


def test_label_sample_is_blind_balanced_and_reproducible(tmp_path):
    from triage.labelsheet import read, sample, write
    from triage.models import Item

    items = {}
    for src in ["eurlex_preparatory", "have_your_say", "ep_procedures"]:
        for i in range(40):
            it = Item(src, src, "official", f"{src}{i}", f"{'Cyber' if i % 4 == 0 else 'Fish'} item {i}", "https://x.europa.eu")
            items[it.uid] = it
    a = sample(items, set(items), 30, seed=1)
    assert [x.uid for x in a] == [x.uid for x in sample(items, set(items), 30, seed=1)]
    assert len(a) == 30 and {x.source_id for x in a} == {"eurlex_preparatory", "have_your_say", "ep_procedures"}
    path = tmp_path / "labels.xlsx"
    write(path, a)
    rows = read(path)
    assert len(rows) == 30 and "relevant" not in rows[0] and all(not r["label_relevant"] for r in rows)
