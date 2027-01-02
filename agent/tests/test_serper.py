import json

import httpx
import pytest

from agent import store
from scripts import provider_check
from mcp_servers import catalog_market_mcp as market


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "HOME", tmp_path)
    monkeypatch.setenv("LOCAL_DEMO", "0")
    monkeypatch.setenv("SERPER_API_KEY", "fixture")
    store.setup()


def test_market_price_and_cache(monkeypatch):
    calls = []

    def post(url, **kw):
        calls.append(kw["json"]["q"])
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "credits": 2,
                "shopping": [
                    {"title": "Logitech M100r Mouse Black", "price": "INR 300"},
                    {"title": "Logitech M100 Mouse", "price": "INR 250"},
                    {"title": "HP M100 Mouse Black", "price": "INR 200"},
                    {"title": "Logitech M100 Mouse Black", "price": "INR 0"},
                    {"title": "Logitech M100 Mouse Black", "price": "$ 10"},
                    {"title": "Logitech M100 Mouse Black", "price": "INR 1,2"},
                    {
                        "title": "Logitech M100 Wired USB Mouse (Black)",
                        "price": "INR 735",
                    },
                    None,
                ],
            },
        )

    monkeypatch.setattr(httpx, "post", post)
    quote = market.compare_market_price("IN0011")
    assert quote == dict(
        source="Serper", sku="IN0011", lowest_inr=735, beats_market=True
    )
    assert market.compare_market_price("IN0011") == quote and len(calls) == 1
    # The checker must bypass a good cached result to test the current key.
    result = provider_check.check("serper", "", sku="IN0011")
    assert result["matches"] == 1 and result["price_inr"] == 735 and len(calls) == 2
    absent = provider_check.check("serper", "", sku="IN0001")
    assert not absent["matched"] and absent["http_status"] == 200
    assert absent["beats_market"] is None and absent["price_inr"] is None
    with pytest.raises(ValueError, match="Unknown"):
        provider_check.check("serper", "", sku="IN9999")
    assert len(calls) == 3


@pytest.mark.parametrize("failure", [401, 403, 429, 503, "malformed", "timeout"])
def test_failures_do_not_return_prices_or_poison_cache(monkeypatch, failure):
    def post(url, **kwargs):
        if failure == "timeout":
            raise httpx.ReadTimeout("mock timeout")
        return httpx.Response(
            200 if failure == "malformed" else failure,
            request=httpx.Request("POST", url),
            json={},
        )

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises((httpx.HTTPError, ValueError)):
        provider_check.check("serper", "")
    assert market.compare_market_price("IN0011") == dict(
        source="unavailable", sku="IN0011", lowest_inr=None, beats_market=None
    )
    with store.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM cache").fetchone()[0] == 0


def test_sanitized_evidence():
    data = json.loads((store.ROOT / "evidence/serper.json").read_text())
    missing, matched = data["checks"]
    assert data["total_credits"] == sum(r["credits"] for r in data["checks"])
    for r in (missing, matched):
        assert (
            r["http_status"] == 200
            and r["catalog_inr"] == market.ITEMS[r["sku"]].price_inr
        )
        assert r["matches"] <= r["listings"]
    assert missing["matches"] == 0 and missing["price_inr"] is None
    assert matched["matches"] == 1 and matched["beats_market"]
    assert matched["price_inr"] - matched["catalog_inr"] == 186
