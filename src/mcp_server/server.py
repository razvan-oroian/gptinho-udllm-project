"""GPTinho MCP server: exposes the data tools to the agent over the Model Context Protocol.

The agent never touches the databases directly. It asks this server to run a tool,
the server validates the request, executes it and returns the result.

The matchday context (simulated date + upcoming opponent) is fixed when the server starts,
from the environment variables GPTINHO_SIMULATED_DATE and GPTINHO_OPPONENT. Every tool applies
the date itself, so the model cannot see matches or reports from after the matchday, and it
has no parameter to change that date.

Run it with:  python -m src.mcp_server
(it speaks MCP over stdin/stdout, so it is normally started by the agent, not by hand)
"""

from __future__ import annotations

import os
from typing import Any

from mcp.server import MCPServer

from src.tools import get_database_schema as _get_database_schema
from src.tools import query_match_database as _query_match_database
from src.tools import search_scouting_reports as _search_scouting_reports
from src.tools.sql_tool import parse_iso_date

DATE_ENV = "GPTINHO_SIMULATED_DATE"
OPPONENT_ENV = "GPTINHO_OPPONENT"

INSTRUCTIONS = """\
Tools for answering tactical questions about the 2015/2016 Premier League season.
- Call get_matchday_context to know today's simulated date and the upcoming opponent.
- Use query_match_database for numbers (results, passes, turnovers, fouls, shots...).
  Call get_database_schema first to see the tables and the exact category spellings.
- Use search_scouting_reports for qualitative insights (build-up, pressing triggers, weaknesses).
- If a tool returns an "error" field, read it, fix the request and try again.
- Never invent numbers: only state statistics returned by query_match_database."""


def build_server(simulated_date: str | None = None, opponent: str | None = None) -> MCPServer:
    """Create the MCP server for one matchday context."""
    simulated_date = parse_iso_date(simulated_date)  # raises ValueError on a bad date
    opponent = (opponent or "").strip() or None

    server = MCPServer(name="gptinho", instructions=INSTRUCTIONS)

    @server.tool()
    def get_matchday_context() -> dict[str, Any]:
        """Today's simulated date and the upcoming opponent. All tools only see matches and
        scouting reports from BEFORE this date."""
        return {"simulated_date": simulated_date, "opponent": opponent}

    @server.tool()
    def get_database_schema() -> str:
        """Describe the match database: tables, columns and the exact values of categorical columns
        (event types, play patterns, outcomes, positions). Call this before writing SQL."""
        return _get_database_schema()

    @server.tool()
    def query_match_database(sql: str) -> dict[str, Any]:
        """Run a read-only SQLite SELECT query on the StatsBomb 2015/2016 Premier League database
        (tables: teams, players, matches, events). Only matches played before the simulated date
        are visible.

        Returns {"columns", "rows", "row_count", "truncated"}, or {"error": "..."} if the query is
        invalid; in that case fix the SQL and call the tool again. At most 50 rows are returned,
        so aggregate (COUNT, SUM, GROUP BY) and use ORDER BY ... LIMIT for rankings."""
        return _query_match_database(sql, before_date=simulated_date)

    @server.tool()
    def search_scouting_reports(query: str, team: str, n_results: int = 3) -> dict[str, Any]:
        """Semantic search over the club's written scouting reports about one team.

        `query` describes what you are looking for (e.g. "build-up play when pressed high"),
        `team` is the team the notes must be about (e.g. "Liverpool"). Returns the most relevant
        paragraphs as {"team", "results": [{"text", "team", "opponent", "match_date", "source"}]},
        or {"error": "..."} (for example when there are no reports for that team)."""
        return _search_scouting_reports(query, team, n_results=n_results, before_date=simulated_date)

    return server


server = build_server(os.environ.get(DATE_ENV), os.environ.get(OPPONENT_ENV))


def main() -> None:
    server.run()  # stdio transport by default


if __name__ == "__main__":
    main()
