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
from triage.sources import enisa, ep_committees, ep_procedures, eurlex, have_your_say, rss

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
    assert "**deadline Tue 15 Dec (4 days left)**" in md and "Source health" in md
    assert "Closing soon:** [Urgent]" in md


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


# ---- document text, dedupe, clients -------------------------------------------------------

def test_excerpt_starts_at_memorandum_and_is_bounded():
    from triage.doctext import excerpt, html_to_text
    page = "<html><head><title>x</title></head><body><p>COM(2026) 1 final</p><p>EXPLANATORY MEMORANDUM</p>" \
           "<p>1. CONTEXT OF THE PROPOSAL</p><p>" + "word " * 2000 + "</p></body></html>"
    t = excerpt(html_to_text(page), ("EXPLANATORY MEMORANDUM",), limit=300)
    assert t.startswith("EXPLANATORY MEMORANDUM 1. CONTEXT") and len(t) <= 310 and t.endswith("[…]")


def test_docx_text_strips_ep_template_tags():
    import io
    import zipfile
    from triage.doctext import clean, docx_to_text
    xml = ('<w:document><w:body><w:p><w:r><w:t>&lt;TitreType&gt;MOTION FOR A RESOLUTION&lt;/TitreType&gt;</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>on robotics</w:t></w:r></w:p></w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    assert clean(docx_to_text(buf.getvalue())) == "MOTION FOR A RESOLUTION on robotics"


def test_ep_docx_url_from_detail():
    from triage.doctext import ep_docx_url
    d = {"is_realized_by": [{"language": "http://publications.europa.eu/resource/authority/language/ENG",
                             "is_embodied_by": [{"is_exemplified_by": "distribution/x/B-10-2026-0548_en.pdf"},
                                                {"is_exemplified_by": "distribution/x/B-10-2026-0548_en.docx"}]}]}
    assert ep_docx_url(d) == "https://data.europarl.europa.eu/distribution/x/B-10-2026-0548_en.docx"


def test_render_item_includes_excerpt():
    from triage.classifier import render_item
    u = render_item(item(title="Type-approval"), date(2026, 12, 11), "vehicles cannot be controlled from outside the Union")
    assert "Document excerpt" in u and "controlled from outside" in u


def test_dedupe_groups_group_motions_and_prefers_joint():
    from triage.dedupe import canonical_map
    m = lambda i, t, joint=False: item(source_id="ep_procedures", external_id=i, title=t,  # noqa: E731
                                       doc_type="European Parliament – " + ("joint " if joint else "") + "motion for a resolution")
    a = m("B-10-2026-0554", "MOTION FOR A RESOLUTION on the International Court of Justice’s judgment on Myanmar")
    b = m("B-10-2026-0557", "MOTION FOR A RESOLUTION on the International Court of Justice's judgment on Myanmar")
    j = m("RC-B10-2026-0553", "JOINT MOTION FOR A RESOLUTION on the International Court of Justice’s judgment on Myanmar", True)
    other = m("B-10-2026-0548", "MOTION FOR A RESOLUTION on robotics in Europe")
    report = item(source_id="ep_procedures", external_id="A-10-1", title="REPORT on Myanmar", doc_type="European Parliament – report")
    c = canonical_map([a, b, j, other, report])
    assert c[a.uid] == c[b.uid] == c[j.uid] == j.uid
    assert c[other.uid] == other.uid and c[report.uid] == report.uid


def test_brief_shows_variant_count():
    a = item(external_id="a", title="Resolution X")
    md = render([(a, {"relevant": True, "urgency": "monitor", "reason": "r"})], date(2026, 12, 5),
                date(2026, 12, 11), "SecureCo", {}, 1, {a.uid: 4})
    assert "4 versions tabled" in md


def test_gemini_backend_batches():
    content = '{"verdicts": [{"id": 2, "relevant": false, "urgency": "none", "reason": "Fish."},' \
              ' {"id": 1, "relevant": true, "urgency": "monitor", "reason": "CRA."}]}'
    sess = FakeSession([FakeResp(200, {"choices": [{"message": {"content": content}}]})])
    clf = Classifier({"name": "SecureCo"}, backend=GeminiBackend("sys", token="t", session=sess, min_interval=0, batch_size=10))
    v = clf.classify_many([item(title="CRA"), item(title="Fish", external_id="2")], date(2026, 12, 11))
    assert v[0].relevant and not v[1].relevant
    assert len(sess.bodies) == 1 and "### Document 2" in sess.bodies[0]["messages"][1]["content"]


def test_client_profile_draft_is_disabled_until_reviewed(tmp_path, monkeypatch):
    from triage import clients
    monkeypatch.setattr(clients, "CLIENTS", tmp_path)
    src = tmp_path / "brief.txt"
    src.write_text("Halden Health builds hospital scheduling software and stores patient data in the cloud.")
    seen = {}

    def fake_generate(system, user, model_cls):
        seen["user"] = user
        return model_cls(name="Halden Health", description="Digital health SaaS.",
                         policy_interests=["European Health Data Space: secondary use obligations"],
                         not_interested_in="Agriculture.", evidence=["stores patient data in the cloud"])

    path = clients.write_profile(clients.draft_profile(src, fake_generate))
    assert path.name == "halden-health.yaml" and "patient data" in seen["user"]
    assert clients.load_clients() == {}  # drafts are disabled
    prof = clients.load_clients(include_disabled=True)["halden-health"]
    assert prof["enabled"] is False and prof["urgency_guide"]["act_now"]
    assert "evidence" not in clients.for_prompt(prof) and "enabled" not in clients.for_prompt(prof)
    with pytest.raises(SystemExit):
        clients.write_profile(prof)  # never overwrite a reviewed profile


def test_client_verdicts_default_to_secureco(tmp_path, monkeypatch):
    from triage import store
    monkeypatch.setattr(store, "DATA", tmp_path)
    store.save_verdicts([{"uid": "a", "relevant": True, "prompt_version": "v1"},
                         {"uid": "a", "relevant": False, "prompt_version": "v2", "client": "secureco"},
                         {"uid": "a", "relevant": True, "prompt_version": "v2", "client": "other"}])
    assert store.load_client_verdicts("secureco")["a"]["relevant"] is False
    assert store.load_client_verdicts("secureco", "v1")["a"]["relevant"] is True
    assert store.load_client_verdicts("other")["a"]["relevant"] is True


def test_gemini_backend_retries_when_overloaded():
    ok = '{"relevant": true, "urgency": "monitor", "reason": "CRA."}'
    sess = FakeSession([FakeResp(503), FakeResp(200, {"choices": [{"message": {"content": ok}}]})])
    b = GeminiBackend("sys", token="t", session=sess, min_interval=0)
    b.overload_wait = 0
    assert b("x").relevant and len(sess.bodies) == 2


def test_gemini_backend_retries_after_timeout():
    import requests
    ok = '{"relevant": false, "urgency": "none", "reason": "Fish."}'

    class Flaky(FakeSession):
        def post(self, url, json, headers, timeout, allow_redirects=True):
            if not self.bodies:
                self.bodies.append(json)
                raise requests.exceptions.ReadTimeout("read timed out")
            return super().post(url, json, headers, timeout, allow_redirects)

    sess = Flaky([FakeResp(200, {"choices": [{"message": {"content": ok}}]})])
    b = GeminiBackend("sys", token="t", session=sess, min_interval=0)
    b.overload_wait = 0
    assert b("x").relevant is False


def _answers(**kw):
    base = dict(user_type="business", name="Nordwind Energy", org_type="Company", country="Denmark",
                about="Builds offshore wind farms.", sectors=["Energy and climate"],
                interests=["Renewable Energy Directive: permitting", " ", "Renewable Energy Directive: permitting"],
                not_interested_in="Fisheries.", alert_days=["thu", "mon"])
    return {**base, **kw}


def test_onboarding_builds_a_profile_the_classifier_can_use():
    from triage import onboarding as ob
    from triage.clients import for_prompt

    p = ob.build_profile(_answers())
    assert p["enabled"] is True and p["user_type"] == "business"
    assert p["alert_days"] == ["mon", "thu"]  # week order
    assert p["policy_interests"] == ["Renewable Energy Directive: permitting"]  # blanks and dupes dropped
    assert p["description"].startswith("Company, based in Denmark.")
    seen = for_prompt(p)
    assert set(seen) == {"name", "description", "policy_interests", "not_interested_in", "urgency_guide"}


def test_onboarding_individual_gets_consultation_urgency():
    from triage import onboarding as ob

    p = ob.build_profile(_answers(user_type="individual", name="Ana", role="Student or researcher",
                                  sectors=["Privacy and online rights", "Energy and climate"]))
    assert "Have Your Say" in p["urgency_guide"]["act_now"]
    assert "Not a company" in p["description"]
    assert "Privacy and online rights" in p["onboarded"] and "Energy and climate" not in p["onboarded"]


@pytest.mark.parametrize("bad", [dict(alert_days=[]), dict(alert_days=["mon", "tue", "wed", "thu"]),
                                 dict(alert_days=["sun"]), dict(interests=[""]), dict(name=" "),
                                 dict(user_type="robot")])
def test_onboarding_rejects_bad_answers(bad):
    from triage import onboarding as ob

    with pytest.raises(ob.OnboardingError):
        ob.build_profile(_answers(**bad))


def test_alert_schedule_and_brief_window():
    from triage import onboarding as ob

    mon, thu, fri, sat = date(2026, 12, 14), date(2026, 12, 17), date(2026, 12, 18), date(2026, 12, 19)
    legacy = {"name": "SecureCo"}  # no alert_days: Friday, 7-day window as before
    assert ob.is_due(legacy, fri) and not ob.is_due(legacy, thu) and ob.window_days(legacy, fri) == 7
    two = {"alert_days": ["mon", "thu"]}
    assert ob.is_due(two, mon) and ob.is_due(two, thu) and not ob.is_due(two, fri) and not ob.is_due(two, sat)
    assert ob.window_days(two, thu) == 3 and ob.window_days(two, mon) == 4  # Fri-Mon, Tue-Thu
    assert ob.window_days({"alert_days": ["mon", "wed", "fri"]}, fri) == 2


def test_save_profile_never_overwrites_silently(tmp_path, monkeypatch):
    from triage import clients
    from triage import onboarding as ob

    monkeypatch.setattr(clients, "CLIENTS", tmp_path)
    p = ob.build_profile(_answers())
    path = ob.save_profile(p)
    assert path.name == "nordwind-energy.yaml"
    assert clients.load_clients()["nordwind-energy"]["alert_days"] == ["mon", "thu"]
    with pytest.raises(ob.OnboardingError):
        ob.save_profile(p)
    ob.save_profile(p, overwrite=True)


def test_brief_due_only_writes_one_file_per_alert_day(tmp_path, monkeypatch):
    from triage import cli, clients, store
    from triage import onboarding as ob

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(clients, "CLIENTS", tmp_path / "clients")
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    ob.save_profile(ob.build_profile(_answers()))  # Mon + Thu
    ob.save_profile(ob.build_profile(_answers(name="Weekly Co", alert_days=["fri"])))
    thu = date(2026, 12, 17)
    old = item(external_id="old", title="Fetched Monday")
    old.extra["fetched_on"] = "2026-12-14"
    new = item(external_id="new", title="Fetched Wednesday")
    new.extra["fetched_on"] = "2026-12-16"
    store.save_items([old, new])
    store.save_verdicts([{"uid": i.uid, "client": "nordwind-energy", "relevant": True, "urgency": "monitor",
                          "reason": "r", "prompt_version": "v2"} for i in (old, new)])
    assert cli.cmd_due(thu) == ["nordwind-energy"]
    paths = cli.cmd_brief(thu, due_only=True)
    assert [p.as_posix() for p in paths] == ["briefs/nordwind-energy/2026-W51-thu.md"]
    text = paths[0].read_text()
    assert "Fetched Wednesday" in text and "Fetched Monday" not in text  # Monday's brief already had it


def test_onboarding_tick_boxes_replace_typing():
    from triage import onboarding as ob

    p = ob.build_profile(_answers(about="", size="Medium (50-249)", facts=["Builds or uses AI systems", "bogus"],
                                  exclusions=["Food and agriculture", "Energy and climate"], not_interested_in=""))
    assert p["description"] == "Company (medium size), based in Denmark. It builds or uses AI systems."
    assert p["not_interested_in"] == "Food and agriculture."  # a picked sector can't also be excluded


def test_ep_committees_feed_keeps_watched_committees_and_types():
    am = "def/ep-document-types/AMENDMENT_LIST"
    feed = {"data": [
        {"identifier": "ITRE-AM-798562", "work_type": am},
        {"identifier": "AFET-AM-798552", "work_type": am},                       # committee not watched
        {"identifier": "LIBE-PR-799000", "work_type": "def/ep-document-types/REPORT_PARLIAMENTARY_COMMITTEE_DRAFT"},
        {"identifier": "A-10-2026-0306-AM-001-001", "work_type": am},            # plenary amendment
        {"identifier": "ITRE-AM-798562", "work_type": am},
    ]}
    assert ep_committees.parse_feed(feed) == [("ITRE-AM-798562", "AMENDMENT_LIST")]
    assert ep_committees.parse_feed(feed, ["libe"], ["REPORT_PARLIAMENTARY_COMMITTEE_DRAFT"]) == [
        ("LIBE-PR-799000", "REPORT_PARLIAMENTARY_COMMITTEE_DRAFT")]


def _am(ident, first, last, issued, target="ITRE-PR-791994"):
    # Shape as returned by api/v2/documents/{id}?language=en for an amendment list (checked live, Dec 2026).
    title = f"AMENDMENTS {first} - {last} - Draft report Digital networks (Digital Networks Act)"
    en = {"language": "http://publications.europa.eu/resource/authority/language/ENG", "title": {"en": title},
          "title_alternative": {"en": f"AMENDMENTS -  {first} - {last} - Draft report - X - (PE791.994v01-00) - "
                                      "Digital networks - (COM(2026)0016 \u2013 2026/0013(COD)) - "},
          "is_embodied_by": [{"is_exemplified_by": f"distribution/reds_iCmDoc_Amd/{ident}/{ident}_en.docx",
                              "issued": f"{issued}T11:04:24+01:00"}]}
    return {"id": f"eli/dl/doc/{ident}", "work_type": "def/ep-document-types/AMENDMENT_LIST",
            "foresees_change_of": f"eli/dl/doc/{target}", "title_dcterms": {"en": title},
            "is_realized_by": [en] if issued else []}


def test_ep_committees_groups_amendments_per_draft():
    ms = [ep_committees.parse_amendment(d) for d in (
        _am("ITRE-AM-798563", 731, 900, "2026-12-08"),
        _am("ITRE-AM-798562", 566, 730, "2026-12-01"),                           # older batch, same draft
        _am("ITRE-AM-798570", 1, 20, None),                                      # no English version yet
        _am("LIBE-AM-799712", 1, 50, "2026-11-20", target="LIBE-PA-796307"),     # whole draft out of window
    )]
    assert ms[0]["subject"] == "Digital networks (Digital Networks Act)" and ms[0]["procedure"] == "2026/0013(COD)"
    items = ep_committees.group_amendments(ms, SRC, SINCE)
    assert len(items) == 1
    it = items[0]
    assert it.title == "ITRE amendments 1-900 to the draft report: Digital networks (Digital Networks Act)"
    assert it.published == "2026-12-08" and it.doc_type == "European Parliament – ITRE amendments to draft report"
    assert it.url.endswith("reference=2026/0013(COD)")
    assert it.extra["amendment_documents"] == ["ITRE-AM-798562", "ITRE-AM-798563", "ITRE-AM-798570"]
    assert it.extra["document"] == "ITRE-PR-791994" and it.extra["docx"].endswith("ITRE-AM-798563_en.docx")
    assert it.external_id == "ITRE-PR-791994:ITRE-AM-798570"   # new batches next week give a new item


ENISA_PAGE = """<html><body>
<div class=" item-card enisa-card"><h3><a href="/publications/featured-only ">Featured card, ignored</a></h3>
<p class="metadata"><span class="date"><time datetime="2026-12-11T10:00:00+02:00">11 Dec 2026</time></span></p></div>
<div class="publications-list view">
<div class="view-content">
<div class="publications-item"><div class="publication-image"><a href="/publications/firewall-market "><img src="x.png"/></a></div>
<div class="publication-content">
  <h3><a href="/publications/firewall-market " aria-label=" Firewall ">Firewall - Cybersecurity Market Analysis </a></h3>
  <p class="metadata"><span class="date"><time datetime="2026-12-10T16:17:02+02:00" class="datetime">10 Dec 2026</time></span></p>
  <div class="content"><p>The focus of this report is firewalls.<br>It supports the CRA&nbsp;work.</p></div>
  <div class="related-topics"><div class="item-list"><ul>
    <li><a href="/topics/product-security" hreflang="en">Product Security</a></li><li><a href="/topics/market">Market</a></li>
  </ul></div><a href="/audience/private-sector">Private Sector</a></div>
</div></div>
<div class="publications-item"><div class="publication-content">
  <h3><a href="/publications/spd-2027-2029">ENISA Single Programming Document 2027-2029</a></h3>
  <p class="metadata"><span class="date"><time datetime="2026-12-09T09:00:00+02:00">9 Dec 2026</time></span></p>
  <div class="content"><p>Work programme.</p></div>
</div></div>
<div class="publications-item"><div class="publication-content">
  <h3><a href="/publications/old-report">Old report</a></h3>
  <p class="metadata"><span class="date"><time datetime="2026-11-16T11:00:00+02:00">16 Nov 2026</time></span></p>
</div></div>
</div></div></body></html>"""


def test_enisa_listing_parses_filters_corporate_and_old():
    items, done = enisa.parse(ENISA_PAGE, SRC, SINCE)
    assert done  # reached items older than the window: stop paging
    assert [i.title for i in items] == ["Firewall - Cybersecurity Market Analysis"]
    it = items[0]
    assert it.url == "https://www.enisa.europa.eu/publications/firewall-market"
    assert it.external_id == "firewall-market" and it.published == "2026-12-10"
    assert it.summary == "The focus of this report is firewalls. It supports the CRA work."
    assert it.extra["topics"] == "Product Security, Market"
    assert enisa.is_corporate("Consolidated Annual Activity Report 2025")
    assert not enisa.is_corporate("ENISA Threat Landscape 2026")


def test_enisa_fetch_pages_until_window_passed(monkeypatch):
    calls = []
    newer = ENISA_PAGE.replace("2026-11-16", "2026-12-05")  # whole first page inside the window

    def fake_get_text(url, params=None):
        calls.append(params)
        return newer if not params else ENISA_PAGE

    monkeypatch.setattr(enisa, "get_text", fake_get_text)
    items = enisa.fetch({**SRC, "max_pages": 5}, SINCE)
    assert calls == [None, {"page": 1}]
    assert [i.external_id for i in items] == ["firewall-market", "old-report"]


def test_document_download_backs_off_on_rate_limit(monkeypatch):
    """The EP file server answered 429 to 31 docx downloads in the 18 Dec run; they must be retried."""
    from triage import doctext
    from triage.sources import http

    class Resp:
        def __init__(self, status, body=b""):
            self.status_code, self.headers, self.body = status, {"Retry-After": "0", "content-type": "x"}, body

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.status_code)

        def iter_content(self, _size):
            yield self.body

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

    replies = [Resp(429), Resp(429), Resp(200, b"docx bytes")]
    monkeypatch.setattr(http.requests, "get", lambda *a, **kw: replies.pop(0))
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    assert doctext._download("https://data.europarl.europa.eu/x.docx") == (b"docx bytes", "x")
    assert replies == []


