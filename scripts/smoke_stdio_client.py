#!/usr/bin/env python3
"""Exercise both plugin manifests with the MCP SDK and deterministic fixture data.

From any directory use the project Python to run scripts/smoke_stdio_client.py.
This simulates plugin-root expansion, not installation in a desktop client.
"""
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent
MANIFESTS = [".mcp.json", ".codex-mcp.json"]


def _server_params(manifest_name):
    config = json.loads((ROOT / manifest_name).read_text(encoding="utf-8"))
    server = config["mcpServers"]["seo-pulse"]
    args = [arg.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)) for arg in server["args"]]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SEO_PULSE_", "GOOGLE_"))}
    env.update(SEO_PULSE_CONNECTOR="fixture", SEO_PULSE_TRANSPORT="stdio",
               SEO_PULSE_LANGUAGE="en", SEO_PULSE_BRANDING="off")
    cwd = str(ROOT / server["cwd"]) if "cwd" in server else None
    return StdioServerParameters(command=server["command"], args=args, cwd=cwd, env=env)


async def _run_one(manifest_name):
    print(f"=== {manifest_name} ===")
    params = _server_params(manifest_name)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        info = await session.initialize()
        contract = json.loads((ROOT / "tool-contract.json").read_text(encoding="utf-8"))
        if info.serverInfo.version != contract["version"] or info.serverInfo.websiteUrl or info.serverInfo.icons:
            raise RuntimeError("Unexpected server version or branding")
        names = sorted(tool.name for tool in (await session.list_tools()).tools)
        if names != [tool["name"] for tool in contract["tools"]]:
            raise RuntimeError(f"Unexpected tools {names}")
        for end, previous, current, pct in (("2026-10-11", 70, 28, -60), ("2026-10-12", 64, 24, None)):
            reply = await session.call_tool("website_checkup", {"question": "search", "end_date": end})
            # A bare dict is JSON text in the MCP 1.x SDK. Union outputs are wrapped.
            data = reply.structuredContent or json.loads(reply.content[0].text)
            expected = {"previous": previous, "current": current, "change_pct": pct}
            if reply.isError or not data["fixture"] or data["metrics"]["clicks"] != expected:
                raise RuntimeError(f"Unexpected fixture result for {end}")
        result = await session.call_tool("weekly_report", {"format": "markdown"})
        if result.isError:
            raise RuntimeError("weekly_report failed")
        markdown = result.structuredContent["result"]
        if "This week" not in markdown or "utm_" in markdown:
            raise RuntimeError("Unexpected report language or attribution")
        print(f"PASS {info.serverInfo.version}, {len(names)} tools, two checkups and an English report")
    print()


async def main():
    original = Path.cwd()
    with TemporaryDirectory(prefix="MCP user ") as folder:
        try:
            os.chdir(folder)
            for manifest_name in MANIFESTS:
                await _run_one(manifest_name)
        finally:
            os.chdir(original)


if __name__ == "__main__":
    asyncio.run(main())
