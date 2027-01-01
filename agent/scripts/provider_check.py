"""Explicit opt-in sandbox checks. Never send payment links or submit a payment."""

import argparse
import json
import os
from pathlib import Path

from agent.store import setup
from mcp_servers import catalog_market_mcp as market
from mcp_servers import razorpay_mcp as pay


def check(provider, run_id):
    if os.getenv("LOCAL_DEMO") == "1":
        raise ValueError("Use a separate test environment outside LOCAL_DEMO")
    setup()
    if provider == "serper":
        if not os.getenv("SERPER_API_KEY"):
            raise ValueError("Missing SERPER_API_KEY")
        offer = market.compare_market_price(next(iter(market.ITEMS)))
        if offer["source"] != "Serper" or not (offer["lowest_inr"] or 0) > 0:
            raise ValueError(
                "No confirmed matching offer. Check provider availability and catalog match"
            )
        return {
            "provider": provider,
            "matched": True,
            "sku": offer["sku"],
            "price_inr": offer["lowest_inr"],
        }
    if provider != "razorpay":
        raise ValueError("Unknown provider")
    pay.credentials()
    import re

    if not re.fullmatch("[a-zA-Z0-9_-]{4,24}", run_id):
        raise ValueError("Provide a stable 4-24 character test run ID")
    order = pay.create_order(1, "check_order_" + run_id)
    link = pay.create_payment_link(1, "check_link_" + run_id)
    if not (
        order["id"].startswith("order_")
        and link["id"].startswith("plink_")
        and order["amount"] == link["amount"] == 100
        and order["status"] == link["status"] == "created"
        and (link["url"] or "").startswith("https://")
    ):
        raise ValueError("Unexpected test objects. Reconcile before another attempt")
    return {
        "provider": provider,
        "test_mode": True,
        "amount_paise": 100,
        "order_created": True,
        "link_created": True,
        "payment_attempted": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=["serper", "razorpay"], required=True)
    parser.add_argument("--run-id", default="")
    parser.add_argument("--allow-network", action="store_true")
    args = parser.parse_args()
    if not args.allow_network:
        parser.error("Requires explicit --allow-network for a provider check")
    result = check(args.provider, args.run_id)
    folder = Path("reports")
    folder.mkdir(exist_ok=True)
    (folder / (args.provider + ".json")).write_text(json.dumps(result, indent=2))
    print(result)


if __name__ == "__main__":
    main()