def test_classifier_keeps_default_backend_batch_size(monkeypatch):
    from triage import classifier

    class Fake:
        batch_size = 7

        def __init__(self, system):
            pass

    monkeypatch.setitem(classifier.BACKENDS, classifier.PROVIDER, Fake)
    assert Classifier({"name": "X"}).batch_size == 7


def test_http_get_retries_dropped_connection(monkeypatch):
    import requests as rq
    from triage.sources import http

    ok = SimpleNamespace(status_code=200, headers={}, raise_for_status=lambda: None)
    replies = [rq.ConnectionError("reset"), ok]

    def fake_get(*a, **kw):
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(http.requests, "get", fake_get)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    assert http.get("https://eur-lex.europa.eu/x", None, {}) is ok


# ---- brief layout -------------------------------------------------------------------------------

def test_short_title_drops_legal_boilerplate_and_keeps_the_subject():
    from triage.brief import short_title

    assert short_title("Proposal for a REGULATION OF THE EUROPEAN PARLIAMENT AND OF THE COUNCIL establishing rules for "
                       "product compliance, accreditation, and market surveillance, amending Regulations (EU) No "
                       "305/2011, (EU) 2016/425 and repealing Decision No 768/2008/EC") == \
        "Proposal for a regulation establishing rules for product compliance, accreditation, and market surveillance"
    assert short_title("REPORT FROM THE COMMISSION TO THE EUROPEAN PARLIAMENT AND THE COUNCIL on the implementation "
                       "of the NIS2 Directive") == "Report on the implementation of the NIS2 Directive"
    assert short_title("DRAFT OPINION on the proposal for a regulation of the European Parliament and of the Council "
                       "establishing a framework of measures for strengthening Europe's cloud and AI ecosystem, and "
                       "laying down further rules on many things that make this title very long indeed "
                       "(Cloud and AI Development Act)") == \
        "Draft opinion: Cloud and AI Development Act"
    # Amending is the whole subject here, so the tail is kept and the title is cut at a word instead.
    t = short_title("Proposal for a DIRECTIVE OF THE EUROPEAN PARLIAMENT AND OF THE COUNCIL amending Directive (EU) "
                    "2016/943 on the protection of undisclosed know-how and business information (trade secrets) "
                    "against their unlawful acquisition, use and disclosure")
    assert t.startswith("Proposal for a directive amending Directive (EU) 2016/943 on the protection") and len(t) <= 142
    assert short_title("Common incident reporting templates under the NIS2 Directive") == \
        "Common incident reporting templates under the NIS2 Directive"


