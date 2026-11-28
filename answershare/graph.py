"""The audit as a LangGraph workflow.

  plan -> collect -> extract -> score -> review_gate -> END
                 \\-> (no answers at all) -> fail -> END

Agents and their handoffs:
- planner:    request -> questions (deterministic, so runs are comparable)
- collector:  questions x providers -> answers, under a budget (calls, cost, deadline), with timeouts and
              retries per call; stops early and marks the run partial when the budget is hit
- extractor:  answer -> mentions, citations, claims (rules by default, Gemini structured output optional)
- verifier:   claims -> supported / contradicted / unverifiable against the fact sheet (inside extract)
- scorer:     extractions -> answer share, citation share
- reviewer:   decides whether a human must look before the report is released
"""
from __future__ import annotations

import asyncio
import statistics
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from .extract import LLMExtractor, NaiveExtractor, RuleExtractor
from .planner import plan as make_questions
from .providers import Provider, make_provider
from .reliability import Budget, BudgetExceeded, call_with_retry
from .schemas import Answer, AuditReport, AuditRequest, Extraction, Question
from .score import score
from .tracing import Tracer

FAIL_RATE_REVIEW = 0.20
LOW_CONF_REVIEW = 0.10


class State(TypedDict, total=False):
    request: AuditRequest
    run: int
    questions: list[Question]
    answers: list[Answer]
    extractions: list[Extraction]
    report: AuditReport
    stop_reason: str | None
    truth: dict


