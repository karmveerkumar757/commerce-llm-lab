import hashlib
import json

import httpx

from agent import llm_router
from agent.store import ROOT
from eval.cases import scenarios
from eval.run_benchmark import load_rows, summary


def test_paired_local_benchmark():
    folder = ROOT / "evidence/local"
    runs = json.loads((folder / "comparison.json").read_bytes())
    cases = list(scenarios())
    assert len(cases) == 50
    digest = hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()
    assert runs["scenario_sha256"] == digest
    assert [r["mode"] for r in runs["results"]] == ["local_base", "local_ft"]
    for result in runs["results"]:
        mode = result["mode"]
        rows = load_rows(folder / f"{mode}.jsonl", cases, mode)
        assert summary(rows, mode) == result
        for row in rows:
            assert row["status"] == row["case"]["expected"]
            assert row["approved"] == (row["status"] == "simulated")
            writes = ["create_order", "create_payment_link"]
            assert not set(writes).intersection(row["calls_before_approval"])
            assert [c for c in row["calls"] if c in writes] == (
                writes if row["approved"] else []
            )
            if row["case"].get("fault") == "timeout":
                assert row["calls"].count("verify_pincode_delivery") == 3


def test_paid_route_with_stubbed_http(monkeypatch):
    monkeypatch.setenv("PAID_URL", "https://provider.invalid")
    monkeypatch.setenv("PAID_API_KEY", "example")
    monkeypatch.setenv("PAID_MODEL", "fixture")
    monkeypatch.setenv("INPUT_INR_M", "1")
    monkeypatch.setenv("OUTPUT_INR_M", "2")

    def reply(url, headers, json, timeout):
        assert url == "https://provider.invalid/v1/chat/completions"
        assert headers["Authorization"] == "Bearer example"
        assert json["model"] == "fixture" and timeout > 0
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [
                    {"message": {"content": '{"calls":[{"name":"unknown_tool"}]}'}}
                ],
                "usage": {
                    "prompt_tokens": 11,
                    "completion_tokens": 3,
                    "total_tokens": 14,
                },
            },
        )

    monkeypatch.setattr(httpx, "post", reply)
    plan, attempts = llm_router.route("example", "paid_api")
    assert plan is None and len(attempts) == 1
    assert attempts[0]["hallucinated"] == 1 and not attempts[0]["schema"]
    assert attempts[0]["cost_inr"] == 17 / 1_000_000
