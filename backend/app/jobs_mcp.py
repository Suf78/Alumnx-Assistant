"""Layer 4: Alumnx Jobs over MCP. Written for the `mcp` 2.x Python SDK.

The guide forbids `post_job`, so calls go through an allowlist, not through the model.
The tools' argument names are not documented, so they are read from the server at runtime.
"""
from __future__ import annotations

import os
from datetime import timedelta

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ALLOWED = frozenset({"search_jobs_by_keyword", "search_jobs_by_resume"})


class ForbiddenTool(Exception):
    pass


def text_argument(input_schema: dict) -> str:
    """Name of the string argument that takes the query or resume text."""
    props = input_schema.get("properties", {})
    for name in list(input_schema.get("required", [])) + list(props):
        if props.get(name, {}).get("type") == "string":
            return name
    raise ValueError(f"no string argument in schema: {input_schema}")


async def search_jobs(tool: str, text: str, url: str | None = None) -> dict:
    if tool not in ALLOWED:
        raise ForbiddenTool(tool)
    url = url or os.environ["ALUMNX_MCP_URL"]  # personal link: never log or commit it
    async with streamable_http_client(url) as (read, write, *_):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name: t for t in (await session.list_tools()).tools}
            schema = getattr(tools[tool], "inputSchema", None) or getattr(tools[tool], "input_schema", {})
            arg = text_argument(schema)
            result = await session.call_tool(tool, {arg: text}, read_timeout_seconds=timedelta(seconds=30))
            if getattr(result, "isError", False) or getattr(result, "is_error", False):
                raise RuntimeError("jobs portal returned an error")
            structured = getattr(result, "structuredContent", None)
            if structured is None:
                structured = getattr(result, "structured_content", None)
            return {"structured": structured,
                    "text": [c.text for c in result.content if c.type == "text"]}
