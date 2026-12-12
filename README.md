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
| **Classify** | A structured LLM verdict for each item (batched 10 items per call on the Claude subscription), returning `relevant`, `urgency` (`act_now` / `this_month` / `monitor`) and a one-sentence `reason`. The prompt tells the model to prefer recall: when unsure, it flags the item as *monitor*. |
| **Brief** | `briefs/YYYY-Www.md`: relevant items grouped by urgency, deadlines first, each linked to its source, plus a source-health section so a broken feed is visible, not silent. |
| **Evaluate** | `eval/labels.xlsx` holds hand labels on a stratified sample (equal share per source, about half broadly digital titles, chosen at random with a fixed seed). The sheet hides the model's answer to avoid anchoring bias; its Guide tab defines what counts as relevant. `eval` reports recall, precision and urgency agreement. |

The client is fictional: **SecureCo**, a mid-size EU cybersecurity vendor (NIS2, Cyber Resilience Act, AI Act, certification, IT procurement). See `config/client_profile.yaml`.

## Run it locally
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export PYTHONPATH=src
export CLAUDE_CODE_OAUTH_TOKEN=...      # from `claude setup-token`; or ANTHROPIC_API_KEY / GEMINI_API_KEY, see .env.example

python -m triage.cli fetch              # free: no LLM calls
python -m triage.cli classify --limit 10
python -m triage.cli brief
python -m triage.cli label-sheet --sample 100   # blind, stratified sheet: eval/labels.xlsx (fill label_relevant / label_urgency)
python -m triage.cli eval
python -m pytest -q
```

## Automation
`.github/workflows/weekly.yml` runs every **Friday at 07:00 UTC**. It fetches, classifies and writes the brief, then commits `data/` and `briefs/` back to the repo. You can also start it manually in fetch-only mode to check the sources without any LLM cost. It picks the model provider from whichever repo secret exists:

| Secret | Provider | Cost |
| - | - | - |
| `CLAUDE_CODE_OAUTH_TOKEN` | Claude Opus 5.5 through the Claude Code CLI, billed to a Claude Pro/Max subscription | Included in the plan, counts against its usage limits |
| `ANTHROPIC_API_KEY` | Claude Opus 5.5 through the Anthropic API | Pay per token |
| `GEMINI_API_KEY` | Gemini free tier | Free, rate limited |

With the subscription token, documents are classified 10 per call to save plan usage. If a usage limit is hit (Claude) or the daily free quota runs out (Gemini), the job stops cleanly and the next run picks up the remaining items. Set the repo variable `TRIAGE_PROVIDER` to force a provider.

**Setting up the subscription token:** install Claude Code locally, run `claude setup-token`, approve in the browser, and copy the printed token (valid one year) into a repo secret named `CLAUDE_CODE_OAUTH_TOKEN` (Settings > Secrets and variables > Actions), or with `gh secret set CLAUDE_CODE_OAUTH_TOKEN`. Treat the token like a password: keep it only in that encrypted secret or in your local `.env` (which is gitignored), never in a committed file, an issue or a chat. GitHub masks it in the Actions logs. If it ever leaks, run `claude setup-token` again and overwrite the secret.

## Results
_To be filled after the first labelled evaluation: baseline vs improved prompt, error analysis._

## Design decisions
- **Weekly, not real-time.** This matches how PA teams plan. The trade-off: a consultation that opens and closes within one week can be missed. Mid-week alerts are the first item on the roadmap (PRD §8).
- **Recall over precision.** A missed consultation costs far more than a false alarm that an analyst dismisses in seconds.
- **Official sources by default.** Traceability is the product. Every line in the brief points to the primary document.
- **No per-token spend.** The weekly run uses an existing Claude subscription (or Gemini's free tier), so it costs nothing extra. The evaluation shows whether a paid API model would be worth it, so that becomes a measured decision rather than a guess.
- **Flat files, not a database.** `data/*.jsonl` is committed, so every verdict can be audited in git history.

## License
MIT
