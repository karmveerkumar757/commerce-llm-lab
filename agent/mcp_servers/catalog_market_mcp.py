import json
import logging
import os
import re
from typing import Annotated

import httpx
from pydantic import Field

from agent.schemas import Market, Product, Search
from mcp_servers.contracts import CommerceMCP
from agent.store import ROOT, cached

mcp = CommerceMCP("catalog-market")
ITEMS = {
    p["sku"]: Product.model_validate(p)
    for p in json.loads((ROOT / "data/catalog_200.json").read_text())
}


def words(text):
    return set(re.findall("[a-z0-9]+", text.lower())) - {"a", "an", "the", "x", "for"}


@mcp.tool()
def search_catalog(
    query: Annotated[str, Field(min_length=2, max_length=120)],
    budget_inr: Annotated[int, Field(ge=1, le=1000000)],
) -> dict:
    args = Search(query=query, budget_inr=budget_inr)
    terms = words(args.query)
    matching = [
        p
        for p in ITEMS.values()
        if p.price_inr <= budget_inr and terms and terms <= words(p.name + " " + p.sku)
    ]
    return {
        "items": [p.model_dump() for p in sorted(matching, key=lambda p: p.price_inr)]
    }


def shopping_quote(sku):
    """Fetch a fresh quote and diagnostics. Only local catalog data leaves this process."""
    item = ITEMS[Market(sku=sku).sku]
    key = os.getenv("SERPER_API_KEY")
    if not key or os.getenv("LOCAL_DEMO") == "1":
        raise ValueError("Shopping requires a key outside demo mode")
    response = httpx.post(
        "https://google.serper.dev/shopping",
        headers={"X-API-KEY": key},
        json={"q": item.name, "gl": "in", "hl": "en"},
        timeout=5,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("shopping"), list):
        raise ValueError("Malformed shopping response")
    entries = payload["shopping"]
    offers = []
    terms = words(item.name)
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("title"), str):
            continue
        if not terms <= words(entry["title"]):
            continue
        price = re.fullmatch(
            r"(?:₹|INR|Rs\.?)\s*([0-9]{1,9}|[0-9]{1,3}(?:,[0-9]{3}){1,2}|[0-9]{1,2}(?:,[0-9]{2}){1,3},[0-9]{3})(\.[0-9]{1,2})?",
            str(entry.get("price", "")).strip(),
            re.IGNORECASE,
        )
        if price:
            value = float(price[1].replace(",", "") + (price[2] or ""))
            if 0 < value < float("inf"):
                offers.append(value)
    lowest = min(offers, default=None)
    quote = dict(
        sku=sku,
        lowest_inr=lowest,
        beats_market=item.price_inr < lowest if lowest is not None else None,
        source="Serper" if offers else "unavailable",
    )
    credits = payload.get("credits")
    stats = dict(
        http_status=response.status_code,
        listings=len(entries),
        matches=len(offers),
        credits=credits if type(credits) is int else None,
    )
    return quote, stats


@mcp.tool()
def compare_market_price(sku: Annotated[str, Field(pattern=r"^IN[0-9]{4}$")]) -> dict:
    sku = Market(sku=sku).sku
    if sku not in ITEMS:
        raise ValueError("Unknown catalog SKU")
    fallback = dict(sku=sku, lowest_inr=None, beats_market=None, source="unavailable")
    if not os.getenv("SERPER_API_KEY") or os.getenv("LOCAL_DEMO") == "1":
        return fallback

    try:
        return cached("market:" + sku, 3600, lambda: shopping_quote(sku)[0])
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError) as exc:
        logging.warning("Market lookup failed: %s", type(exc).__name__)
        return fallback


if __name__ == "__main__":
    mcp.run()
