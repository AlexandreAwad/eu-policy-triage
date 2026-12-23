# PRD: EU Policy Triage

**Author:** Alexandre Awad · **Status:** v0.3 (MVP built and evaluated) · **Last updated:** 2026-12-12

## 1. Problem
Public affairs (PA) analysts have to spot early, while there is still time to influence it, any EU legislative or policy activity that affects their organisation. Every week the EU institutions publish a large volume of proposals, amendments, consultations, committee agendas and votes. Most of it is irrelevant to any given organisation. Today an analyst skims it by hand to find the handful of items that matter. That work is slow and repetitive, and it fails silently: a missed consultation is an opportunity lost for good.

## 2. Target user
**Primary persona:** a public affairs analyst at a mid-size European cybersecurity company (fictional client: *"SecureCo"*).
- **Policy interests:** NIS2 implementation, Cyber Resilience Act (CRA), AI Act (detection products that use ML), public procurement of IT/security services, EU cybersecurity certification (EUCC/EUCS).
- **Job to be done:** "Every week, tell me what happened in Brussels that I need to act on, and how soon."
- **What they value most:** not missing anything important, being able to verify every claim fast, and spending less time reading noise.

## 3. Goal and non-goals (MVP)
**Goal:** a weekly, source-linked brief per client that surfaces the relevant EU items, ordered by urgency, with measured accuracy.

**In scope**
- Client profiles in config files (`config/clients/`). The reference client is fictional (SecureCo); the evaluation is done on it.
- A new client profile can be drafted by the model from a document about the client (an annual report, or the one-page brief a consultant writes after the first meeting). A person reviews it before it is used.
- Sources: EUR-Lex (Commission proposals and communications), European Parliament legislative documents (Open Data API, linked to the Legislative Observatory), amendments tabled in the ITRE, IMCO and LIBE committees (one item per amended draft), ENISA publications, and Commission "Have Your Say" consultations. Council meeting agendas are not covered: the Council website blocks automated access.
- **Source policy: official or vetted sources only.** Every item URL must match an allowlist (`config/sources.yaml`). The default is EU institutions and agencies (`*.europa.eu`). A non-official outlet can only be added deliberately as a `secondary` source, and the brief labels it as one.
- One automated run a week (Friday morning, GitHub Actions) that fetches the week's new items.
- A bounded excerpt of each document's text (about 1,000 tokens from its most informative part), not just its title.
- For each item and client, an LLM classification: **relevant (yes/no)**, **urgency (act now / this month / monitor)** and a **one-sentence reason**, with a link to the source.
- Output: one Markdown weekly brief per client, committed to the repo, relevant items first, sorted by urgency. Near-identical documents (the same Parliament resolution tabled by several political groups) appear once.
- An evaluation harness that compares the agent's verdicts against hand labels.

**Out of scope (and why)**
| Not building | Reason |
|---|---|
| Real-time or daily alerts | A weekly cadence fits the MVP. See trade-offs in section 7. (Post-MVP, each profile can pick up to 3 brief days a week; see section 8.) |
| National parliaments and member-state sources | Different formats and languages; a scope multiplier. |
| Social media and stakeholder monitoring | Noisy, and access is harder; not core to the hypothesis. |
| Reading whole documents | Acts run to 100+ pages. A bounded excerpt is enough for a relevance decision and keeps the run free. |

## 4. How it works
1. **Fetch:** collect the week's new items from each source and skip IDs that have already been processed.
2. **Normalise:** title, date, institution, document type, summary or abstract, URL, and any deadline (e.g. consultation close date).
3. **Read:** download a bounded excerpt of each document: the start of the Explanatory Memorandum for Commission proposals, the official summary for Have Your Say, the opening of the text for Parliament documents.
4. **Group:** treat the per-group versions of one Parliament resolution as one document.
5. **Classify:** for each client, the LLM receives the client profile and a batch of 10 documents, and returns structured JSON `{relevant, urgency, reason}` per document. Default model: Gemini Flash (free tier).
6. **Brief:** compile the relevant items into `briefs/<client>/YYYY-Www.md`: an at-a-glance block (urgency counts, deadlines within 14 days, coverage gaps), items by urgency with documents on the same procedure grouped, open deadlines carried over from earlier briefs, and source health. Each line links to its source.
7. **Log:** store every verdict, with client, model and prompt version, so it can be evaluated and audited later.

## 5. Success metrics
The test set is **~100 items hand-labelled by the author** (relevant / not relevant, plus urgency) and is fixed before any prompt tuning.