class Audit:
    """Holds the dependencies (providers, extractor, tracer) the graph's nodes use."""

    def __init__(self, providers: dict[str, Provider] | None = None, extractor: str = "rules",
                 tracer: Tracer | None = None, timeout_s: float = 30.0, attempts: int = 3,
                 concurrency: int = 4, sleep=asyncio.sleep):
        self.providers = providers or {}
        self.extractor_kind, self.tracer = extractor, tracer or Tracer(None)
        self.timeout_s, self.attempts, self.concurrency, self.sleep = timeout_s, attempts, concurrency, sleep
        self.graph = self._build()

    # ------------------------------------------------------------------ nodes
    async def plan(self, s: State) -> State:
        with self.tracer.span("planner", brand=s["request"].brand.name) as a:
            qs = make_questions(s["request"])
            a["questions"] = len(qs)
        return {"questions": qs}

    async def collect(self, s: State) -> State:
        req, run = s["request"], s.get("run", 0)
        budget = Budget(req.max_calls, req.max_cost_usd, req.deadline_s)
        provs = {p: self.providers.get(p) or make_provider(p) for p in req.providers}
        sem = asyncio.Semaphore(self.concurrency)
        answers: list[Answer] = []
        stop: list[str] = []
        focus_for = {q.id: ([req.brand.name, req.competitors[0].name] if q.intent == "comparison" and req.competitors else None)
                     for q in s["questions"]}

        async def one(q: Question, pname: str):
            p = provs[pname]
            async with sem:
                if stop:
                    return
                try:
                    budget.check()
                except BudgetExceeded as e:
                    stop.append(str(e))
                    return
                with self.tracer.span("provider_call", provider=pname, model=p.model, question=q.id, run=run) as a:
                    try:
                        kw = {"intent": q.intent, "focus": focus_for[q.id]} if pname == "sim" else {}
                        out, attempts = await call_with_retry(lambda: p.ask(q.text, run, **kw), timeout_s=self.timeout_s,
                                                              attempts=self.attempts, sleep=self.sleep)
                        cost = p.cost(out["input_tokens"], out["output_tokens"])
                        budget.charge(cost)
                        ans = Answer(question_id=q.id, provider=pname, text=out["text"], attempts=attempts,
                                     latency_ms=out["latency_ms"], input_tokens=out["input_tokens"],
                                     output_tokens=out["output_tokens"], cost_usd=cost, grounding_urls=out["grounding_urls"])
                        a.update(attempts=attempts, cost_usd=round(cost, 6), latency_ms=round(out["latency_ms"], 1),
                                 input_tokens=out["input_tokens"], output_tokens=out["output_tokens"])
                    except Exception as e:  # noqa: BLE001 - one failed call must not sink the audit
                        budget.charge(0.0)
                        ans = Answer(question_id=q.id, provider=pname, ok=False, error=f"{type(e).__name__}: {e}"[:200],
                                     attempts=getattr(e, "attempts", 1))
                        a.update(ok=False, error=ans.error, attempts=ans.attempts)
                    answers.append(ans)

        with self.tracer.span("collector", run=run) as a:
            await asyncio.gather(*(one(q, p) for q in s["questions"] for p in req.providers))
            a.update(answers=len(answers), ok=sum(x.ok for x in answers), cost_usd=round(budget.cost_usd, 6),
                     stop_reason=stop[0] if stop else None)
        order = {(q.id, p): i for i, (q, p) in enumerate((q, p) for q in s["questions"] for p in req.providers)}
        answers.sort(key=lambda x: order[(x.question_id, x.provider)])
        truth = {}
        for pname, p in provs.items():
            if hasattr(p, "truth"):
                qtext = {q.id: q.text for q in s["questions"]}
                truth.update({(a.question_id, pname): p.truth.get((qtext[a.question_id], run)) for a in answers if a.provider == pname and a.ok})
        return {"answers": answers, "stop_reason": stop[0] if stop else None, "truth": truth}

    def _extractor(self, brands):
        return {"rules": RuleExtractor, "naive": NaiveExtractor, "llm": LLMExtractor}[self.extractor_kind](brands)

    async def extract(self, s: State) -> State:
        req = s["request"]
        ex = self._extractor([req.brand, *req.competitors])
        out = []
        with self.tracer.span("extractor", kind=self.extractor_kind) as a:
            for ans in s["answers"]:
                if ans.ok:
                    out.append(ex(ans.text, ans.question_id, ans.provider))
            a.update(extractions=len(out), claims=sum(len(e.claims) for e in out))
        return {"extractions": out}

    async def fail(self, s: State) -> State:
        req = s["request"]
        rep = AuditReport(brand=req.brand.name, status="failed", stop_reason=s.get("stop_reason") or "no_answers",
                          questions=len(s["questions"]), answers_ok=0, answers_failed=len(s["answers"]), scores=[],
                          flagged_claims=[], review_reasons=["no provider returned an answer"])
        return {"report": rep}

    async def review_gate(self, s: State) -> State:
        req = s["request"]
        with self.tracer.span("reviewer") as a:
            exs, ans = s["extractions"], s["answers"]
            brands = [req.brand, *req.competitors]
            scores = score(exs, brands)
            flagged = [c for e in exs for c in e.claims if c.brand == req.brand.name and c.status == "contradicted"]
            failed = sum(not x.ok for x in ans)
            reasons = []
            if flagged:
                reasons.append(f"{len(flagged)} claim(s) about {req.brand.name} contradict the fact sheet")
            if ans and failed / len(ans) > FAIL_RATE_REVIEW:
                reasons.append(f"{failed}/{len(ans)} provider calls failed")
            low = sum(e.low_confidence for e in exs)
            if exs and low / len(exs) > LOW_CONF_REVIEW:
                reasons.append(f"{low} extraction(s) fell back to rules")
            if s.get("stop_reason"):
                status = "partial"
                reasons.append(f"stopped early: {s['stop_reason']}")
            else:
                status = "needs_review" if reasons else "complete"
            lats = [x.latency_ms for x in ans if x.ok]
            rep = AuditReport(brand=req.brand.name, status=status, stop_reason=s.get("stop_reason"),
                              questions=len(s["questions"]), answers_ok=len(ans) - failed, answers_failed=failed,
                              scores=scores, flagged_claims=flagged, review_reasons=reasons,
                              cost_usd=round(sum(x.cost_usd for x in ans), 6),
                              latency_ms_p50=round(statistics.median(lats), 1) if lats else 0.0,
                              latency_ms_p95=round(sorted(lats)[int(0.95 * (len(lats) - 1))], 1) if lats else 0.0)
            a.update(status=status, reasons=len(reasons))
        return {"report": rep}

    # ------------------------------------------------------------------ wiring
    def _build(self):
        g = StateGraph(State)
        g.add_node("plan", self.plan)
        g.add_node("collect", self.collect)
        g.add_node("extract", self.extract)
        g.add_node("review_gate", self.review_gate)
        g.add_node("fail", self.fail)
        g.add_edge(START, "plan")
        g.add_edge("plan", "collect")
        g.add_conditional_edges("collect", lambda s: "extract" if any(a.ok for a in s["answers"]) else "fail",
                                {"extract": "extract", "fail": "fail"})
        g.add_edge("extract", "review_gate")
        g.add_edge("review_gate", END)
        g.add_edge("fail", END)
        return g.compile()

    async def run(self, req: AuditRequest, run: int = 0) -> dict[str, Any]:
        with self.tracer.span("audit", brand=req.brand.name, run=run, providers=",".join(req.providers)):
            return await self.graph.ainvoke({"request": req, "run": run})
