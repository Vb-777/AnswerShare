"""Evaluation: labelled answers from the offline simulator, 5 repeated runs per case, the naive baseline
against the rule extractor, and a regression gate against eval/baseline.json.

  python eval/run_eval.py                # run and write results/eval.json and results/eval.md
  python eval/run_eval.py --check        # also fail (exit 1) if any metric regressed beyond tolerance
  python eval/run_eval.py --update       # accept the current numbers as the new baseline
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics as st
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from answershare.extract import NaiveExtractor, RuleExtractor  # noqa: E402
from answershare.graph import Audit  # noqa: E402
from answershare.providers import SimProvider  # noqa: E402
from answershare.schemas import AuditRequest, Extraction, Mention  # noqa: E402
from answershare.score import score  # noqa: E402
from answershare.world import BRANDS  # noqa: E402

RUNS = 5
AUDIENCES = ["a 10-person design agency", "a remote software team"]
WEIGHTS = [None, {"Plannery": 0.85, "TaskNest": 0.4, "Kanba": 0.6, "Stride": 0.5, "Orbitly": 0.25, "Workloop": 0.3}]


def cases():
    out = []
    for i, target in enumerate(BRANDS):
        for j, aud in enumerate(AUDIENCES):
            out.append({"id": f"{target.name}-{j}", "target": target, "audience": aud, "weights": WEIGHTS[(i + j) % 2], "seed": 100 + 10 * i + j})
    return out


def norm_claim(b, a, v):
    if a in ("starting_price_usd", "founded"):
        v = str(float(v))
    return (b, a, str(v).lower())


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def evaluate(answers, truth, brands, target, extractor):
    c = Counter()
    ex_list, tr_list = [], []
    for a in answers:
        if not a.ok:
            continue
        t = truth[(a.question_id, a.provider)]
        e = extractor(a.text, a.question_id, a.provider)
        ex_list.append(e)
        tr_list.append(Extraction(question_id=a.question_id, provider=a.provider,
                                  mentions=[Mention(brand=m.brand, rank=m.rank, negative=m.negative) for m in t.mentions]))
        tm, em = {m.brand: m for m in t.mentions}, {m.brand: m for m in e.mentions}
        c["m_tp"] += len(tm.keys() & em.keys())
        c["m_fp"] += len(em.keys() - tm.keys())
        c["m_fn"] += len(tm.keys() - em.keys())
        c["neg_ok"] += sum(tm[k].negative == em[k].negative for k in tm.keys() & em.keys())
        c["order_ok"] += [m.brand for m in t.mentions if not m.negative] == [m.brand for m in e.mentions if not m.negative]
        c["answers"] += 1
        tc, ec = set(t.citations), {(x.url, x.owner) for x in e.citations}
        c["c_tp"] += len(tc & ec)
        c["c_fp"] += len(ec - tc)
        c["c_fn"] += len(tc - ec)
        ecl = {norm_claim(x.brand, x.attribute, x.stated): x.status for x in e.claims}
        for tcl in t.claims:
            k = norm_claim(tcl.brand, tcl.attribute, tcl.stated)
            want = {True: "supported", False: "contradicted", None: "unverifiable"}[tcl.true]
            got = ecl.get(k)
            c["cl_n"] += 1
            c["cl_ok"] += got == want
            c["cl_critical"] += (want == "contradicted" and got == "supported")
            c["cl_missed_contra"] += (want == "contradicted" and got != "contradicted")
    mp, mr, mf = prf(c["m_tp"], c["m_fp"], c["m_fn"])
    cp, cr, _ = prf(c["c_tp"], c["c_fp"], c["c_fn"])
    s_ex = {s.brand: s.answer_share for s in score(ex_list, brands)}
    s_tr = {s.brand: s.answer_share for s in score(tr_list, brands)}
    return {"mention_precision": mp, "mention_recall": mr, "mention_f1": mf,
            "negative_flag_acc": c["neg_ok"] / max(1, c["m_tp"]), "order_exact": c["order_ok"] / max(1, c["answers"]),
            "citation_precision": cp, "citation_recall": cr,
            "claim_accuracy": c["cl_ok"] / max(1, c["cl_n"]), "claim_critical_errors": c["cl_critical"],
            "missed_contradictions": c["cl_missed_contra"],
            "answer_share_error": abs(s_ex[target] - s_tr[target]), "answer_share": s_ex[target], "answer_share_true": s_tr[target]}


async def run_all():
    rows = []
    for case in cases():
        brands = list(BRANDS)
        target = case["target"]
        comps = [b for b in brands if b.name != target.name]
        req = AuditRequest(brand=target, competitors=comps, category="project management software",
                           audience=case["audience"], questions_per_intent=4, max_calls=200)
        for run in range(RUNS):
            prov = SimProvider(seed=case["seed"], weights=case["weights"])
            t0 = time.perf_counter()
            out = await Audit(providers={"sim": prov}).run(req, run=run)
            wall = time.perf_counter() - t0
            rep = out["report"]
            for name, ex in (("naive", NaiveExtractor([target, *comps])), ("rules", RuleExtractor([target, *comps]))):
                m = evaluate(out["answers"], out["truth"], [target, *comps], target.name, ex)
                rows.append({"case": case["id"], "run": run, "extractor": name, **m, "answers": rep.answers_ok,
                             "cost_usd_est": rep.cost_usd, "latency_ms_p50_sim": rep.latency_ms_p50,
                             "pipeline_wall_ms": wall * 1e3, "status": rep.status})
    return rows


def run_heldout(n=300, gen="heldout"):
    """Phrasing the extractor was not built against: reported, never used for tuning."""
    if gen == "heldout":
        from eval.heldout import heldout
    else:
        from eval.heldout2 import heldout2 as heldout
    from answershare.schemas import Answer
    res = {}
    for name, ex in (("naive", NaiveExtractor(BRANDS)), ("rules", RuleExtractor(BRANDS))):
        answers, truth = [], {}
        for i in range(n):
            h = heldout(5000 + i)
            answers.append(Answer(question_id=f"h{i}", provider="heldout", text=h.text))
            truth[(f"h{i}", "heldout")] = h
        m = evaluate(answers, truth, list(BRANDS), "Plannery", ex)
        res[name] = {k: round(v, 4) if isinstance(v, float) else v for k, v in m.items()
                     if k not in ("answer_share", "answer_share_true")}
    return res


def summarize(rows):
    out = {}
    keys = ["mention_precision", "mention_recall", "mention_f1", "negative_flag_acc", "order_exact", "citation_precision",
            "citation_recall", "claim_accuracy", "answer_share_error"]
    for name in ("naive", "rules"):
        rs = [r for r in rows if r["extractor"] == name]
        d = {k: round(st.mean(r[k] for r in rs), 4) for k in keys}
        d["answer_share_error_max"] = round(max(r["answer_share_error"] for r in rs), 4)
        d["claim_critical_errors"] = sum(r["claim_critical_errors"] for r in rs)
        d["missed_contradictions"] = sum(r["missed_contradictions"] for r in rs)
        d["mention_f1_min_run"] = round(min(r["mention_f1"] for r in rs), 4)
        out[name] = d
    # run-to-run spread of the target's answer share (this is answer variation, not extraction error)
    spread = []
    for case in {r["case"] for r in rows}:
        xs = [r["answer_share"] for r in rows if r["case"] == case and r["extractor"] == "rules"]
        spread.append({"case": case, "mean": round(st.mean(xs), 4), "std": round(st.pstdev(xs), 4),
                       "min": round(min(xs), 4), "max": round(max(xs), 4)})
    rr = [r for r in rows if r["extractor"] == "rules"]
    out["runs"] = {"cases": len(spread), "runs_per_case": RUNS, "answers": sum(r["answers"] for r in rr),
                   "answer_share_std_median": round(st.median(s["std"] for s in spread), 4),
                   "answer_share_std_max": round(max(s["std"] for s in spread), 4),
                   "cost_usd_est_per_audit": round(st.mean(r["cost_usd_est"] for r in rr), 5),
                   "pipeline_wall_ms_p50": round(st.median(r["pipeline_wall_ms"] for r in rr), 1)}
    out["spread"] = sorted(spread, key=lambda s: s["case"])
    return out


# metric -> (direction, tolerance) for the regression gate
GATE = {"mention_f1": ("min", 0.005), "mention_f1_min_run": ("min", 0.01), "citation_precision": ("min", 0.005),
        "citation_recall": ("min", 0.005), "claim_accuracy": ("min", 0.01), "answer_share_error": ("max", 0.005),
        "answer_share_error_max": ("max", 0.01), "claim_critical_errors": ("max", 0)}
ACCEPT = {"mention_f1": 0.95, "citation_precision": 0.95, "citation_recall": 0.95, "claim_accuracy": 0.90,
          "answer_share_error_max": 0.05, "claim_critical_errors": 0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--update", action="store_true")
    a = ap.parse_args()
    rows = asyncio.run(run_all())
    s = summarize(rows)
    s["heldout"] = run_heldout()
    s["heldout2"] = run_heldout(gen="heldout2")
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "eval.json").write_text(json.dumps({"summary": s, "rows": rows}, indent=1))
    r, n = s["rules"], s["naive"]
    md = ["| metric | naive baseline | rule extractor |", "|---|---|---|"]
    for k in ["mention_precision", "mention_recall", "mention_f1", "mention_f1_min_run", "negative_flag_acc", "order_exact",
              "citation_precision", "citation_recall", "claim_accuracy", "claim_critical_errors", "missed_contradictions",
              "answer_share_error", "answer_share_error_max"]:
        md.append(f"| {k} | {n[k]} | {r[k]} |")
    (ROOT / "results" / "eval.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))
    print(json.dumps(s["runs"], indent=1))
    md.append("\nFirst held-out set (its failures drove the v2 fixes, so it is no longer held out):\n\n| metric | naive | rules |\n|---|---|---|")
    for k in ["mention_precision", "mention_recall", "mention_f1", "negative_flag_acc", "citation_precision", "citation_recall",
              "claim_accuracy", "claim_critical_errors", "missed_contradictions"]:
        md.append(f"| {k} | {s['heldout']['naive'][k]} | {s['heldout']['rules'][k]} |")
    (ROOT / "results" / "eval.md").write_text("\n".join(md) + "\n")
    md.append("\nSecond held-out set, written after the fixes and run once (no changes made in response):\n\n"
              "| metric | naive | rules |\n|---|---|---|")
    for k in ["mention_precision", "mention_recall", "mention_f1", "negative_flag_acc", "citation_precision", "citation_recall",
              "claim_accuracy", "claim_critical_errors", "missed_contradictions"]:
        md.append(f"| {k} | {s['heldout2']['naive'][k]} | {s['heldout2']['rules'][k]} |")
    (ROOT / "results" / "eval.md").write_text("\n".join(md) + "\n")
    print("\n".join(md[-24:]))
    failures = [f"acceptance: {k} = {r[k]} (needs {'<=' if k in ('answer_share_error_max', 'claim_critical_errors') else '>='} {v})"
                for k, v in ACCEPT.items()
                if (r[k] > v if k in ("answer_share_error_max", "claim_critical_errors") else r[k] < v)]
    base_p = ROOT / "eval" / "baseline.json"
    if a.update or not base_p.exists():
        base_p.write_text(json.dumps({k: r[k] for k in GATE}, indent=1))
        print("baseline written")
    if a.check:
        base = json.loads(base_p.read_text())
        for k, (d, tol) in GATE.items():
            if d == "min" and r[k] < base[k] - tol or d == "max" and r[k] > base[k] + tol:
                failures.append(f"regression: {k} {base[k]} -> {r[k]}")
    for f in failures:
        print("FAIL", f)
    sys.exit(1 if (a.check and failures) else 0)


if __name__ == "__main__":
    main()
