"""Offline checks for provider contracts, report integrity and policy boundaries."""

import asyncio
import json
import sqlite3

import httpx
import pytest
from pydantic import ValidationError

from agent import api, llm_router, store
from agent.graph import Mandate, build
from agent.schemas import Plan
from eval.cases import FixtureTools, scenarios
from eval.run_benchmark import economics, load_rows
from mcp_servers import catalog_market_mcp as market
from mcp_servers import logistics_rag_mcp as logistics
from mcp_servers import razorpay_mcp as payment


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "HOME", tmp_path)
    store.setup()


def test_cross_project_assets():
    folder = store.ROOT.parent / "model"
    assert folder.is_dir(), "Missing sibling model directory"
    for own, other in (
        ("agent/schemas.py", "src/schemas.py"),
        ("data/catalog_200.json", "data/catalog_200.json"),
    ):
        assert (store.ROOT / own).read_bytes() == (folder / other).read_bytes()


def test_mcp_rejects_coercion_and_extras():
    for args in (
        {"query": "mouse", "budget_inr": "700"},
        {"query": "mouse", "budget_inr": 700, "paid": True},
    ):
        with pytest.raises(ValidationError):
            asyncio.run(market.mcp.call_tool("search_catalog", args))


def test_address_retry_and_cache(monkeypatch):
    calls = []

    def get(url, timeout):
        calls.append(url)
        assert timeout == 5
        if len(calls) < 3:
            raise httpx.ReadTimeout("test")
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json=[
                {
                    "Status": "Success",
                    "PostOffice": [{"Pincode": "110001", "DeliveryStatus": "Delivery"}],
                }
            ],
        )

    monkeypatch.setattr(logistics.httpx, "get", get)
    monkeypatch.setattr(logistics.time, "sleep", lambda _: None)
    for _ in range(2):
        assert logistics.verify_pincode_delivery("110001")["serviceable"]
    assert len(calls) == 3
    with store.db() as conn:
        conn.execute("UPDATE cache SET expires=0")
    assert logistics.verify_pincode_delivery("110001")["serviceable"]
    assert len(calls) == 4


def test_serper_match_cache_and_missing_key(monkeypatch):
    calls = []

    def post(url, headers, json, timeout):
        assert url == "https://google.serper.dev/shopping"
        assert headers["X-API-KEY"] == "test-key"
        assert json["gl"] == "in" and timeout == 5
        calls.append(json)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "shopping": [
                    {"title": "Other mouse", "price": "INR 20"},
                    {"title": json["q"], "price": "INR 1,050.00"},
                    {"title": json["q"], "price": "INR 750"},
                ]
            },
        )

    monkeypatch.setattr(market.httpx, "post", post)
    monkeypatch.delenv("SERPER_API_KEY", raising=False)
    assert market.compare_market_price("IN0011")["lowest_inr"] is None
    monkeypatch.setenv("SERPER_API_KEY", "test-key")
    assert market.compare_market_price("IN0011")["lowest_inr"] == 750
    assert market.compare_market_price("IN0011")["beats_market"] is True
    assert len(calls) == 1


def test_payment_link_refund_and_pending(monkeypatch):
    calls = []
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_example")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "example")

    def post(url, auth, headers, json, timeout):
        calls.append(url)
        assert auth[0].startswith("rzp_test_") and json["amount"] == 54900
        if headers["Idempotency-Key"] == "uncertain-order":
            raise httpx.ReadTimeout("no response")
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "id": "example",
                "status": "created",
                "amount": 54900,
                "short_url": "https://rzp.io/example",
            },
        )

    monkeypatch.setattr(payment.httpx, "post", post)
    assert payment.create_payment_link(549, "example-link")["url"].endswith("/example")
    assert payment.test_refund("pay_Test", 549, "example-refund")["amount"] == 54900
    payment.test_refund("pay_Test", 549, "example-refund")
    with pytest.raises(httpx.ReadTimeout):
        payment.create_order(549, "uncertain-order")
    with pytest.raises(ValueError, match="pending"):
        payment.create_order(549, "uncertain-order")
    assert len(calls) == 3
    assert calls[0].endswith("/payment_links") and calls[1].endswith(
        "/payments/pay_Test/refund"
    )


def plan(task, mode, hint):
    return Plan(
        intent="shop",
        quantity=1,
        reason="",
        confidence=1.0,
        calls=[
            {
                "name": "search_catalog",
                "arguments": {"query": "mouse", "budget_inr": 1500},
            },
            {"name": "verify_pincode_delivery", "arguments": {"pin": "110001"}},
        ],
    ), []


def test_tampered_cart_and_policy_blocked():
    tools = FixtureTools()

    def wrong_policy(name, args):
        data = tools(name, args)
        if name == "check_store_policy":
            data["evidence"][0]["text"] = "Spend more than 10000."
        return data

    graph = build(wrong_policy, plan, path=":memory:")
    result = graph.invoke(
        {
            "task": "Buy mouse INR 1500 to 110001",
            "buyer": "user",
            "mode": "local_ft",
            "thread": "a",
        },
        {"configurable": {"thread_id": "a"}},
    )
    assert result["report"]["status"] == "failed" and "create_order" not in tools.calls
    with pytest.raises(ValidationError, match="amounts"):
        Mandate(
            id="a" * 24,
            sku="IN0011",
            name="mouse",
            pin="110001",
            quantity=2,
            unit_inr=549,
            total_inr=549,
            market={
                "sku": "IN0011",
                "lowest_inr": None,
                "beats_market": None,
                "source": "unavailable",
            },
        )


