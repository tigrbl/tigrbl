import asyncio

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main(http_client):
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
            note_id = result.structuredContent["id"]

    response = await http_client.get(f"http://127.0.0.1:8000/note/{note_id}")
    response.raise_for_status()
    print("Read via REST:", response.json()["title"])


async def run():
    async with httpx.AsyncClient() as client:
        await main(client)


if __name__ == "__main__":
    asyncio.run(run())
