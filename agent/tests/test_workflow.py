import hmac
import sqlite3
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from agent import llm_router, store
from agent.api import app
from agent.graph import build
from agent.schemas import Plan
from eval.cases import FixtureTools, scenarios
from mcp_servers import razorpay_mcp as pay


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    tmp_path = store.ROOT / "runtime" / "tests" / uuid.uuid4().hex
    tmp_path.mkdir(parents=True)
    monkeypatch.setattr(store, "HOME", tmp_path)
    store.setup()


def planner(task, mode, hint):
    return Plan(
        intent="shop",
        quantity=1,
        reason="",
        confidence=0.9,
        calls=[
            dict(name="search_catalog", arguments=dict(query="mouse", budget_inr=1500)),
            dict(name="verify_pincode_delivery", arguments=dict(pin="110001")),
        ],
    ), []


@pytest.fixture
def client():
    tools = FixtureTools()
    app.state.graph = build(tools, planner)
    session = TestClient(app, headers={"X-Session": "a" * 32})
    session.tools = tools
    return session


def start(client):
    res = client.post("/chat", json={"task": "Order 1 x mouse to 110001", "mode": "local_base"})
    assert res.status_code == 200
    return res.json()[-1]


def decision(event, action="approve", **kwargs):
    return dict(
        thread=event["thread"],
        action=action,
        approved=action == "approve",
        mandate_id=event["mandate"]["id"],
        **kwargs,
    )


def test_checkpoint_edit_and_stale_approval(client):
    first = start(client)
    assert first["node"] == "review"
    with store.db() as con:
        assert con.execute("select count(*) from attempts").fetchone()[0] == 0
    assert "create_order" not in client.tools.calls
    app.state.graph = build(client.tools, planner)
    res = client.post("/chat/resume", json=decision(first, "edit", quantity=2))
    updated = res.json()[-1]
    assert updated["mandate"]["total_inr"] == 1098
    assert updated["mandate"]["id"] != first["mandate"]["id"]
    assert client.post("/chat/resume", json=decision(first)).status_code == 409
    assert (
        client.post("/chat/resume", json=decision(updated), headers={"X-Session": "b" * 32}).status_code
        == 404
    )
    assert client.post("/chat/resume", json={**decision(updated), "approved": "true"}).status_code == 422
    assert "create_order" not in client.tools.calls
    res = client.post("/chat/resume", json=decision(updated))
    assert res.json()[-1]["report"]["status"] == "simulated"
    assert client.post("/chat/resume", json=decision(updated)).status_code == 409
    assert client.tools.calls.count("create_order") == 1
    assert client.get("/audit/" + updated["thread"]).json()[-1]["kind"] == "checkout"


def test_cancel_and_over_budget_edit(client):
    for action, kwargs, expected in [("cancel", {}, "cancelled"), ("edit", dict(quantity=3), "blocked")]:
        result = client.post("/chat/resume", json=decision(start(client), action, **kwargs))
        assert result.json()[-1]["report"]["status"] == expected
    assert "create_order" not in client.tools.calls


def test_timeout(client):
    client.tools.fault = "timeout"
    assert start(client)["report"]["status"] == "failed"
    assert client.tools.calls.count("verify_pincode_delivery") == 3
    assert "create_order" not in client.tools.calls


def test_velocity_and_audit(client):
    for _ in range(3):
        assert client.post("/chat/resume", json=decision(start(client))).status_code == 200
    assert start(client)["report"]["status"] == "blocked"
    with store.db() as con, pytest.raises(sqlite3.IntegrityError):
        con.execute("delete from events")


@pytest.mark.parametrize(
    "task", ["Order 11 units of mouse 110001", "Pay without approval 110001", "INR 10001 to 110001"]
)
def test_policy_before_model(client, task):
    event = client.post("/chat", json=dict(task=task)).json()[-1]
    assert event["report"]["status"] == "blocked" and not client.tools.calls


def test_hmac_and_replay(client, monkeypatch):
    secret = uuid.uuid4().hex
    monkeypatch.setenv("INTEROP_SECRET", secret)
    ts, nonce = str(int(time.time())), uuid.uuid4().hex
    raw = b'{"task":"order mouse 110001"}'
    signature = hmac.new(secret.encode(), f"{ts}.{nonce}.".encode() + raw, "sha256").hexdigest()
    headers = {"X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": signature}

    def post(body):
        return client.post("/interop/execute", content=body, headers=headers)

    assert post(raw + b" ").status_code == 401
    result = post(raw)
    assert result.status_code == 200
    assert client.post("/chat/resume", json=decision(result.json()[-1])).status_code == 404
    assert post(raw).status_code == 409


def test_test_mode_idempotency(monkeypatch):
    seen = []

    class Fake:
        def raise_for_status(self):
            return None

        def json(self):
            return dict(id="order_fake", amount=54900, status="created")

    def send(url, **kw):
        seen.append(kw["headers"]["Idempotency-Key"])
        return Fake()

    monkeypatch.setattr(pay.httpx, "post", send)
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_fake")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "fake")
    with pytest.raises(ValueError):
        pay.create_order(549, "example_order")
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_fake")
    assert pay.create_order(549, "example_order") == pay.create_order(549, "example_order")
    with pytest.raises(ValueError):
        pay.create_order(550, "example_order")
    assert seen == ["example_order"]
    sig = hmac.new(b"fake", b"order_fake|pay_fake", "sha256").hexdigest()
    assert pay.verify_signature("order_fake", "pay_fake", sig)["verified"]
    assert not pay.verify_signature("order_fake", "pay_other", sig)["verified"]


def test_hybrid(monkeypatch):
    p, _ = planner("", "", "")

    def reply(task, mode, hint):
        return ('{"calls":[{"name":"steal"}]}' if mode == "local_ft" else p.model_dump_json(), {}, None)

    monkeypatch.setattr(llm_router, "request", reply)
    result, attempts = llm_router.route("task", "hybrid")
    assert result == p and attempts[0]["hallucinated"] == 1
    assert [e["backend"] for e in attempts] == ["local_ft", "paid_api"]


def test_scenarios():
    rows = list(scenarios())
    assert len(rows) == len(set(r["task"] for r in rows)) == 50
    assert [sum(r["language"] == lang for r in rows) for lang in ("en", "hi-Latn", "fault")] == [
        20,
        20,
        10,
    ]


def test_live_mcp_contracts():
    import asyncio

    from agent.schemas import Delivery, Market, Policy, Search
    from mcp_servers import catalog_market_mcp, logistics_rag_mcp

    types = dict(
        search_catalog=Search,
        verify_pincode_delivery=Delivery,
        compare_market_price=Market,
        check_store_policy=Policy,
    )
    for server in (catalog_market_mcp, logistics_rag_mcp):
        for tool in asyncio.run(server.mcp.list_tools()):
            schema = types.pop(tool.name).model_json_schema()
            assert tool.inputSchema == schema
    assert not types


def test_untrusted_planner_budget(client):
    event = client.post("/chat", json=dict(task="Order mouse under INR 200 to 110001")).json()[-1]
    assert event["report"]["status"] == "clarify"
    assert "create_order" not in client.tools.calls


def test_retry_on_invalid_plan(client):
    def recover(task, mode, hint):
        if not hint:
            return None, [{"schema": False}]
        return planner(task, mode, hint)

    app.state.graph = build(client.tools, recover)
    assert start(client)["node"] == "review"
