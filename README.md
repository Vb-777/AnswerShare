# AnswerShare: Multi-Agent AI Visibility Audit

When a buyer asks an AI assistant *"what's the best project-management tool for a 10-person agency?"*,
the answer names a few products and cites a few pages. AnswerShare measures that for one brand:

- **Answer share:** how much of the assistants' recommendations go to the brand, weighted by position.
- **Citation share:** how many of the cited pages are the brand's own.
- **Flagged claims:** what the assistants say about the brand that contradicts its own fact sheet.

The spec was written before the code: [docs/SPEC.md](docs/SPEC.md), with hypotheses, non-goals and acceptance criteria A1–A10.

## How an audit runs (LangGraph)

```
plan ──► collect ──► extract + verify ──► review_gate ──► report
             │ (no answers at all)
             └──────────► fail
```

| Agent | Does | Reliability |
|---|---|---|
| planner | 5 intents of buyer questions (best-of, comparison, use case, alternatives, pricing), deterministic so runs compare | — |
| collector | asks every question to every assistant (Gemini with Google Search grounding, OpenAI, or the offline simulator) | 30 s timeout per call; 3 attempts with backoff and jitter on timeouts, 429 and 5xx; fails fast on 400/auth; stops at max calls, max cost or deadline and marks the run **partial** |
| extractor | brands mentioned and in what order, negative mentions, cited URLs and whose domain they are | rules by default; Gemini structured output optional, validated with pydantic, one repair attempt, then falls back to rules and flags low confidence |
| verifier | claims about each brand checked against its fact sheet: supported, contradicted, unverifiable | a contradicted claim is never reported as supported (0 such errors in every eval) |
| reviewer | holds the report for a human if a claim contradicts the fact sheet, more than 20 % of calls failed, or the run stopped early | review queue in the API; the audit is released or rejected once every item is decided |

Every step and every provider call is a span: sent to Langfuse when `LANGFUSE_*` keys are set, and always written to `traces/<audit>.jsonl`.

## API (FastAPI + PostgreSQL)

| | |
|---|---|
| `POST /v1/audits` | 202 with `Location`. Idempotent on `Idempotency-Key`: same key and body returns the original (200); same key with a different body returns 409 |
| `GET /v1/audits/{id}` | status, report, review items · `/summary` gives a one-page HTML |
| `GET /v1/reviews?status=pending` · `POST /v1/reviews/{id}/decision` | the human review queue (409 if already decided) |
| `GET /healthz` · `GET /readyz` | liveness, and readiness with a database check (503 when the DB is down) |

All `/v1` routes need `X-API-Key`. Request bodies are validated (422). The schema lives in Alembic migrations, and `alembic check` confirms the models and migrations agree. Background jobs record failures on the audit rather than losing them.

## Evaluation (`python eval/run_eval.py --check`)

The **offline simulator** (`answershare/world.py`) writes assistant-style answers about six fictional brands and records the ground truth. It includes these traps:
- a brand that is an ordinary word ("Stride" vs "find their stride");
- a brand that prefixes a common term ("Kanba" vs "Kanban board");
- a review site whose domain contains a brand name;
- footnote citations;
- claims made through a pronoun ("It starts at $9");
- negative mentions;
- hallucinated facts.

The test set is 12 cases × **5 repeated runs** = 60 audits and 1,020 answers. Answers vary by run, as sampled LLM output does.

| metric | naive baseline | AnswerShare rules |
|---|---|---|
| mention F1 | 0.955 (worst run 0.911) | 1.000 |
| order of recommendations exactly right | 34 % | 100 % |
| citation precision / recall | 0.898 / 0.898 | 1.000 / 1.000 |
| claim verification accuracy | 0.876 | 1.000 |
| contradicted claims missed | 79 | 0 |
| answer-share error vs truth (mean / worst audit) | 0.064 / 0.179 | 0.000 / 0.000 |

**Read the in-distribution numbers with care.** I wrote both the simulator and the extractor, so 1.0 only shows that it handles the traps I designed. That is why there are two held-out sets:
- **Held-out set 1** used formats the simulator never produces: markdown tables, `Founded: 2017`, "I'd skip X", bare domains. It exposed three failure classes: negative cues, citations without `https://`, and table and key-value claims. Fixing them took citation recall **0.44 → 1.00** and negative-mention accuracy **0.87 → 1.00**. That set is now part of development and no longer held out.
- **Held-out set 2** was written after those fixes and run once, with no changes made in response:
  - mention F1 **0.975**;
  - citation precision and recall **1.00**;
  - claim accuracy only **0.50**. "Free for up to 5 users", "No free option" and "Pune-based" are not covered by the rules.
  - **0 critical errors**: missed claims come out as unknown, never as falsely "supported".

  This is the case for the Gemini structured-output extractor on live answers, and the next thing to measure.

The **run-to-run spread** of a brand's answer share is a median std of 0.039 and a maximum of 0.064 across 5 runs. That is why one run is not enough to report. The **regression gate** in CI fails if any gated metric drops below `eval/baseline.json` by more than its tolerance.

## Live run (needs a Gemini API key; the free tier works)

```bash
export GEMINI_API_KEY=...
python -m answershare.cli audit examples/live_example.json --providers gemini --runs 5            # rules extractor
python -m answershare.cli audit examples/live_example.json --providers gemini --runs 5 --extractor llm --compare
```

Live answers are cached per (question, run), so repeating the command replays them at no cost. `results/live/summary.json` holds the mean and spread of each brand's answer share, the total cost, the latency and the flagged claims. Before the run, fill in the brand's fact sheet in the example file **from the brand's own website**: only facts you have checked should be used to judge the assistants.

## Run it

```bash
pip install -e ".[dev]"
export DATABASE_URL=postgresql://user@localhost:5432/answershare && alembic upgrade head
pytest -q                                   # 22 tests, on PostgreSQL
python eval/run_eval.py --check
uvicorn answershare.api:app --port 8080     # or: docker compose up
```

Deployment: `fly.toml` runs migrations as the release command, uses `/readyz` as the health check and deploys rolling. It has **not been deployed** from this environment: no Docker daemon or Fly account was available here.

## Not done yet (and why)
- **No live numbers** until it runs with a Gemini key. Every figure above comes from the simulator and the held-out sets.
- The **LLM extractor** is implemented, but it has not been evaluated against labelled live answers.
- **OpenAI** is wired up but untested, since it needs a paid key.
- **Langfuse export** only works when keys are set. The local JSONL trace always works.

## License

MIT License. See [LICENSE](LICENSE).
