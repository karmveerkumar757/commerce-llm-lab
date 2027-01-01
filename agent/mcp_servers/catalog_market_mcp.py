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
    p["sku"]: Product.model_validate(p) for p in json.loads((ROOT / "data/catalog_200.json").read_text())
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
    return {"items": [p.model_dump() for p in sorted(matching, key=lambda p: p.price_inr)]}


@mcp.tool()
def compare_market_price(sku: Annotated[str, Field(pattern=r"^IN[0-9]{4}$")]) -> dict:
    item = ITEMS[Market(sku=sku).sku]
    key = os.getenv("SERPER_API_KEY")
    fallback = dict(sku=sku, lowest_inr=None, beats_market=None, source="unavailable")
    if not key or os.getenv("LOCAL_DEMO") == "1":
        return fallback

    def lookup():
        resp = httpx.post(
            "https://google.serper.dev/shopping",
            headers={"X-API-KEY": key},
            json={"q": item.name, "gl": "in", "hl": "en"},
            timeout=5,
        )
        resp.raise_for_status()
        offers = []
        for entry in resp.json()["shopping"]:
            price = re.fullmatch(
                r"(?:₹|INR|Rs\.?)\s*([\d,]+(?:\.\d+)?)", str(entry.get("price", "")).strip()
            )
            if price and words(item.name) <= words(entry.get("title", "")):
                offers.append(float(price[1].replace(",", "")))
        if not offers:
            return fallback
        return dict(
            sku=sku, lowest_inr=min(offers), beats_market=item.price_inr < min(offers), source="Serper"
        )

    try:
        return cached("market:" + sku, 3600, lookup)
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError) as exc:
        logging.warning("Market lookup failed: %s", type(exc).__name__)
        return fallback


if __name__ == "__main__":
    mcp.run()
