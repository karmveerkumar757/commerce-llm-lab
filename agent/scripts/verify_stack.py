"""Exercise both loopback APIs. Only run against the isolated LOCAL_DEMO profile."""

import argparse
import json
import secrets
from pathlib import Path

import httpx


def check_inference(client):
    models = sorted(
        m["id"] for m in client.get("/v1/models").raise_for_status().json()["data"]
    )
    assert {"local_ft", "local_base", "ft_q8", "ft_fp16"} <= set(models)
    body = {
        "messages": [{"role": "user", "content": "What is the cart limit?"}],
        "max_tokens": 32,
    }
    usage = {}
    for path in ("/v1/chat", "/v1/chat/completions", "/v1/chat/stream"):
        res = client.post(path, json=body).raise_for_status()
        if path.endswith("/stream"):
            assert "text/event-stream" in res.headers["content-type"]
            chunks = [
                line[6:] for line in res.iter_lines() if line.startswith("data: ")
            ]
            assert chunks[-1] == "[DONE]"
            parts = [json.loads(s) for s in chunks[:-1]]
            assert any(c["delta"].get("content") for p in parts for c in p["choices"])
            usage[path] = next(p["usage"] for p in parts if p.get("usage"))
        else:
            data = res.json()
            assert data["choices"][0]["message"]["content"]
            usage[path] = data["usage"]
        assert usage[path]["total_tokens"] > 0
    qa = (
        client.post("/v1/rag/query", json={"question": "cart cap", "topic": "ap2"})
        .raise_for_status()
        .json()
    )
    assert any(d["id"] == "ap2-1" for d in qa["evidence"])
    assert (qa["sources"] == [] and qa["answer"] == "Not covered in policy") or any(
        qa["sources"] == [d["id"]] and qa["answer"] == d["text"] for d in qa["evidence"]
    )
    return {"models": models, "usage": usage, "policy": qa}


def checkout(client, task, edit):
    body = {"task": task, "mode": "local_ft"}
    if edit:
        res = client.post("/chat/stream", json=body).raise_for_status()
        assert "text/event-stream" in res.headers["content-type"]
        events = [json.loads(s[6:]) for s in res.iter_lines() if s.startswith("data: ")]
    else:
        events = client.post("/chat", json=body).raise_for_status().json()
    review = events[-1]
    assert review["node"] == "review", review
    thread = review["thread"]
    request = {"thread": thread, "mandate_id": review["mandate"]["id"]}
    audit = "/audit/" + thread
    assert (
        client.get(audit, headers={"X-Session": secrets.token_hex(24)}).status_code
        == 404
    )
    if edit:
        decision = dict(request, action="edit", approved=False, quantity=2)
        updated = (
            client.post("/chat/resume", json=decision).raise_for_status().json()[-1]
        )
        assert updated["node"] == "review" and updated["mandate"]["quantity"] == 2
        assert updated["mandate"]["id"] != request["mandate_id"]
        stale = dict(request, action="approve", approved=True)
        assert client.post("/chat/resume", json=stale).status_code == 409
        request.update(
            mandate_id=updated["mandate"]["id"], action="approve", approved=True
        )
    else:
        request.update(action="cancel", approved=False)
    before = client.get(audit).raise_for_status().json()
    assert {e["details"]["tool"] for e in before if e["kind"] == "tool"} == {
        "search_catalog",
        "verify_pincode_delivery",
        "compare_market_price",
        "check_store_policy",
    }
    payments = ["create_order", "create_payment_link"]
    assert not any(e["kind"] in payments for e in before)
    last = client.post("/chat/resume", json=request).raise_for_status().json()[-1]
    assert client.post("/chat/resume", json=request).status_code == 409
    report = last["report"]
    assert report["status"] == ("simulated" if edit else "cancelled")
    assert thread in last["markdown"] and report["thread"] == thread
    trace = client.get(audit).raise_for_status().json()
    assert trace[: len(before)] == before and trace[len(before)]["kind"] == "decision"
    assert [e["kind"] for e in trace if e["kind"] in payments] == (
        payments if edit else []
    )
    if edit:
        cart = report["mandate"]
        assert cart["id"] == request["mandate_id"]
        assert cart["total_inr"] == cart["unit_inr"] * 2 <= 1500
        assert report["payment"]["order_id"].startswith("sim_")
    else:
        assert report["payment"] is None
    print(report["status"], thread, flush=True)
    return {"task": task, "audit": trace}


def verify(docker=False):
    port = 8112 if docker else 8012
    with (
        httpx.Client(
            base_url=f"http://127.0.0.1:{port}", timeout=120, trust_env=False
        ) as model,
        httpx.Client(
            base_url=f"http://127.0.0.1:{port + 1}",
            timeout=120,
            trust_env=False,
            headers={"X-Session": secrets.token_hex(24)},
        ) as app,
    ):
        profile = app.get("/dashboard").raise_for_status().json()
        if not (profile.get("local_demo") and profile.get("simulation")):
            raise RuntimeError("Start the commerce service with LOCAL_DEMO=1 first")
        assert (
            profile["ft_ready"]
            and not profile["market_ready"]
            and not profile["paid_ready"]
        )
        assert (
            app.get("/.well-known/agent-commerce.json").json()["execute"]
            == "/interop/execute"
        )
        assert app.post("/interop/execute", json={}).is_error
        assert (
            app.post("/chat", json={"task": "check", "mode": "paid_api"}).status_code
            == 403
        )
        return {
            "local_demo": True,
            "port": port,
            "inference": check_inference(model),
            "edit": checkout(app, "Order 1 x mouse under INR 1500 to PIN 110001", True),
            "cancel": checkout(
                app, "Mujhe 1 x earbuds INR 1699 tak 110001 pe order kar do", False
            ),
        }


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run verification without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--docker", action="store_true")
    args = parser.parse_args()
    result = verify(args.docker)
    dest = Path("reports") / ("docker.json" if args.docker else "native.json")
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(result, indent=2), encoding="utf8")
    print("Verified", dest)
