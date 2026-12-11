# PRD: EU Policy Triage

**Author:** Alexandre Awad · **Status:** Draft v0.2 · **Last updated:** 2026-12-11

## 1. Problem
Public affairs (PA) analysts have to spot early, while there is still time to influence it, any EU legislative or policy activity that affects their organisation. Every week the EU institutions publish a large volume of proposals, amendments, consultations, committee agendas and votes. Most of it is irrelevant to any given organisation. Today an analyst skims it by hand to find the handful of items that matter. That work is slow and repetitive, and it fails silently: a missed consultation is an opportunity lost for good.

## 2. Target user
**Primary persona:** a public affairs analyst at a mid-size European cybersecurity company (fictional client: *"SecureCo"*).
- **Policy interests:** NIS2 implementation, Cyber Resilience Act (CRA), AI Act (detection products that use ML), public procurement of IT/security services, EU cybersecurity certification (EUCC/EUCS).
- **Job to be done:** "Every week, tell me what happened in Brussels that I need to act on, and how soon."
- **What they value most:** not missing anything important, being able to verify every claim fast, and spending less time reading noise.

## 3. Goal and non-goals (MVP)
**Goal:** a weekly, source-linked brief that surfaces the relevant EU items for one client profile, ordered by urgency, with measured accuracy.

**In scope**
- One fictional client profile, defined in a config file.
- Sources: EUR-Lex (Commission proposals and communications), European Parliament legislative procedures (Open Data API, linked to the Legislative Observatory), and Commission "Have Your Say" consultations.
- **Source policy: official or vetted sources only.** Every item URL must match an allowlist (`config/sources.yaml`). The default is EU institutions and agencies (`*.europa.eu`). A non-official outlet can only be added deliberately as a `secondary` source, and the brief labels it as one.
- One automated run a week (Friday morning, GitHub Actions) that fetches the week's new items.
- For each item, an LLM classification: **relevant (yes/no)**, **urgency (act now / this month / monitor)** and a **one-sentence reason**, with a link to the source.
- Output: a Markdown weekly brief committed to the repo, relevant items first, sorted by urgency.
- An evaluation harness that compares the agent's verdicts against hand labels.

**Out of scope (and why)**
| Not building | Reason |
|---|---|
| Multiple clients | Prove quality on one profile first; more profiles add config, not insight. |
| Real-time or daily alerts | A weekly cadence fits the MVP. See trade-offs in section 7. |
| National parliaments and member-state sources | Different formats and languages; a scope multiplier. |
| Social media and stakeholder monitoring | Noisy, and access is harder; not core to the hypothesis. |
| A user interface beyond a simple demo | The brief is the product; a UI would not test the core question. |

## 4. How it works
1. **Fetch:** collect the week's new items from each source and skip IDs that have already been processed.
2. **Normalise:** title, date, institution, document type, summary or abstract, URL, and any deadline (e.g. consultation close date).
3. **Classify:** the LLM receives the client profile and one item, and returns structured JSON `{relevant, urgency, reason}`.
4. **Brief:** compile the relevant items into `briefs/YYYY-WW.md`, with deadlines first and each line linked to its source.
5. **Log:** store every verdict so it can be evaluated and audited later.

## 5. Success metrics
The test set is **~100 items hand-labelled by the author** (relevant / not relevant, plus urgency) and is fixed before any prompt tuning.

| Metric | Definition | MVP target |
|---|---|---|
| **Recall** (primary) | Share of truly relevant items the agent flags | **≥ _[TBD by Alexandre]_ %** |
| **Precision** | Share of flagged items that are truly relevant | **≥ _[TBD by Alexandre]_ %** |
| Urgency agreement | Share of relevant items where the urgency matches the label | Report it; no target for v1 |
| Traceability | Share of brief claims with a working source link | 100% |
| Cost per run | LLM API cost per weekly run | Report it; keep low |

**Why recall comes first:** in PA, a missed relevant item (e.g. a consultation that closes unnoticed) costs far more than a false alarm, which an analyst dismisses in seconds. The system is tuned to over-include, within reason.

**Evaluation protocol:** baseline prompt → measure → analyse the error types (e.g. indirect relevance missed, sector keyword false positives) → one targeted improvement → measure again. Report both runs in the README.

## 6. Assumptions to validate
- PA analysts receive a weekly volume that makes manual triage painful. *(Validate in 3–5 user conversations.)*
- An item's title and summary carry enough signal to judge relevance without the full text.
- A one-sentence reason with a link is enough for an analyst to trust or reject a verdict quickly.

## 7. Risks and trade-offs
- **Weekly cadence can miss short deadlines.** A consultation published Monday and closing before Friday would surface too late. *Accepted for the MVP; mitigation in "Next".*
- **Label bias.** The author labels the test set alone. *Mitigation: write the labelling guidelines before labelling, and have a second person double-label a 20-item sample.*
- **Source fragility.** Official sites change formats. *Mitigation: one fetcher per source and fail loudly.*
- **LLM errors on indirect relevance** (e.g. a horizontal procurement rule that affects security vendors). *Track it as a named error category.*
- **Secrets.** The API key lives only in GitHub Secrets and a local `.env`, which is gitignored.

## 8. What's next (post-MVP)
1. Urgent mid-week alerts for items that are relevant **and** have a deadline under 7 days.
2. Multiple client profiles, and a comparison of the same item across profiles.
3. An analyst feedback loop: a thumbs up or down on each brief item feeds the evaluation set.
4. More sources: Council agendas, EP committee meeting documents, ENISA publications.

## 9. Open questions
- What recall and precision targets are realistic for v1? *(Owner: Alexandre)*
- Classify on summaries only, or fetch the full text for borderline items?
- Who are the 3–5 PA practitioners to interview?
