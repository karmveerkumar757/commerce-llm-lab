import json
import math
import os
from typing import Literal

import httpx

from agent.schemas import SYSTEM, Plan
from agent.store import ROOT

Mode = Literal["local_ft", "local_base", "paid_api", "hybrid"]


def skills():
    names = ["shopping_planner", "ap2_policy_guardrails", "hitl_checkout_protocol"]
    return "\n".join(
        (ROOT / "skills" / (name + ".md")).read_text(encoding="utf8") for name in names
    )


def token_charge(usage):
    if not all(os.getenv(k) for k in ("INPUT_INR_M", "OUTPUT_INR_M")):
        return None
    input_rate = float(os.environ["INPUT_INR_M"])
    output_rate = float(os.environ["OUTPUT_INR_M"])
    if any(not math.isfinite(v) or v < 0 for v in (input_rate, output_rate)):
        raise ValueError("Token prices must be finite and nonnegative")
    counts = [usage.get("prompt_tokens"), usage.get("completion_tokens")]
    if any(type(n) is not int or n < 0 for n in counts):
        return None
    return (counts[0] * input_rate + counts[1] * output_rate) / 1e6


def request(task, mode, hint):
    cloud = mode == "paid_api"
    url = os.getenv("INFERENCE_URL", "http://127.0.0.1:8012")
    headers = {}
    model = mode
    if cloud:
        if os.getenv("LOCAL_DEMO") == "1":
            raise RuntimeError("Paid backend disabled in local demo")
        if not os.getenv("PAID_API_KEY") or not os.getenv("PAID_MODEL"):
            raise RuntimeError("Paid API not configured")
        url = os.getenv("PAID_URL", "https://api.openai.com")
        headers["Authorization"] = "Bearer " + os.environ["PAID_API_KEY"]
        model = os.environ["PAID_MODEL"]
    messages = [
        dict(role="system", content=SYSTEM + "\n" + skills()),
        dict(role="user", content=task),
    ]
    if hint:
        messages.append(dict(role="user", content=hint))
    body = dict(
        messages=messages,
        model=model,
        temperature=0,
        max_tokens=384,
        response_format={"type": "json_object"},
    )
    resp = httpx.post(url + "/v1/chat/completions", headers=headers, json=body, timeout=120)
    resp.raise_for_status()
    data = resp.json()
    usage = data.get("usage") or {}
    cost = token_charge(usage) if cloud else 0.0
    return data["choices"][0]["message"]["content"], usage, cost


def route(task, mode, hint=""):
    attempts = []
    for backend in ["local_ft", "paid_api"] if mode == "hybrid" else [mode]:
        raw, usage, cost = request(task, backend, hint)
        event = dict(
            backend=backend,
            tokens=usage.get("total_tokens"),
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            cost_inr=cost,
            schema=False,
            hallucinated=0,
        )
        attempts.append(event)
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and isinstance(obj.get("calls"), list):
                names = {
                    "search_catalog",
                    "verify_pincode_delivery",
                    "check_store_policy",
                    "compare_market_price",
                }
                event["hallucinated"] = sum(
                    isinstance(c, dict) and c.get("name") not in names for c in obj["calls"]
                )
            plan = Plan.model_validate(obj)
        except (ValueError, TypeError):
            continue
        event["schema"] = True
        if mode == "hybrid" and backend == "local_ft" and plan.confidence < 0.75:
            continue
        return plan, attempts
    return None, attempts
