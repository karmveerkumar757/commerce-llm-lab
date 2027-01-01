import asyncio

from agent.clients import connections


async def smoke():
    async with connections() as call:
        for name, args in [
            ("search_catalog", dict(query="mouse", budget_inr=700)),
            ("compare_market_price", dict(sku="IN0011")),
            ("check_store_policy", dict(question="cart cap", topic="ap2")),
            ("verify_pincode_delivery", dict(pin="110001")),
        ]:
            print(name, await asyncio.to_thread(call, name, args), flush=True)


if __name__ == "__main__":
    asyncio.run(smoke())
