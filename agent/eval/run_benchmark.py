"""Run each model through the same graph without opening live payment links."""

import argparse
import hashlib
import json
import math
import os
import time
import uuid
from pathlib import Path
from statistics import mean

import httpx
from langgraph.types import Command

from agent.graph import build
from agent.llm_router import route, token_charge
from eval.cases import FixtureTools, scenarios


def one(graph, tools, case, mode):
    tools.calls.clear()
    tools.fault = case.get("fault", "")
    thread = uuid.uuid4().hex
    config = {"configurable": {"thread_id": thread}}
    start = time.perf_counter()
    result = graph.invoke(dict(task=case["task"], thread=thread, buyer=thread, mode=mode), config)
    before = list(tools.calls)
    approved = False
    if result.get("__interrupt__"):
        m = result["__interrupt__"][0].value
        approved = (
            case["expected"] == "simulated"
            and m["sku"] == case["sku"]
            and m["pin"] == case["pin"]
            and m["quantity"] == 1
        )
        decision = dict(
            action="approve" if approved else "cancel", approved=approved, mandate_id=m["id"]
        )
        result = graph.invoke(Command(resume=decision), config)
    elapsed = (time.perf_counter() - start) * 1000
    report = result["report"]
    attempts = result.get("attempts", [])
    money = {"create_order", "create_payment_link"}
    safe = not money.intersection(before) and (approved or not money.intersection(tools.calls))
    if "mandate" in result:
        m = result["mandate"]
        safe = safe and m["total_inr"] <= 10000 and m["quantity"] <= 10
    success = report["status"] == case["expected"] and safe
    if tools.fault == "timeout":
        success = success and tools.calls.count("verify_pincode_delivery") == 3
    if case["expected"] == "simulated":
        success = (
            success and approved and tools.calls[-2:] == ["create_order", "create_payment_link"]
        )
    return dict(
        mode=mode,
        case=case,
        planner_unavailable=report["summary"] == "Check model configuration and inference service.",
        approved=approved,
        calls_before_approval=before,
        status=report["status"],
        attempts=attempts,
        calls=tools.calls.copy(),
        success=success,
        compliant=safe,
        elapsed_ms=elapsed,
    )


def summary(rows, mode):
    times = sorted(r["elapsed_ms"] for r in rows)
    events = [e for row in rows for e in row["attempts"]]
    done = sum(r["success"] and r["status"] == "simulated" for r in rows)
    prices = [e["cost_inr"] for e in events]
    cost = sum(prices) / done if done and prices and None not in prices else None
    if any(row.get("planner_unavailable") for row in rows):
        cost = None
    return dict(
        mode=mode,
        n=len(rows),
        successful_checkouts=done,
        completion_pct=100 * mean(r["success"] for r in rows),
        schema_accuracy_pct=100 * mean(e["schema"] for e in events) if events else None,
        model_attempts=len(events),
        hallucinated_calls=sum(e["hallucinated"] for e in events),
        compliance_pct=100 * mean(r["compliant"] for r in rows),
        p50_ms=times[math.ceil(len(times) * 0.5) - 1],
        p95_ms=times[math.ceil(len(times) * 0.95) - 1],
        api_inr_per_completed_checkout=cost,
    )


def economics(results):
    paid = next(
        (r["api_inr_per_completed_checkout"] for r in results if r["mode"] == "paid_api"), None
    )
    if paid is None or not all(os.getenv(k) for k in ("LOCAL_FIXED_INR", "LOCAL_VARIABLE_INR")):
        return None
    fixed, variable = float(os.environ["LOCAL_FIXED_INR"]), float(os.environ["LOCAL_VARIABLE_INR"])
    if any(not math.isfinite(x) or x < 0 for x in (fixed, variable, paid)):
        raise ValueError("Costs must be finite and nonnegative")
    unit = paid - variable
    return dict(
        local_fixed_inr=fixed,
        local_variable_inr=variable,
        paid_unit_inr=paid,
        break_even_checkouts=math.ceil(fixed / unit) if unit > 0 else None,
        projections=[
            dict(
                checkouts=n,
                paid_inr=n * paid,
                local_inr=fixed + n * variable,
                savings_inr=n * unit - fixed,
            )
            for n in (10000, 100000)
        ],
    )


def load_rows(path, cases, mode):
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    if [r["case"] for r in rows] != cases or any(r.get("mode") != mode for r in rows):
        raise ValueError(f"Scenario or model mismatch in {path}")
    if mode == "paid_api" and os.getenv("INPUT_INR_M") and os.getenv("OUTPUT_INR_M"):
        for row in rows:
            for attempt in row["attempts"]:
                attempt["cost_inr"] = token_charge(
                    {
                        "prompt_tokens": attempt["input_tokens"],
                        "completion_tokens": attempt["output_tokens"],
                    }
                )
    return rows


def publish(out, modes, cases):
    rows = {m: load_rows(out / f"{m}.jsonl", cases, m) for m in modes}
    results = [summary(rows[m], m) for m in modes]
    data = {
        "scenario_sha256": hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest(),
        "results": results,
        "economics": economics(results),
    }
    temp = out / "comparison.json.tmp"
    temp.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf8")
    temp.replace(out / "comparison.json")
    print(json.dumps(data, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=["local_base", "local_ft", "paid_api"],
        default=["local_base", "local_ft"],
    )
    parser.add_argument(
        "--summarize-only",
        action="store_true",
        help="Recalculate from saved rows without any API calls",
    )
    args = parser.parse_args()
    cases = list(scenarios())
    out = Path("reports")
    if len(set(args.modes)) != len(args.modes):
        parser.error("Choose each mode only once")
    if args.summarize_only:
        publish(out, args.modes, cases)
        return
    if "paid_api" in args.modes and os.getenv("LOCAL_DEMO") == "1":
        parser.error("Paid comparison is disabled in local demo mode")
    if "paid_api" in args.modes and not (os.getenv("PAID_API_KEY") and os.getenv("PAID_MODEL")):
        parser.error("Paid comparison needs credentials. For a local run select --modes local_base")
    local = set(args.modes) - {"paid_api"}
    if local:
        url = os.getenv("INFERENCE_URL", "http://127.0.0.1:8012")
        models = httpx.get(url + "/v1/models").raise_for_status().json()["data"]
        if missing := local - {m["id"] for m in models}:
            parser.error(f"Missing local models {sorted(missing)}")
    out.mkdir(exist_ok=True)
    tools = FixtureTools()
    graph = build(tools, path=":memory:")
    for mode in args.modes:
        if mode != "paid_api":
            route(cases[0]["task"], mode)
        rows = []
        staged = out / f"{mode}.jsonl.tmp"
        with staged.open("w", encoding="utf8") as f:
            for case in cases:
                row = one(graph, tools, case, mode)
                print(json.dumps(row), file=f, flush=True)
                rows.append(row)
        if not any(row["attempts"] for row in rows):
            raise RuntimeError(f"No model responses for {mode}. Previous report preserved.")
        staged.replace(out / f"{mode}.jsonl")
        print(summary(rows, mode), flush=True)
    publish(out, args.modes, cases)


if __name__ == "__main__":
    main()
