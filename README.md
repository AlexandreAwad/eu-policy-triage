# EU Policy Triage

An LLM agent that reads the week's official EU policy output and tells each public affairs client **what matters, how urgently, and why**, with every claim linked to its source. Its accuracy is **measured against hand labels**, not assumed.

> Status: working MVP, runs weekly. Product spec: [docs/PRD.md](docs/PRD.md).

## Why
Public affairs teams have to catch EU proposals, consultations and procedural steps while there is still time to influence them. Most of what Brussels publishes in a week is irrelevant to any one organisation, so analysts lose hours sorting it. This project tests one question: **can an LLM do that first pass reliably enough to trust, and how would we know?**

## How it works
```
official EU sources ──► fetch ──► allowlist ──► document text ──► dedupe ──► LLM verdict per item and client ──► brief per client
                                                                                       │
client PDF ──► drafted profile ──► human review ──► config/clients/*.yaml               hand labels ──► eval (recall / precision)
```

| Step | What happens |
|---|---|
| **Fetch** | New items from EUR-Lex (Commission proposals and communications, via the Publications Office SPARQL endpoint), Have Your Say (consultations and calls for evidence, with closing dates), the European Parliament Open Data API (reports, opinions, trilogue agreements, adopted texts and motions for resolutions published this week, plus amendments tabled in ITRE, IMCO and LIBE, grouped into one item per amended draft), and ENISA publications (reports, technical guidance and advisories; corporate documents dropped). |
| **Allowlist** | Every item URL must be on an approved domain for its tier (`config/sources.yaml`). Official = EU institutions (`*.europa.eu`). Non-official outlets can only be added deliberately as `secondary`, and the brief labels them. |
| **Document text** | A bounded excerpt of each document (default 4,000 characters, about 1,000 tokens), cached in `data/texts.jsonl`: for Commission proposals, the start of the **Explanatory Memorandum** (the Commission's own summary of what the act does and why); for Have Your Say, the initiative's official summary; for Parliament documents, the opening of the text. Titles alone hide too much: a proposal titled "amending Regulation (EU) 2018/858 ... economic security" turns out to require that connected cars cannot be remote-controlled from outside the EU. |
| **Dedupe** | Parliament tables one motion for a resolution per political group on the same topic, then a joint one. They are grouped, classified once, and shown once in the brief ("7 versions tabled by different political groups"). |
| **Classify** | For each client, a structured LLM verdict per document (Gemini by default, 10 documents per request), returning `relevant`, `urgency` (`act_now` / `this_month` / `monitor`) and a one-sentence `reason`. The model judges from what the document does, not its title. It prefers recall (when genuinely unsure, it flags the item as *monitor*), but an item that only mentions digital or security in passing is not relevant. |
| **Brief** | `briefs/<client>/YYYY-Www.md`, one per enabled client. **At a glance** first: files per urgency, deadlines closing within 14 days, and any gap (a failed source, documents not classified yet), so a partial brief never looks complete. Then relevant items by urgency, each linked to its source under a short title (the full official title is the link's tooltip). Documents on the same procedure (a committee report and the amendments to it) appear as one entry. **Still open from earlier briefs** lists relevant consultations whose deadline has not passed, with days left, because each item is classified once, when fetched. Monitor items take one line each. Source health closes the brief. The layout only formats the model's verdicts; it never changes them. |
| **Evaluate** | `eval/labels.xlsx` holds hand labels on a stratified sample (equal share per source, about half broadly digital titles, chosen at random with a fixed seed). The sheet hides the model's answer to avoid anchoring bias; its Guide tab defines what counts as relevant. `eval` reports recall, precision and urgency agreement. |

## Clients
Each client is one file in `config/clients/`. The reference client is fictional: **SecureCo**, a mid-size EU cybersecurity vendor (NIS2, Cyber Resilience Act, AI Act, certification, IT procurement), in `config/clients/secureco.yaml`; the hand labels were made for it.

To add a client, give the agent a document about it, such as an annual report or the one-page brief a consultant writes after the first meeting:
```bash
python -m triage.cli new-client path/to/client-brief.pdf
```
The model reads the first ~30,000 characters and drafts `config/clients/<name>.yaml`: description, the EU files the client must follow, what is out of scope, and the quotes from the document that justify each interest. The draft is saved with `enabled: false`. **A person reads and corrects it, then sets `enabled: true`**: the profile drives every verdict, so a wrong interest list silently skews the whole brief. Each enabled client gets its own classification and brief, so every client multiplies the weekly model calls.

## Onboarding form
A short form builds a profile without editing YAML. It runs locally:
```bash
pip install -r requirements-ui.txt
streamlit run app/onboarding.py
```
1. **Who is it for:** an organisation (company, association, NGO, or a client you advise) or an individual.
2. **About:** name, type, country, a few lines on what the organisation does. Organisations can instead upload a PDF and reuse the profile drafter above.
3. **Interests:** pick sectors (organisations) or topics (individuals); each one pre-ticks named EU files with the angle that matters, which you untick, edit or add to. Named files, not bare sectors, because that is what the classifier reasons from.
4. **Alert days:** up to 3 weekdays. Each brief covers what was published since the previous one.
5. **Review:** shows exactly what the classifier will read, then writes `config/clients/<id>.yaml` (never over an existing profile unless you tick "replace"). Commit and push it.

For individuals, "act now" means a Have Your Say consultation they can still answer closes within 14 days, since any EU resident can respond. Profiles for individuals are not covered by the evaluation yet.

## Run it locally
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export PYTHONPATH=src
export GEMINI_API_KEY=...               # free key from aistudio.google.com/apikey; or CLAUDE_CODE_OAUTH_TOKEN / ANTHROPIC_API_KEY, see .env.example

python -m triage.cli fetch              # free: no LLM calls
python -m triage.cli texts              # free: downloads document excerpts
python -m triage.cli classify --limit 10
python -m triage.cli brief
python -m triage.cli label-sheet --sample 100   # blind, stratified sheet: eval/labels.xlsx (fill label_relevant / label_urgency)
python -m triage.cli eval                       # latest verdicts
python -m triage.cli eval --prompt-version v1   # title-only baseline
python -m triage.cli classify --eval-items      # re-classify just the labelled items after a change
python -m triage.cli new-client brief.pdf      # draft a client profile from a PDF
python -m pytest -q
```
On Windows PowerShell, set variables with `$env:PYTHONPATH='src'` and `$env:GEMINI_API_KEY='...'`.

## Automation
`.github/workflows/weekly.yml` runs every **weekday at 07:00 UTC** and works only on days when at least one client is due (`alert_days` in its profile, default Friday; `python -m triage.cli due` lists them). It fetches, classifies and writes the brief for the clients due that day, then commits `data/` and `briefs/` back to the repo. You can also start it manually in fetch-only mode to check the sources without any LLM cost. It uses **Gemini by default** (free, chosen after the eval: precision 75% vs 43%), so the weekly run does not use the Claude plan. To use Claude instead, set the repo variable `TRIAGE_PROVIDER` to `claude-code` or `anthropic`. Providers and their secrets:

| Secret | Provider | Cost |
| - | - | - |
| `CLAUDE_CODE_OAUTH_TOKEN` | Claude Opus 5.5 through the Claude Code CLI, billed to a Claude Pro/Max subscription | Included in the plan, counts against its usage limits |
| `ANTHROPIC_API_KEY` | Claude Opus 5.5 through the Anthropic API | Pay per token |
| `GEMINI_API_KEY` | Gemini Flash through the Gemini API (**default**) | Free tier, rate limited. For EEA users Google applies its paid-service data terms, so inputs are not used for training |

Documents are classified 10 per call (Claude subscription and Gemini) to save plan usage. If a usage limit is hit (Claude) or the daily free quota runs out (Gemini), classification stops cleanly and the brief is written with what was classified. If Gemini is overloaded or times out, the request is retried; after three failed batches classification stops the same way. Items left unclassified are picked up by the next run (classification looks back 14 days) and appear in that run's brief marked "classified late". The manual **eval** mode re-classifies the labelled items with the chosen provider and prints before/after scores in the run summary. Its verdicts are tagged `eval` and never feed a client's brief, so trying another provider cannot change what a client was told. A weekly run never re-judges a document that already has a verdict; a new duplicate of a judged document (another group's version of the same resolution) inherits that verdict without a model call.

**Setting up the subscription token:** install Claude Code locally, run `claude setup-token`, approve in the browser, and copy the printed token (valid one year) into a repo secret named `CLAUDE_CODE_OAUTH_TOKEN` (Settings > Secrets and variables > Actions), or with `gh secret set CLAUDE_CODE_OAUTH_TOKEN`. Treat the token like a password: keep it only in that encrypted secret or in your local `.env` (which is gitignored), never in a committed file, an issue or a chat. GitHub masks it in the Actions logs. If it ever leaks, run `claude setup-token` again and overwrite the secret.

## Results
98 hand-labelled items (SecureCo), stratified sample from a 30-day backfill. The sample over-represents digital titles, so the numbers describe this sample, not a typical week.

> **Scope of these numbers.** Every score below is for the fictional client SecureCo only, against labels made by one person (the author) for that profile. They say nothing yet about clients added from a PDF: a new client's accuracy is unmeasured until someone labels a sample for it (`label-sheet`, then `eval`).

| Version | Recall | Precision | Notes |
|---|---|---|---|
| v1, title only, blind labels (`eval/labels_blind_v1.xlsx`) | 56% | 39% | First pass labels |
| v1, title only, reviewed labels (`eval/labels.xlsx`) | 83% | 43% | After the labeller reviewed disagreements; every change is noted in the sheet |
| v2, reads document text (Gemini Flash, free tier), reviewed labels | 75% | 75% | All 98 items; urgency agreement 50% → 83%. Blind labels: 44% / 58% |

v2 changes three things at once: the model reads an excerpt of each document, it runs on Gemini instead of Claude Opus, and the prompt has a stricter rule for "monitor". So the gain cannot be credited to the document text alone. What changed: false alarms fell from 13 to 3 (repeated Parliament resolutions, energy, data-centre and payments files are now correctly dropped), and the vehicle type-approval proposal is now caught from its text. Two borderline items labelled "yes" are now missed (European Critical Communication System, Omnibus IV digitalisation of product compliance). With 12 relevant items in the sample, one item moves recall by 8 points.

Main v1 errors: a vehicle type-approval proposal whose cybersecurity content was invisible from the title (miss), and 13 false alarms, all of them low-urgency "monitor" flags, three of them copies of the same Parliament resolution.

## Design decisions
- **Weekly, not real-time.** This matches how PA teams plan. The trade-off: a consultation that opens and closes within one week can be missed. Mid-week alerts are the first item on the roadmap (PRD §8).
- **Recall over precision.** A missed consultation costs far more than a false alarm that an analyst dismisses in seconds.
- **Official sources by default.** Traceability is the product. Every line in the brief points to the primary document.
- **No per-token spend.** The weekly run uses Gemini's free tier, so it costs nothing and leaves the Claude subscription for other work. Claude remains a one-setting switch. The provider was chosen on the eval, not on reputation.
- **Bounded reading, not whole documents.** About 1,000 tokens per document from its most informative part (the Explanatory Memorandum for Commission proposals). Whole acts run to 100+ pages; reading them would multiply cost and hit free-tier limits for little gain in a relevance decision.
- **The model drafts client profiles, a person approves them.** The profile drives every verdict, so a model-drafted profile is saved disabled until someone has read it.
- **Flat files, not a database.** `data/*.jsonl` is committed, so every verdict can be audited in git history.

## License
MIT