def test_doc_type_label_spells_out_have_your_say_codes():
    from triage.brief import doc_type_label

    assert doc_type_label("Have Your Say – draft act (REG_IMPL)") == "Have Your Say – draft act (implementing regulation)"
    assert doc_type_label("Have Your Say – opc launched (PROP_REG)") == \
        "Have Your Say – public consultation launched (proposed regulation)"


def _v(urgency="monitor", relevant=True, reason="r", on="2026-12-11"):
    return {"relevant": relevant, "urgency": urgency, "reason": reason, "classified_on": on}


def test_brief_at_a_glance_flags_deadlines_gaps_and_partial_runs():
    today = date(2026, 12, 18)
    new = item(external_id="new", title="New thing")
    old = item(external_id="old", title="NIS2 templates", deadline="2026-12-22")
    gone = item(external_id="gone", title="Closed already", deadline="2026-12-17")
    md = render([(new, _v())], date(2026, 12, 12), today, "SecureCo",
                {"ep_procedures": "error: HTTPError 429", "eurlex": "ok: 3 items"}, 5,
                open_deadlines=[(old, _v("act_now")), (gone, _v("act_now"))], unclassified=3)
    glance = md.split("## At a glance")[1].split("\n## ")[0]
    assert "Closing soon:** [NIS2 templates]" in glance and "4 days left" in glance
    assert "**Incomplete:** 3 of 4 documents" in glance
    assert "**Coverage gap:** `ep_procedures`" in glance
    assert "· 1 of 4 classified so far (duplicates merged)" in md
    assert "## Still open from earlier briefs (1)" in md and "Closed already" not in md


