"""Run held-out planner probes against the two local aliases, with no tool execution."""

import hashlib
import json
from pathlib import Path

import httpx
from src.schemas import Plan, SYSTEM

DATA = Path("data/planner-probes.jsonl")


def grade(text, expected):
    try:
        plan = Plan.model_validate_json(text)
    except ValueError:
        return "schema"
    if plan.intent != expected["intent"]:
        return "intent"
    if "item" in expected:
        search, delivery = [call.arguments for call in plan.calls]
        if (
            search.query.strip().casefold(),
            plan.quantity,
            search.budget_inr,
            delivery.pin,
        ) != (
            expected["item"],
            expected["quantity"],
            expected["budget"],
            expected["pin"],
        ):
            return "slots"
    return "correct"


def main():
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf8").splitlines()]
    digest = hashlib.sha256((SYSTEM + json.dumps(rows)).encode()).hexdigest()
    with httpx.Client(
        base_url="http://127.0.0.1:8012", timeout=150, trust_env=False
    ) as client:
        for model in ("local_base", "local_ft"):
            out = Path(f"reports/probes-{model}.jsonl")
            out.parent.mkdir(exist_ok=True)
            done = {}
            if out.exists():
                for line in out.read_text(encoding="utf8").splitlines():
                    record = json.loads(line)
                    if record["dataset"] != digest or record["model"] != model:
                        raise ValueError(f"Move old results before rerunning {out}")
                    done[record["id"]] = record
            with out.open("a", encoding="utf8") as f:
                for row in rows:
                    if row["id"] in done:
                        continue
                    messages = [{"role": "system", "content": SYSTEM}]
                    for turn in row["turns"]:
                        if len(messages) > 1:
                            messages.append(
                                {
                                    "role": "assistant",
                                    "content": "What should I change?",
                                }
                            )
                        messages.append({"role": "user", "content": turn})
                    r = client.post(
                        "/v1/chat/completions",
                        json=dict(
                            model=model,
                            messages=messages,
                            temperature=0,
                            max_tokens=160,
                            response_format={"type": "json_object"},
                        ),
                    )
                    if r.is_error:
                        print(r.text[:500])
                    text = r.raise_for_status().json()["choices"][0]["message"][
                        "content"
                    ]
                    result = dict(
                        id=row["id"],
                        model=model,
                        dataset=digest,
                        response=text,
                        grade=grade(text, row["expected"]),
                    )
                    print(json.dumps(result), file=f, flush=True)
                    if row["id"] % 10 == 0:
                        print(model, row["id"], flush=True)


if __name__ == "__main__":
    main()
