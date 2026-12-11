# EU Policy Triage

An LLM agent that reads the week's official EU policy output and tells one public affairs client **what matters, how urgently, and why**, with every claim linked to its source. Its accuracy is **measured against hand labels**, not assumed.

> Status: MVP in progress. Product spec: [docs/PRD.md](docs/PRD.md).

## Why
Public affairs teams have to catch EU proposals, consultations and procedural steps while there is still time to influence them. Most of what Brussels publishes in a week is irrelevant to any one organisation, so analysts lose hours sorting it. This project tests one question: **can an LLM do that first pass reliably enough to trust, and how would we know?**

## How it works
```
official EU sources ──► fetch ──► allowlist check ──► dedupe ──► LLM verdict per item ──► weekly brief
                                                                      │
                                                    hand labels ──► eval (recall / precision)
```

| Step | What happens |
|---|---|
| **Fetch** | New items from EUR-Lex (Commission proposals and communications, via the Publications Office SPARQL endpoint), Have Your Say (consultations and calls for evidence, with closing dates), and the European Parliament Open Data API (legislative procedures updated this week). |
| **Allowlist** | Every item URL must be on an approved domain for its tier (`config/sources.yaml`). Official = EU institutions (`*.europa.eu`). Non-official outlets can only be added deliberately as `secondary`, and the brief labels them. |
| **Classify** | One structured LLM call per item, returning `relevant`, `urgency` (`act_now` / `this_month` / `monitor`) and a one-sentence `reason`. The prompt tells the model to prefer recall: when unsure, it flags the item as *monitor*. |
| **Brief** | `briefs/YYYY-Www.md`: relevant items grouped by urgency, deadlines first, each linked to its source, plus a source-health section so a broken feed is visible, not silent. |
| **Evaluate** | `eval/labels.csv` holds hand labels. The label sheet hides the model's answer to avoid anchoring bias. `eval` reports recall, precision and urgency agreement. |

The client is fictional: **SecureCo**, a mid-size EU cybersecurity vendor (NIS2, Cyber Resilience Act, AI Act, certification, IT procurement). See `config/client_profile.yaml`.

## Run it locally
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export PYTHONPATH=src
export GEMINI_API_KEY=...               # free key from Google AI Studio; or see .env.example for Claude

python -m triage.cli fetch              # free: no LLM calls
python -m triage.cli classify --limit 10
python -m triage.cli brief
python -m triage.cli label-sheet        # then fill label_relevant / label_urgency in eval/labels.csv
python -m triage.cli eval
python -m pytest -q
```

## Automation
`.github/workflows/weekly.yml` runs every **Friday at 07:00 UTC**. It fetches, classifies and writes the brief, then commits `data/` and `briefs/` back to the repo. You can also start it manually in fetch-only mode to check the sources without any LLM cost. It runs on the **free Gemini API tier** (repo secret `GEMINI_API_KEY`), so it costs nothing. Calls are paced to stay inside the free per-minute limits. If the daily free quota runs out, it stops cleanly and the next run picks up the remaining items. To switch to Claude, set the repo variable `TRIAGE_PROVIDER=anthropic` and add the secret `ANTHROPIC_API_KEY`.

## Results
_To be filled after the first labelled evaluation: baseline vs improved prompt, error analysis._

## Design decisions
- **Weekly, not real-time.** This matches how PA teams plan. The trade-off: a consultation that opens and closes within one week can be missed. Mid-week alerts are the first item on the roadmap (PRD §8).
- **Recall over precision.** A missed consultation costs far more than a false alarm that an analyst dismisses in seconds.
- **Official sources by default.** Traceability is the product. Every line in the brief points to the primary document.
- **Free model first.** The MVP runs at zero cost on Gemini's free tier. The evaluation shows whether a paid model would be worth it, so that becomes a measured decision rather than a guess.
- **Flat files, not a database.** `data/*.jsonl` is committed, so every verdict can be audited in git history.

## License
MIT