def test_brief_groups_documents_on_the_same_procedure_under_the_most_urgent():
    report = item(external_id="A-10-1", title="REPORT on X", extra={"procedure": "2026/0011(COD)"})
    amend = item(external_id="AM-1", title="ITRE amendments to X", extra={"procedure": "2026/0011(COD)"})
    other = item(external_id="B-10-9", title="Unrelated")
    md = render([(report, _v("monitor", reason="rep")), (amend, _v("this_month", reason="am")), (other, _v())],
                date(2026, 12, 12), date(2026, 12, 18), "SecureCo", {}, 3)
    assert "## This month (1)" in md and "## Monitor (1)" in md
    this_month = md.split("## This month (1)")[1].split("## Monitor")[0]
    assert this_month.index("ITRE amendments") < this_month.index("Same file: [Report on X]")
    assert "procedure 2026/0011(COD)" in this_month


def test_week_items_is_bounded_on_both_sides():
    from triage.cli import _week_items

    def it(day):
        x = item(external_id=day)
        x.extra["fetched_on"] = day
        return x

    items = {i.uid: i for i in (it("2026-12-04"), it("2026-12-05"), it("2026-12-11"), it("2026-12-18"))}
    got = sorted(i.extra["fetched_on"] for i in _week_items(items, date(2026, 12, 11)).values())
    assert got == ["2026-12-05", "2026-12-11"]


