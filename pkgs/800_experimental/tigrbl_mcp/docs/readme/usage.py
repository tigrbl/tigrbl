import asyncio

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main(http_client=None):
    async with streamable_http_client(
        "http://127.0.0.1:8000/mcp", http_client=http_client
    ) as streams:
        async with ClientSession(streams[0], streams[1]) as client:
            await client.initialize()
            tools = await client.list_tools()
            print(sorted(tool.name for tool in tools.tools))
            result = await client.call_tool(
                "create_note", {"title": "First note", "body": "Hello from MCP"}
            )
            if result.isError:
                raise RuntimeError(result.content)
            print(result.structuredContent["title"])


if __name__ == "__main__":
    asyncio.run(main())
