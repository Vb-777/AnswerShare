import time

import pytest
from fastapi.testclient import TestClient

H = {"X-API-Key": "dev-key"}

BODY = {
    "brand": {"name": "Plannery", "aliases": ["Plannery.io"], "domains": ["plannery.io"],
              "facts": {"founded": 2017, "hq": "Pune", "starting_price_usd": 6, "free_plan": True, "key_feature": "timeline view"}},
    "competitors": [{"name": n, "domains": [d]} for n, d in [("TaskNest", "tasknest.com"), ("Kanba", "kanba.app"),
                                                              ("Workloop", "workloop.io")]],
    "category": "project management software",
    "audience": "a 10-person design agency",
}


@pytest.fixture(scope="module")
def client(pg_url, tmp_path_factory):
    import os
    os.environ["ANSWERSHARE_TRACE_DIR"] = str(tmp_path_factory.mktemp("traces"))
    from answershare import api
    from answershare.db import make_session
    eng, S = make_session(pg_url)
    api.configure(S, eng)
    api.TRACE_DIR = os.environ["ANSWERSHARE_TRACE_DIR"]
    return TestClient(api.app)


def wait(client, aid, until=("complete", "needs_review", "partial", "failed")):
    for _ in range(100):
        r = client.get(f"/v1/audits/{aid}", headers=H).json()
        if r["status"] in until:
            return r
        time.sleep(0.05)
    raise AssertionError(r["status"])


def test_auth_validation_and_404(client):
    assert client.post("/v1/audits", json=BODY).status_code == 401
    assert client.post("/v1/audits", json=BODY, headers={"X-API-Key": "nope"}).status_code == 401
    bad = {**BODY, "category": ""}
    assert client.post("/v1/audits", json=bad, headers=H).status_code == 422
    assert client.post("/v1/audits", json={**BODY, "providers": ["bing"]}, headers=H).status_code == 422
    assert client.get("/v1/audits/does-not-exist", headers=H).status_code == 404


def test_audit_runs_and_is_stored(client):
    r = client.post("/v1/audits", json=BODY, headers=H)
    assert r.status_code == 202 and r.headers["Location"].startswith("/v1/audits/")
    done = wait(client, r.json()["id"])
    rep = done["report"]
    assert rep["answers_ok"] == rep["questions"] == 10
    shares = {s["brand"]: s["answer_share"] for s in rep["scores"]}
    assert abs(sum(shares.values()) - 1) < 1e-3
    assert done["trace_id"]
    html = client.get(f"/v1/audits/{done['id']}/summary", headers=H)
    assert html.status_code == 200 and "Answer share" in html.text


def test_idempotency(client):
    k = {**H, "Idempotency-Key": "abc-123"}
    a = client.post("/v1/audits", json=BODY, headers=k)
    b = client.post("/v1/audits", json=BODY, headers=k)
    assert a.status_code == 202 and b.status_code == 200 and a.json()["id"] == b.json()["id"]
    c = client.post("/v1/audits", json={**BODY, "audience": "a law firm"}, headers=k)
    assert c.status_code == 409


def test_contradicted_claims_become_review_items_and_release_the_audit(client):
    r = client.post("/v1/audits", json={**BODY, "questions_per_intent": 4}, headers=H)
    done = wait(client, r.json()["id"])
    assert done["status"] == "needs_review", done["report"]["review_reasons"]
    claims = [x for x in done["reviews"] if x["kind"] == "claim"]
    assert claims and all(c["payload"]["status"] == "contradicted" for c in claims)
    for item in done["reviews"]:
        d = client.post(f"/v1/reviews/{item['id']}/decision", json={"decision": "approve", "note": "checked"}, headers=H)
        assert d.status_code == 200
    assert client.post(f"/v1/reviews/{done['reviews'][0]['id']}/decision", json={"decision": "reject"}, headers=H).status_code == 409
    assert client.get(f"/v1/audits/{done['id']}", headers=H).json()["status"] == "released"


def test_health_and_readiness(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").status_code == 200


def test_readiness_fails_when_db_is_down(client):
    from sqlalchemy import create_engine

    from answershare import api
    good = api._engine
    api._engine = create_engine("postgresql+psycopg://nobody@127.0.0.1:1/none", connect_args={"connect_timeout": 1})
    try:
        assert client.get("/readyz").status_code == 503
    finally:
        api._engine = good