| Metric | Definition | MVP target | Current (v2) |
|---|---|---|---|
| **Recall** (primary) | Share of truly relevant items the agent flags | **≥ 70%** | 75% (9 of 12): meets target |
| **Precision** | Share of flagged items that are truly relevant | **≥ 60%** | 75% (9 of 12): meets target |
| Urgency agreement | Share of relevant items where the urgency matches the label | Report it; no target for v1 | 83% |
| Traceability | Share of brief claims with a working source link | 100% | 100% (every item links to its source) |
| Cost per run | LLM cost per weekly run | 0 € (free tier) | 0 € |

**Targets:** recall ≥ 70% and precision ≥ 60%, set by the author for the MVP. v1 met recall (83%) but failed precision (43%); v2 meets both (75% / 75%). With 12 relevant items in the test set, each missed item costs about 8 points of recall, so the recall target allows at most three misses.

**Why recall comes first:** in PA, a missed relevant item (e.g. a consultation that closes unnoticed) costs far more than a false alarm, which an analyst dismisses in seconds. The system is tuned to over-include, within reason.

**Evaluation protocol:** baseline prompt → measure → analyse the error types (e.g. indirect relevance missed, sector keyword false positives) → one targeted improvement → measure again. Report both runs in the README.

**Results so far (98 labelled items, SecureCo):**

| Version | Recall | Precision | Urgency agreement |
|---|---|---|---|
| v1: title and metadata only (Claude Opus) | 83% | 43% | 50% |
| v2: reads a document excerpt (Gemini Flash), stricter "monitor" rule | 75% | 75% | 83% |

These scores cover SecureCo only, labelled by one person; accuracy for any other client, including those drafted from a PDF, is not measured. v2 cut false alarms from 13 to 3 and caught a proposal whose security content was invisible from its title, but missed two borderline items. Caveats: v2 changed the model and the prompt as well as adding text, so the gain can't be credited to the text alone; and with 12 relevant items in the sample, one item moves recall by 8 points.

## 6. Assumptions to validate
- PA analysts receive a weekly volume that makes manual triage painful. *(Validate in 3–5 user conversations.)*
- ~~An item's title and summary carry enough signal to judge relevance without the full text.~~ **Invalidated:** titles often hide or overstate the relevant angle; v1 errors were mostly of this kind. The classifier now reads a document excerpt.
- A model-drafted client profile, reviewed by a person, is as good a basis as a hand-written one. *(Validate by drafting SecureCo's profile from a fictional brief and comparing verdicts.)*
- A one-sentence reason with a link is enough for an analyst to trust or reject a verdict quickly.

## 7. Risks and trade-offs
- **Weekly cadence can miss short deadlines.** A consultation published Monday and closing before Friday would surface too late. *Accepted for the MVP; mitigation in "Next".*
- **Label bias.** The author labels the test set alone. *Mitigation: write the labelling guidelines before labelling, and have a second person double-label a 20-item sample.*
- **Source fragility.** Official sites change formats. *Mitigation: one fetcher per source and fail loudly.*
- **LLM errors on indirect relevance** (e.g. a horizontal procurement rule that affects security vendors). *Track it as a named error category.*
- **Wrong client profile.** A model-drafted profile with a missing or invented interest silently skews every verdict. *Mitigation: drafts are saved disabled, cite the source document for each interest, and need a person's review.*
- **Free-tier dependency.** Gemini's free tier has rate limits and sometimes answers "high demand". *Mitigation: batching, retries, and a failed batch is retried next run; Claude stays one setting away.*
- **Small evaluation set.** 12 relevant items out of 98, so single items swing the metrics. *Mitigation: report counts, not just percentages; grow the set from analyst feedback.*
- **Secrets.** API keys live only in GitHub Secrets and a local `.env`, which is gitignored.

## 8. What's next (post-MVP)
1. Urgent mid-week alerts for items that are relevant **and** have a deadline under 7 days.
2. A comparison of the same item across client profiles, and an eval set for a second client.
3. An analyst feedback loop: a thumbs up or down on each brief item feeds the evaluation set.
4. More sources: Council agendas, EP committee meeting documents, ENISA publications.
5. A user interface: upload a client PDF and review the drafted profile, read each week's brief per client, and mark items relevant or not (which also feeds point 3). **Started:** an onboarding form (`app/onboarding.py`) asks whether the alerts are for an organisation or an individual, then sectors or topics (pre-filled with named EU files), then up to 3 brief days a week, and writes the profile after a review screen.
6. Individual users (decided 2026-12-16, to bring citizens closer to EU institutions): a plain-language brief, and "read more" links to press coverage from a vetted outlet allowlist (secondary tier, labelled, never replacing the official link). Individual profiles have no eval set yet.

## 9. Open questions
- ~~Classify on summaries only, or fetch the full text?~~ Decided: a bounded excerpt for every item (see section 4).
- Is the recall drop in v2 (two borderline items) acceptable for the precision gain, given that recall is the primary metric?
- Who are the 3–5 PA practitioners to interview?