def test_wrong_item_gets_no_approval():
    tools = FixtureTools()
    graph = build(tools, plan, path=":memory:")
    out = graph.invoke(
        {
            "task": "Buy a bottle for INR 1500 to 110001",
            "buyer": "user",
            "thread": "z",
            "mode": "local_ft",
        },
        {"configurable": {"thread_id": "z"}},
    )
    assert out["report"]["status"] == "clarify"
    assert "create_order" not in tools.calls


def test_calculation_inputs_and_missing_costs(monkeypatch):
    for name in (
        "LOCAL_FIXED_INR",
        "LOCAL_VARIABLE_INR",
        "INPUT_INR_M",
        "OUTPUT_INR_M",
    ):
        monkeypatch.delenv(name, raising=False)
    assert economics([]) is None
    assert llm_router.token_charge({}) is None
    monkeypatch.setenv("INPUT_INR_M", "5")
    monkeypatch.setenv("OUTPUT_INR_M", "10")
    assert (
        llm_router.token_charge({"prompt_tokens": 100, "completion_tokens": 50})
        == 0.001
    )
    assert llm_router.token_charge({"prompt_tokens": 100}) is None
    monkeypatch.setenv("LOCAL_FIXED_INR", "20")
    monkeypatch.setenv("LOCAL_VARIABLE_INR", "0.5")
    sample = [{"mode": "paid_api", "api_inr_per_completed_checkout": 1.5}]
    assert economics(sample)["break_even_checkouts"] == 20
    assert [row["savings_inr"] for row in economics(sample)["projections"]] == [
        9980,
        99980,
    ]
    monkeypatch.setenv("LOCAL_VARIABLE_INR", "2")
    assert economics(sample)["break_even_checkouts"] is None
    monkeypatch.setenv("LOCAL_FIXED_INR", "-1")
    with pytest.raises(ValueError):
        economics(sample)


def test_reject_different_scenarios(tmp_path):
    path = tmp_path / "short.jsonl"
    path.write_text(json.dumps({"case": {}, "mode": "local_ft"}))
    with pytest.raises(ValueError):
        load_rows(path, list(scenarios()), "local_ft")


def test_tuned_discovery_and_override(monkeypatch):
    monkeypatch.setenv("FT_READY", "auto")

    def models(*args, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("GET", "http://localhost/v1/models"),
            json={"data": [{"id": "local_ft"}]},
        )

    monkeypatch.setattr(api.httpx, "get", models)
    assert api.tuned_available()
    monkeypatch.setenv("FT_READY", "0")
    assert not api.tuned_available()


def test_audit_append_only():
    store.audit("sample", "review", {"approved": False})
    with store.db() as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE events SET kind='approved'")


def test_low_confidence_fallback(monkeypatch):
    p, _ = plan("", "", "")

    def reply(task, mode, hint):
        payload = p.model_copy(
            update={"confidence": 0.30 if mode == "local_ft" else 1.0}
        )
        return payload.model_dump_json(), {"total_tokens": 20}, None

    monkeypatch.setattr(llm_router, "request", reply)
    _, attempts = llm_router.route("buy", "hybrid")
    assert [a["backend"] for a in attempts] == ["local_ft", "paid_api"]


def test_demo_no_provider_requests(monkeypatch):
    monkeypatch.setenv("LOCAL_DEMO", "1")
    monkeypatch.setenv("SIMULATE_PAYMENTS", "0")
    monkeypatch.setenv("SERPER_API_KEY", "unused")
    monkeypatch.setenv("PAID_API_KEY", "unused")
    monkeypatch.setenv("PAID_MODEL", "unused")
    monkeypatch.setenv("FT_READY", "1")
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: pytest.fail("External POST"))
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: pytest.fail("External GET"))
    status = api.dashboard()
    assert status["local_demo"] and status["simulation"]
    assert not status["market_ready"] and not status["paid_ready"]
    assert logistics.verify_pincode_delivery("110001")["source"] == "fixture"
    assert not logistics.verify_pincode_delivery("400001")["serviceable"]
    assert market.compare_market_price("IN0001")["source"] == "unavailable"
    with pytest.raises(ValueError, match="disabled"):
        payment.credentials()
    with pytest.raises(RuntimeError, match="disabled"):
        llm_router.request("test", "paid_api", "")


def test_saved_demo_evidence():
    for profile in ("native", "docker"):
        result = json.loads(
            (store.ROOT / f"evidence/local/{profile}.json").read_bytes()
        )
        assert result["local_demo"]
        for scenario, status in (("edit", "simulated"), ("cancel", "cancelled")):
            audit = result[scenario]["audit"]
            assert len({e["id"] for e in audit}) == len(audit)
            decisions = [
                e["details"]["action"] for e in audit if e["kind"] == "decision"
            ]
            assert decisions == (
                ["edit", "approve"] if scenario == "edit" else ["cancel"]
            )
            assert audit[-1]["details"]["report"]["status"] == status
