"""Small demo client: starts the MCP server and calls its tools, so you can see it working.

Run from the project root:
    python -m src.mcp_server.demo_client
    python -m src.mcp_server.demo_client sql "SELECT COUNT(*) AS n FROM matches"
    python -m src.mcp_server.demo_client --date 2015-11-01 sql "SELECT COUNT(*) AS n FROM matches"
    python -m src.mcp_server.demo_client scout Liverpool "build-up when pressed high"
    python -m src.mcp_server.demo_client schema

--date sets the simulated matchday: the server then hides every match and report from that day on.
"""

from __future__ import annotations

import asyncio
import json
import sys

from mcp import Client

from src.agent.agent import stdio_server


def _show(result) -> None:
    if result.structured_content is not None:
        print(json.dumps(result.structured_content, indent=2, ensure_ascii=False))
    else:
        print("\n".join(getattr(c, "text", str(c)) for c in result.content))


async def main(argv: list[str]) -> None:
    simulated_date = None
    if len(argv) >= 2 and argv[0] == "--date":
        simulated_date, argv = argv[1], argv[2:]

    async with Client(stdio_server(simulated_date)) as client:
        if not argv:
            tools = (await client.list_tools()).tools
            print(f"The server exposes {len(tools)} tools:\n")
            for tool in tools:
                params = ", ".join(tool.input_schema.get("properties", {}))
                summary = (tool.description or "").strip().splitlines()[0]
                print(f"- {tool.name}({params})\n    {summary}")
            print('\nTry: python -m src.mcp_server.demo_client sql "SELECT team_name FROM teams LIMIT 5"')
            return

        command, *args = argv
        if command == "sql" and len(args) == 1:
            _show(await client.call_tool("query_match_database", {"sql": args[0]}))
        elif command == "scout" and len(args) == 2:
            _show(await client.call_tool("search_scouting_reports", {"team": args[0], "query": args[1]}))
        elif command == "schema":
            _show(await client.call_tool("get_database_schema", {}))
        elif command == "context":
            _show(await client.call_tool("get_matchday_context", {}))
        else:
            print(__doc__)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
