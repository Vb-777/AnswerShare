"""REST API.

POST /v1/audits                   start an audit (202). Idempotent on the Idempotency-Key header.
GET  /v1/audits/{id}              status, report, review items
GET  /v1/audits/{id}/summary      one-page HTML summary
GET  /v1/reviews?status=pending   human review queue
POST /v1/reviews/{id}/decision    approve or reject one item; the audit is released when all are decided
GET  /healthz                     process is up
GET  /readyz                      database reachable (503 if not)

All /v1 routes need the X-API-Key header (env ANSWERSHARE_API_KEY).
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
from datetime import datetime, timezone
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from .db import AnswerRow, AuditRow, ReviewRow, make_session
from .graph import Audit
from .schemas import AuditRequest
from .tracing import Tracer

app = FastAPI(title="AnswerShare", version="0.1.0")
_engine, Session = make_session()
_audit_factory = lambda trace: Audit(tracer=trace)  # noqa: E731 - replaced in tests
TRACE_DIR = os.environ.get("ANSWERSHARE_TRACE_DIR", "traces")


def configure(session_factory, engine=None, audit_factory=None):
    """Test hook: point the API at another database or a stubbed audit."""
    global Session, _engine, _audit_factory
    Session = session_factory
    _engine = engine or _engine
    if audit_factory:
        _audit_factory = audit_factory


def require_key(x_api_key: str | None = Header(default=None)):
    expected = os.environ.get("ANSWERSHARE_API_KEY", "dev-key")
    if not x_api_key or not hmac.compare_digest(x_api_key, expected):
        raise HTTPException(401, "missing or invalid X-API-Key")


def _hash(req: AuditRequest) -> str:
    return hashlib.sha256(json.dumps(req.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()


def _view(a: AuditRow) -> dict:
    return {"id": a.id, "status": a.status, "created_at": a.created_at.isoformat(), "trace_id": a.trace_id,
            "error": a.error, "report": a.report,
            "reviews": [{"id": r.id, "kind": r.kind, "status": r.status, "payload": r.payload, "note": r.note} for r in a.reviews]}


async def run_audit(audit_id: str) -> None:
    with Session() as s:
        a = s.get(AuditRow, audit_id)
        req = AuditRequest.model_validate(a.request)
        a.status = "running"
        s.commit()
    tracer = Tracer(os.path.join(TRACE_DIR, f"{audit_id}.jsonl"))
    try:
        out = await _audit_factory(tracer).run(req)
        rep = out["report"]
        with Session() as s:
            a = s.get(AuditRow, audit_id)
            a.trace_id = tracer.trace_id
            for x in out.get("answers", []):
                s.add(AnswerRow(audit_id=audit_id, question_id=x.question_id, provider=x.provider, ok=x.ok, text=x.text,
                                error=x.error, attempts=x.attempts, latency_ms=x.latency_ms, input_tokens=x.input_tokens,
                                output_tokens=x.output_tokens, cost_usd=x.cost_usd))
            for c in rep.flagged_claims:
                s.add(ReviewRow(audit_id=audit_id, kind="claim", payload=c.model_dump()))
            for r in rep.review_reasons:
                if "claim" not in r:
                    s.add(ReviewRow(audit_id=audit_id, kind="partial" if "stopped" in r else "failures", payload={"reason": r}))
            a.report = rep.model_dump(mode="json")
            a.status = rep.status
            s.commit()
    except Exception as e:  # noqa: BLE001 - record the failure on the audit instead of losing it
        with Session() as s:
            a = s.get(AuditRow, audit_id)
            a.status, a.error = "failed", f"{type(e).__name__}: {e}"[:500]
            s.commit()


@app.post("/v1/audits", status_code=202, dependencies=[Depends(require_key)])
async def create_audit(req: AuditRequest, bg: BackgroundTasks, response: Response,
                       idempotency_key: str | None = Header(default=None, max_length=128)):
    h = _hash(req)
    with Session() as s:
        if idempotency_key:
            prior = s.scalar(select(AuditRow).where(AuditRow.idempotency_key == idempotency_key))
            if prior is not None:
                if prior.request_hash != h:
                    raise HTTPException(409, "Idempotency-Key was already used with a different request body")
                response.status_code = 200
                return _view(prior)
        a = AuditRow(idempotency_key=idempotency_key, request_hash=h, request=req.model_dump(mode="json"), status="queued")
        s.add(a)
        try:
            s.commit()
        except IntegrityError:               # two requests with the same new key raced: return the winner
            s.rollback()
            prior = s.scalar(select(AuditRow).where(AuditRow.idempotency_key == idempotency_key))
            if prior.request_hash != h:
                raise HTTPException(409, "Idempotency-Key was already used with a different request body") from None
            response.status_code = 200
            return _view(prior)
        response.headers["Location"] = f"/v1/audits/{a.id}"
        bg.add_task(run_audit, a.id)
        return _view(a)


@app.get("/v1/audits/{audit_id}", dependencies=[Depends(require_key)])
def get_audit(audit_id: str):
    with Session() as s:
        a = s.get(AuditRow, audit_id)
        if a is None:
            raise HTTPException(404, "audit not found")
        return _view(a)


@app.get("/v1/audits/{audit_id}/summary", response_class=HTMLResponse, dependencies=[Depends(require_key)])
def summary(audit_id: str):
    with Session() as s:
        a = s.get(AuditRow, audit_id)
        if a is None or not a.report:
            raise HTTPException(404, "no report yet")
        r = a.report
    rows = "".join(f"<tr><td>{html.escape(x['brand'])}</td><td>{x['answer_share']:.1%}</td><td>{x['mention_rate']:.0%}</td>"
                   f"<td>{x['avg_rank'] or '-'}</td><td>{x['citation_share']:.0%}</td></tr>" for x in r["scores"])
    flags = "".join(f"<li>{html.escape(c['sentence'])} <b>expected {html.escape(str(c['expected']))}</b></li>" for c in r["flagged_claims"])
    return (f"<!doctype html><meta charset=utf-8><title>AnswerShare: {html.escape(r['brand'])}</title>"
            f"<style>body{{font:15px system-ui;max-width:820px;margin:32px auto}}td,th{{padding:4px 10px;text-align:left}}</style>"
            f"<h1>{html.escape(r['brand'])}: AI answer share</h1><p>Status: {html.escape(a.status)} · {r['answers_ok']} answers · "
            f"cost ${r['cost_usd']:.4f}</p><table><tr><th>Brand</th><th>Answer share</th><th>Mentioned in</th><th>Avg rank</th>"
            f"<th>Citation share</th></tr>{rows}</table><h2>Claims that contradict the fact sheet</h2><ul>{flags or '<li>none</li>'}</ul>")


@app.get("/v1/reviews", dependencies=[Depends(require_key)])
def list_reviews(status: Literal["pending", "approved", "rejected"] = "pending", limit: int = 50):
    with Session() as s:
        rows = s.scalars(select(ReviewRow).where(ReviewRow.status == status).order_by(ReviewRow.id).limit(min(limit, 200))).all()
        return [{"id": r.id, "audit_id": r.audit_id, "kind": r.kind, "payload": r.payload, "status": r.status} for r in rows]


class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(None, max_length=1000)


@app.post("/v1/reviews/{review_id}/decision", dependencies=[Depends(require_key)])
def decide(review_id: int, d: Decision):
    with Session() as s:
        r = s.get(ReviewRow, review_id, with_for_update=True)
        if r is None:
            raise HTTPException(404, "review item not found")
        if r.status != "pending":
            raise HTTPException(409, f"already {r.status}")
        r.status = "approved" if d.decision == "approve" else "rejected"
        r.note, r.decided_at = d.note, datetime.now(timezone.utc)
        a = r.audit
        s.flush()
        pending = [x for x in a.reviews if x.status == "pending"]
        if not pending and a.status in ("needs_review", "partial"):
            a.status = "rejected" if any(x.status == "rejected" for x in a.reviews) else "released"
        s.commit()
        return {"id": r.id, "status": r.status, "audit_status": a.status}


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/readyz")
def readyz(response: Response):
    try:
        with _engine.connect() as c:
            c.execute(text("select 1"))
        return {"status": "ready"}
    except Exception as e:  # noqa: BLE001
        response.status_code = 503
        return {"status": "unavailable", "error": type(e).__name__}
