"""Use the same strict argument objects for training and MCP dispatch."""

from mcp.server.fastmcp import FastMCP

from agent.schemas import Delivery, Market, Policy, Search


ARGUMENTS = {
    "search_catalog": Search,
    "verify_pincode_delivery": Delivery,
    "compare_market_price": Market,
    "check_store_policy": Policy,
}


class CommerceMCP(FastMCP):
    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            tool.inputSchema = ARGUMENTS[tool.name].model_json_schema()
        return tools

    async def call_tool(self, name, arguments):
        if name in ARGUMENTS:
            arguments = ARGUMENTS[name].model_validate(arguments).model_dump()
        return await super().call_tool(name, arguments)
