# Build notes: failures found and fixed

These are the notes Kasparro's application asks for ("an agent you personally coded: its task, tools,
repeated-run results and a failure you fixed"). Edit them so they describe your own part accurately.

## How it was built
- The spec came first ([SPEC.md](SPEC.md)): scope, non-goals, reliability rules and acceptance criteria A1–A10. Each
  criterion maps to a test or to an eval metric before any code existed.
- Implementation followed the spec module by module: schemas → simulator → extractor and verifier → LangGraph workflow → database and API → eval harness. Each step was checked by tests or by an eval run before the next one started.
- Verification: 22 pytest tests (reliability, extraction traps, API against real PostgreSQL, provider parsing),
  `alembic check`, ruff, and `eval/run_eval.py --check`, which runs 60 audits (12 cases × 5 repeated runs) against a
  stored baseline.

## Failure 1: a fix for one trap broke recall on another
- **Symptom:** in the first eval sanity run, answer 1 lost its "Stride" mention.
- **Cause:** to stop "find their stride" from counting as the brand, the extractor rejects "Stride" when the word before
  it is a determiner ("their", "in", "a"...). It looked at the last word within 20 characters, and that window reached
  back across the sentence boundary: `...was founded in 2017.\n\n2. **Stride**`. The word "in" belonged to the previous
  sentence.
- **Fix:** only the word immediately before the match counts.
- **Verified by:** a regression test (`test_regression_brand_after_a_sentence_ending_in_a_determiner_word`), with
  mention F1 back to 1.0 on the eval.

## Failure 2: perfect in-distribution scores hid three failure classes
- **Symptom:** every metric was 1.0 on the simulator. Because I wrote both the simulator and the extractor, that only
  meant it handled the traps I had designed.
- **Test:** a held-out generator with formats the simulator never produces: markdown tables, `Founded: 2017` lines,
  "I'd skip X", and bare domains such as `kanba.app/pricing`.
- **Result before the fix:**
  - negative-mention accuracy 0.87;
  - citation recall 0.44;
  - claims in tables and key-value lines were missed.
- **Fix:**
  - a wider negative-cue pattern;
  - scheme-less citations, counted only when they have a path or a cue word ("more at …"), so that "Plannery.io is
    fast" stays a mention and is not treated as a citation;
  - markdown-table parsing that maps header columns to attributes;
  - key-value lines attached to the brand of their list item.
- **Result after the fix:** negative accuracy 1.00 and citation recall 1.00. That set is now part of development.
- **A bug in the test data itself:** the held-out generator had split a markdown table with blank lines. That is not
  valid markdown, so it was fixed in the generator, not in the extractor.
- **A second held-out set**, written after the fixes and run once:
  - mention F1 0.975;
  - claim accuracy 0.50;
  - 0 critical errors (no contradicted claim reported as supported).

  It was left unfixed on purpose. It shows where rules stop and the LLM extractor has to take over.

## Repeated-run results (offline)
- 5 runs per case. The median std of the audited brand's answer share is 0.039 and the maximum is 0.064.
- So a single run can misstate answer share by several points, and reports carry the spread.
- Estimated cost is about $0.006 per 17-question audit at Gemini 2.5 Flash prices. These token counts are simulated.
  Live runs record real usage.