def test_brief_carries_over_open_deadlines_and_late_items(tmp_path, monkeypatch):
    """End to end on files: a consultation fetched two weeks ago comes back while open; a document a
    previous run could not classify shows up in the brief of the run that classified it."""
    import json as _json

    from triage import cli, clients, store

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(clients, "CLIENTS", tmp_path / "clients")
    clients.CLIENTS.mkdir()
    (clients.CLIENTS / "secureco.yaml").write_text("name: SecureCo\n", encoding="utf-8")
    consult = item(external_id="hys", title="NIS2 incident templates", deadline="2026-12-22",
                   url="https://ec.europa.eu/x")
    consult.extra["fetched_on"] = "2026-12-04"
    late = item(external_id="late", title="Left over from last run")
    late.extra["fetched_on"] = "2026-12-10"
    fresh = item(external_id="fresh", title="This week")
    fresh.extra["fetched_on"] = "2026-12-17"
    waiting = item(external_id="waiting", title="Not classified yet")
    waiting.extra["fetched_on"] = "2026-12-17"
    store.save_items([consult, late, fresh, waiting])
    store.save_verdicts([
        {"uid": consult.uid, "client": "secureco", **_v("act_now", reason="templates", on="2026-12-04")},
        {"uid": late.uid, "client": "secureco", **_v("this_month", reason="late one", on="2026-12-18")},
        {"uid": fresh.uid, "client": "secureco", **_v("monitor", relevant=False, on="2026-12-18")},
    ])
    (tmp_path / "data" / "last_fetch.json").write_text(_json.dumps({"sources": {"s": "ok: 2 items"}}))
    [path] = cli.cmd_brief(date(2026, 12, 18), "secureco")
    md = path.read_text(encoding="utf-8")
    assert "## Still open from earlier briefs (1)" in md and "NIS2 incident templates" in md
    assert "Left over from last run" in md and "classified late" in md
    assert "**Incomplete:** 1 of" in md


