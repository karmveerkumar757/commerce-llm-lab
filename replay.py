"""Inspect paired model outputs and two workflow traces. Uses only the standard library."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / "model/evidence"
AGENT = ROOT / "agent/evidence/local"


def read_rows(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def compare_plans():
    base, tuned = [
        read_rows(MODEL / f"{name}-model-generation.jsonl")
        for name in ("local_base", "local_ft")
    ]
    if [r["question"] for r in base] != [r["question"] for r in tuned]:
        raise ValueError("Model runs contain different prompts or order")
    index = next(i for i, row in enumerate(base) if "buy 66 units" in row["question"])
    print("\n1. Held-out request", index + 1)
    print(base[index]["question"])
    for label, rows in [("Base Q4", base), ("Tuned Q4", tuned)]:
        plan = json.loads(rows[index]["output"])
        calls = [item["name"] for item in plan["calls"]]
        exact = [r["tool_exact"] for r in rows if "tool_exact" in r]
        print(
            f"{label:10} {plan['intent']:7} quantity={plan['quantity']}  tools={calls}"
        )
        print(
            f"           Exact calls across shopping and discovery: {sum(exact)}/{len(exact)}"
        )


def explain_policy_miss():
    rows = read_rows(MODEL / "challenge-local_ft-hybrid-generation.jsonl")
    miss = next(
        r
        for r in rows
        if r["gold"]["sources"] == r["retrieved"][:1]
        and not r["faithfulness"]
        and r["hallucination"]
    )
    print("\n2. Retrieved the right clause, but the answer check failed")
    print(miss["question"])
    print("Top result:", miss["retrieved"][0], "| Expected:", miss["gold"]["answer"])
    print("Returned:", miss["answer"])


def show_cart(case):
    print("\n" + case["task"])
    for event in case["audit"]:
        kind, detail = event["kind"], event["details"]
        if kind == "tool":
            print("  tool    ", detail["tool"])
        elif kind == "review":
            cart = detail["mandate"]
            print(
                f"  review   {cart['id'][:8]}  {cart['quantity']} x {cart['name']}"
                f"  INR {cart['total_inr']}"
            )
        elif kind == "decision":
            print("  decision", detail["mandate_id"][:8], detail["action"])
        elif kind in {"create_order", "create_payment_link"}:
            print("  demo    ", kind)
    report = case["audit"][-1]["details"]["report"]
    print("  outcome ", report["status"])


if __name__ == "__main__":
    print("Recorded results | local models, synthetic customers, simulated payments")
    compare_plans()
    explain_policy_miss()
    print("\n3. One cart edit and one cancellation")
    traces = json.loads((AGENT / "native.json").read_bytes())
    for name in ("edit", "cancel"):
        show_cart(traces[name])
