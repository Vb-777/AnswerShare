import asyncio

import pytest

from answershare.graph import Audit
from answershare.providers import SimProvider
from answershare.reliability import Budget, BudgetExceeded, ProviderError, call_with_retry
from answershare.schemas import AuditRequest
from answershare.world import BRANDS


async def no_sleep(_):
    return None


def req(**kw):
    return AuditRequest(brand=BRANDS[0], competitors=BRANDS[1:], category="project management software", **kw)


def test_retries_5xx_and_429_then_succeeds():
    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise ProviderError("503", 503)
        if len(calls) == 2:
            raise ProviderError("429", 429)
        return "ok"
    out, attempts = asyncio.run(call_with_retry(flaky, attempts=3, sleep=no_sleep))
    assert out == "ok" and attempts == 3


def test_does_not_retry_400():
    calls = []

    async def bad():
        calls.append(1)
        raise ProviderError("400", 400, retryable=False)
    with pytest.raises(ProviderError):
        asyncio.run(call_with_retry(bad, attempts=3, sleep=no_sleep))
    assert len(calls) == 1


def test_timeout_is_retried():
    n = []

    async def slow():
        n.append(1)
        if len(n) < 2:
            await asyncio.sleep(5)
        return "late ok"
    out, attempts = asyncio.run(call_with_retry(slow, timeout_s=0.05, attempts=3, sleep=no_sleep))
    assert out == "late ok" and attempts == 2


def test_budget_rules():
    b = Budget(max_calls=2, max_cost_usd=1.0, deadline_s=100)
    b.charge(0.1)
    b.charge(0.1)
    with pytest.raises(BudgetExceeded, match="max_calls"):
        b.check()
    b = Budget(max_calls=10, max_cost_usd=0.05, deadline_s=100)
    b.charge(0.06)
    with pytest.raises(BudgetExceeded, match="max_cost_usd"):
        b.check()
    b = Budget(max_calls=10, max_cost_usd=1, deadline_s=0.0)
    with pytest.raises(BudgetExceeded, match="deadline"):
        b.check()


def test_call_budget_stops_run_and_marks_partial():
    r = asyncio.run(Audit(sleep=no_sleep).run(req(max_calls=4)))["report"]
    assert r.status == "partial" and r.stop_reason == "max_calls"
    assert r.answers_ok + r.answers_failed == 4
    assert any("stopped early" in x for x in r.review_reasons)


def test_unreliable_provider_goes_to_review():
    bad = SimProvider(seed=3, faults={"5xx": 0.6, "timeout": 0.2}, hang_s=5)
    a = Audit(providers={"sim": bad}, timeout_s=0.05, attempts=2, sleep=no_sleep)
    r = asyncio.run(a.run(req()))["report"]
    assert r.answers_failed > 0.2 * (r.answers_ok + r.answers_failed)
    assert r.status == "needs_review"
    assert any("provider calls failed" in x for x in r.review_reasons)


def test_all_calls_failing_ends_in_failed_not_a_crash():
    dead = SimProvider(seed=1, faults={"400": 1.0})
    r = asyncio.run(Audit(providers={"sim": dead}, sleep=no_sleep).run(req()))["report"]
    assert r.status == "failed" and r.answers_ok == 0


def test_every_provider_call_is_traced(tmp_path):
    from answershare.tracing import Tracer
    t = Tracer(tmp_path / "t.jsonl")
    asyncio.run(Audit(tracer=t, sleep=no_sleep).run(req()))
    calls = [s for s in t.spans if s["name"] == "provider_call"]
    collector = next(s for s in t.spans if s["name"] == "collector")
    assert len(calls) == 10 and all(c["parent_id"] == collector["span_id"] for c in calls)
    assert {"planner", "collector", "extractor", "reviewer", "audit"} <= {s["name"] for s in t.spans}