# ---- weekly run and brief on files (classify carry-over, eval isolation, backfills) -------------

@pytest.fixture
def repo(tmp_path, monkeypatch):
    from triage import classifier, clients, store

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(clients, "CLIENTS", tmp_path / "clients")
    clients.CLIENTS.mkdir()
    (clients.CLIENTS / "secureco.yaml").write_text("name: SecureCo\n", encoding="utf-8")
    calls = []

    class Fake:
        batch_size = 10

        def __init__(self, system):
            pass

        def batch(self, users):
            calls.append(len(users))
            return [Verdict(relevant=True, urgency="monitor", reason="new verdict") for _ in users]

    monkeypatch.setitem(classifier.BACKENDS, classifier.PROVIDER, Fake)
    return SimpleNamespace(store=store, calls=calls)


def _fetched(day, **kw):
    it = item(**kw)
    it.extra["fetched_on"] = day
    return it


def _motion(ext, day, joint=False):
    return _fetched(day, source_id="ep_procedures", external_id=ext, title="MOTION FOR A RESOLUTION on X",
                    doc_type="European Parliament – " + ("joint " if joint else "") + "motion for a resolution")


def test_classify_keeps_verdicts_from_older_prompts_and_copies_to_new_duplicates(repo):
    from triage import cli

    old = _fetched("2026-12-11", external_id="old")
    first, later = _motion("B10-0001", "2026-12-11"), _motion("B10-0002", "2026-12-17", joint=True)
    repo.store.save_items([old, first, later])
    repo.store.save_verdicts([
        {"uid": old.uid, "client": "secureco", "prompt_version": "v1", **_v("this_month", reason="v1 said so")},
        {"uid": first.uid, "client": "secureco", "prompt_version": "v2", **_v("this_month", reason="shown last week")},
    ])
    assert cli.cmd_classify(date(2026, 12, 18)) == 0
    assert repo.calls == []  # nothing new to judge: no model call
    verdicts = repo.store.load_client_verdicts("secureco")
    assert verdicts[old.uid]["reason"] == "v1 said so"
    assert verdicts[first.uid]["reason"] == "shown last week"  # not overwritten by the new joint motion
    assert verdicts[later.uid]["duplicate_of"] == first.uid and verdicts[later.uid]["reason"] == "shown last week"


