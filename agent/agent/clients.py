import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack, asynccontextmanager

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent.store import ROOT


@asynccontextmanager
async def connections():
    loop = asyncio.get_running_loop()
    sessions = {}
    async with AsyncExitStack() as stack:
        for server in ("catalog_market", "logistics_rag", "razorpay"):
            keys = {
                "COMMERCE_DATA",
                "LOCAL_DEMO",
                "SYSTEMROOT",
                "PATH",
                "TEMP",
                "TMP",
                "USERPROFILE",
                "LOCALAPPDATA",
                "PYTHONUTF8",
                "INFERENCE_URL",
            }
            keys.update(
                {
                    "catalog_market": ["SERPER_API_KEY"],
                    "logistics_rag": [],
                    "razorpay": ["RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET"],
                }[server]
            )
            env = {k: v for k, v in os.environ.items() if k.upper() in keys}
            env.update(PYTHONUTF8="1", PYTHON_DOTENV_DISABLED="1")
            params = StdioServerParameters(
                command=sys.executable, args=["-m", f"mcp_servers.{server}_mcp"], cwd=str(ROOT), env=env
            )
            streams = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(*streams))
            await session.initialize()
            for tool in (await session.list_tools()).tools:
                sessions[tool.name] = session

        async def request(name, arguments):
            response = await asyncio.wait_for(sessions[name].call_tool(name, arguments), timeout=40)
            if response.isError:
                raise RuntimeError(f"MCP failed: {name}")
            if response.structuredContent is not None:
                return response.structuredContent
            if len(response.content) == 1 and response.content[0].type == "text":
                return json.loads(response.content[0].text)
            raise ValueError("Missing MCP object")

        def call(name, arguments):
            return asyncio.run_coroutine_threadsafe(request(name, arguments), loop).result(timeout=45)

        yield call
