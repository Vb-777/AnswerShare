"""Command line.

  python -m answershare.cli audit examples/plannery.json                  # offline (simulated assistant)
  GEMINI_API_KEY=... python -m answershare.cli audit examples/live.json --providers gemini --runs 5
  python -m answershare.cli audit examples/live.json --providers gemini --runs 5 --extractor llm

With --runs N the same audit is repeated N times (live answers are cached per run, so a repeat of the
command replays them for free). The summary reports mean and spread of each brand's answer share, cost
and latency, and, with --compare, how often the rule and LLM extractors agree on live answers.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics as st
import sys
from pathlib import Path

from .extract import RuleExtractor
from .graph import Audit
from .schemas import AuditRequest
from .tracing import Tracer


async def main_async(a):
    req = AuditRequest.model_validate_json(Path(a.request).read_text())
    if a.providers:
        req.providers = a.providers.split(",")
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    tracer = Tracer(out_dir / "trace.jsonl")
    audit = Audit(extractor=a.extractor, tracer=tracer)
    reports, agree = [], []
    for run in range(a.runs):
        res = await audit.run(req, run=run)
        rep = res["report"]
        reports.append(rep)
        (out_dir / f"report_run{run}.json").write_text(rep.model_dump_json(indent=1))
        (out_dir / f"answers_run{run}.json").write_text(json.dumps([x.model_dump() for x in res["answers"]], indent=1))
        if a.compare and a.extractor == "llm":
            rules = RuleExtractor([req.brand, *req.competitors])
            for e, ans in zip(res.get("extractions", []), [x for x in res["answers"] if x.ok], strict=False):
                r = rules(ans.text)
                agree.append({m.brand for m in e.mentions} == {m.brand for m in r.mentions})
        print(f"run {run}: {rep.status}  ok={rep.answers_ok} failed={rep.answers_failed}  cost=${rep.cost_usd:.4f}  "
              f"p50={rep.latency_ms_p50:.0f} ms  {req.brand.name} share={next(s.answer_share for s in rep.scores if s.brand == req.brand.name):.3f}")
    names = [s.brand for s in reports[0].scores]
    summary = {"runs": a.runs, "brand": req.brand.name, "providers": req.providers, "extractor": a.extractor,
               "cost_usd_total": round(sum(r.cost_usd for r in reports), 5),
               "latency_ms_p50_median": st.median(r.latency_ms_p50 for r in reports),
               "statuses": [r.status for r in reports], "answer_share": {}}
    for n in names:
        xs = [next(s.answer_share for s in r.scores if s.brand == n) for r in reports if r.scores]
        if xs:
            summary["answer_share"][n] = {"mean": round(st.mean(xs), 4), "std": round(st.pstdev(xs), 4),
                                          "min": round(min(xs), 4), "max": round(max(xs), 4)}
    summary["flagged_claims"] = sorted({f"{c.attribute}: stated {c.stated}, expected {c.expected}" for r in reports for c in r.flagged_claims})
    if agree:
        summary["llm_vs_rules_mention_agreement"] = round(sum(agree) / len(agree), 4)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="answershare")
    sub = ap.add_subparsers(dest="cmd", required=True)
    au = sub.add_parser("audit")
    au.add_argument("request")
    au.add_argument("--providers", default=None)
    au.add_argument("--runs", type=int, default=1)
    au.add_argument("--extractor", default="rules", choices=["rules", "naive", "llm"])
    au.add_argument("--compare", action="store_true")
    au.add_argument("--out", default="results/live")
    a = ap.parse_args(argv)
    asyncio.run(main_async(a))


if __name__ == "__main__":
    main(sys.argv[1:])