def test_eval_rows_are_tagged_and_never_reach_the_brief(repo, monkeypatch):
    from triage import cli

    it = _fetched("2026-12-17", external_id="lab")
    repo.store.save_items([it])
    repo.store.save_verdicts([{"uid": it.uid, "client": "secureco", "prompt_version": "v1",
                               **_v("monitor", relevant=False, reason="production", on="2026-12-17")}])
    monkeypatch.setattr(cli, "load_labels", lambda: {it.uid: {}})
    cli.cmd_classify(date(2026, 12, 18), eval_items=True)
    rows = [r for r in repo.store._read_jsonl(repo.store.DATA / "verdicts.jsonl") if r.get("eval")]
    assert len(rows) == 1 and rows[0]["reason"] == "new verdict"
    [path] = cli.cmd_brief(date(2026, 12, 18), "secureco")
    md = path.read_text(encoding="utf-8")
    assert "new verdict" not in md and "Nothing new flagged relevant" in md


def test_backfill_brief_does_not_read_later_verdicts_or_fetches(repo):
    from triage import cli

    week = _fetched("2026-12-10", external_id="w", title="This week item")
    future = _fetched("2026-12-17", external_id="f", title="Future consultation", deadline="2027-01-30")
    repo.store.save_items([week, future])
    repo.store.save_verdicts([
        {"uid": week.uid, "client": "secureco", **_v("monitor", relevant=False, reason="first", on="2026-12-10")},
        {"uid": week.uid, "client": "secureco", **_v("act_now", reason="rewritten later", on="2026-12-17")},
        {"uid": future.uid, "client": "secureco", **_v("act_now", reason="later", on="2026-12-17")},
    ])
    [path] = cli.cmd_brief(date(2026, 12, 11), "secureco")
    md = path.read_text(encoding="utf-8")
    assert "rewritten later" not in md and "Future consultation" not in md


def test_late_item_classified_on_another_day_reaches_the_next_brief(repo):
    from triage import cli

    it = _fetched("2026-12-04", external_id="late", title="Left over")
    repo.store.save_items([it])
    repo.store.save_verdicts([{"uid": it.uid, "client": "secureco",
                               **_v("this_month", reason="judged on a Monday", on="2026-12-14")}])
    [path] = cli.cmd_brief(date(2026, 12, 18), "secureco")
    md = path.read_text(encoding="utf-8")
    assert "Left over" in md and "classified late" in md


def test_brief_uses_the_judged_member_of_a_duplicate_group(repo):
    from triage import cli

    judged, joint = _motion("B10-0001", "2026-12-15"), _motion("RC-B10-0001", "2026-12-17", joint=True)
    repo.store.save_items([judged, joint])
    repo.store.save_verdicts([{"uid": judged.uid, "client": "secureco", **_v("monitor", reason="judged", on="2026-12-15")}])
    [path] = cli.cmd_brief(date(2026, 12, 18), "secureco")
    md = path.read_text(encoding="utf-8")
    assert "judged" in md and "Incomplete" not in md and "2 versions tabled" in md
