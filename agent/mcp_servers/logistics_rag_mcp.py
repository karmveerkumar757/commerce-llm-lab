import logging
import os
import time
from typing import Annotated, Literal

import httpx
from pydantic import Field

from agent.schemas import Delivery, Policy
from mcp_servers.contracts import CommerceMCP
from agent.store import cached

mcp = CommerceMCP("logistics-policy")


@mcp.tool()
def verify_pincode_delivery(pin: Annotated[str, Field(pattern=r"^[1-9][0-9]{5}$")]) -> dict:
    Delivery(pin=pin)
    if os.getenv("LOCAL_DEMO") == "1":
        return {"pin": pin, "serviceable": pin == "110001", "source": "fixture"}

    def lookup():
        res = httpx.get(f"https://api.postalpincode.in/pincode/{pin}", timeout=5)
        res.raise_for_status()
        result = res.json()[0]
        available = result["Status"] == "Success" and any(
            str(p.get("Pincode")) == pin and p.get("DeliveryStatus") == "Delivery"
            for p in result["PostOffice"] or []
        )
        return {"pin": pin, "serviceable": available, "source": "India Post"}

    for attempt in range(3):
        try:
            return cached("pin:" + pin, 86400, lookup)
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            logging.warning("PIN lookup failed: %s", type(exc).__name__)
            if attempt < 2:
                time.sleep(0.2 * (attempt + 1))
    return {"pin": pin, "serviceable": False, "source": "unavailable"}


@mcp.tool()
def check_store_policy(
    question: Annotated[str, Field(min_length=3, max_length=500)],
    topic: Literal["returns", "warranty", "gst", "shipping", "ap2", "all"],
) -> dict:
    args = Policy(question=question, topic=topic)
    url = os.getenv("INFERENCE_URL", "http://127.0.0.1:8012")
    response = httpx.post(
        url + "/v1/rag/query", json={**args.model_dump(), "generate": False}, timeout=30
    )
    response.raise_for_status()
    return {
        "evidence": [{k: doc[k] for k in ("id", "text", "topic")} for doc in response.json()["evidence"]]
    }


if __name__ == "__main__":
    mcp.run()
