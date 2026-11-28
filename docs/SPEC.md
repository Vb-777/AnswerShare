# AnswerShare: spec (written before the code)

## Problem
When a buyer asks an AI assistant "what is the best project-management tool for a 10-person agency?", the
answer names three to five products and cites a handful of pages. A brand that is not named, or is
named with wrong facts, loses that buyer before it ever sees them. Marketing teams cannot see this today:
answers vary run to run, differ across assistants, and nobody checks whether what the assistant says
about the brand is true.

## Users and the job
- **Primary user:** a growth or brand marketer at a B2B software company.
- **Job:** "Tell me how often AI assistants recommend us versus competitors for the questions our buyers
  ask, which sources they lean on, and what they get wrong about us, so I know what to fix."

## What one audit does
Input: brand, competitors, category, buyer context, the brand's fact sheet (founding year, HQ, starting
price, free plan, key feature) and its domains.

1. **Plan:** generate buyer questions across five intents (best-of, comparison, use case, alternatives,
   pricing), deduplicated.
2. **Collect:** ask each question to each assistant (Gemini, OpenAI; an offline simulator for tests).
3. **Extract:** which brands are mentioned, in what order, and which URLs are cited, and whose domain
   each URL belongs to.
4. **Verify:** pull factual claims about the audited brand out of the answers and check each against
   the fact sheet: supported, contradicted or unverifiable.
5. **Score:** answer share (share of answers that recommend the brand, weighted by position), citation
   share (share of citations pointing at the brand's own domains), and a list of flagged claims.
6. **Review gate:** if any claim is contradicted, if more than 20 % of provider calls failed, or if the
   extractor's confidence is low, the audit is held for human review before it is reported.

## Non-goals (v1)
- No dashboards or charts beyond the JSON report and a one-page HTML summary.
- No crawling of the cited pages; a citation is attributed by domain only.
- No sentiment scoring beyond "mentioned negatively" (e.g. "unlike X, ...").
- No scheduling of recurring audits.

## Reliability requirements
- Every provider call has a timeout (default 30 s) and up to 3 retries with exponential backoff and
  jitter on timeouts, 429 and 5xx. Non-retryable errors (400, auth) fail fast.
- A run stops when any of these is hit: max provider calls, max estimated cost (USD), or a wall-clock
  deadline. A stopped run is reported as partial, never as complete.
- Structured outputs from an LLM are validated with pydantic; one repair attempt, then fall back to the
  deterministic extractor and mark the item low-confidence.
- `POST /v1/audits` is idempotent on the `Idempotency-Key` header: same key and body returns the
  original audit; same key with a different body returns 409.
- Every step of every run is traced (Langfuse when configured, always to a local JSONL trace).

## Acceptance criteria
| # | Criterion | How it is tested |
|---|---|---|
| A1 | Mention extraction F1 ≥ 0.95 on the labelled eval set, and better than the naive baseline | `eval/run_eval.py` |
| A2 | Citation attribution precision and recall ≥ 0.95 | `eval/run_eval.py` |
| A3 | Claim verification accuracy ≥ 0.90; zero contradicted claims labelled "supported" | `eval/run_eval.py` |
| A4 | Answer-share error vs ground truth ≤ 0.05 (absolute) per audit | `eval/run_eval.py` |
| A5 | 5 repeated runs per case; the run-to-run spread is reported, and the CI gate fails if any metric falls below the stored baseline by more than its tolerance | `eval/run_eval.py --check` |
| A6 | A provider that times out or returns 5xx is retried; one that keeps failing is counted, and the audit is held for review above 20 % failures | `tests/test_reliability.py` |
| A7 | Budget and deadline stop the run and mark it partial | `tests/test_reliability.py` |
| A8 | Idempotency, validation (422), auth (401), 404 and 409 behave as specified | `tests/test_api.py` |
| A9 | Runs against PostgreSQL with Alembic migrations; `/healthz` and `/readyz` (DB check) | `tests/test_api.py`, CI |
| A10 | A contradicted claim always produces a review item; approving or rejecting it updates the audit | `tests/test_api.py` |
