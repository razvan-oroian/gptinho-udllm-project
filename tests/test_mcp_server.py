"""Tests for the MCP server: the tools must be listed and callable through the MCP protocol."""

import sqlite3

import pytest
from mcp import Client

from src.mcp_server import build_server, server
from src.tools.schema_tool import get_database_schema
from src.tools.scouting_tool import DEFAULT_CHROMA_DIR
from src.tools.sql_tool import DEFAULT_DB_PATH

pytestmark = pytest.mark.anyio

needs_db = pytest.mark.skipif(not DEFAULT_DB_PATH.exists(), reason="StatsBomb DB not generated")
needs_chroma = pytest.mark.skipif(
    not (DEFAULT_CHROMA_DIR / "chroma.sqlite3").exists(), reason="ChromaDB not indexed"
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_server_lists_its_tools():
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {
        "get_matchday_context", "get_database_schema", "query_match_database", "search_scouting_reports"
    }
    assert set(tools["query_match_database"].input_schema["required"]) == {"sql"}
    assert set(tools["search_scouting_reports"].input_schema["required"]) == {"query", "team"}
    assert all(t.description for t in tools.values()), "the model relies on tool descriptions"


async def test_server_has_instructions_for_the_agent():
    async with Client(server) as client:
        assert "Never invent numbers" in client.instructions


async def test_unsafe_sql_is_rejected_through_mcp():
    async with Client(server) as client:
        result = await client.call_tool("query_match_database", {"sql": "DROP TABLE teams"})
    assert "Only SELECT" in result.structured_content["error"]


@needs_db
async def test_sql_tool_through_mcp():
    async with Client(server) as client:
        result = await client.call_tool("query_match_database", {"sql": "SELECT COUNT(*) AS n FROM teams"})
    assert result.structured_content["rows"] == [{"n": 20}]


@needs_chroma
async def test_scouting_tool_through_mcp():
    async with Client(server) as client:
        result = await client.call_tool(
            "search_scouting_reports", {"query": "build-up when pressed high", "team": "liverpool", "n_results": 1}
        )
    content = result.structured_content
    assert content["team"] == "Liverpool"
    assert "bypass the midfield pivot" in content["results"][0]["text"]


@needs_db
async def test_schema_tool_through_mcp():
    async with Client(server) as client:
        result = await client.call_tool("get_database_schema", {})
    text = result.content[0].text
    assert "CREATE TABLE events" in text
    assert "'Dispossessed'" in text


def test_schema_lists_tables_and_categorical_values(tmp_path):
    db_path = tmp_path / "tiny.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE teams (team_id INTEGER PRIMARY KEY, team_name TEXT);
        CREATE TABLE events (event_id TEXT, event_type TEXT, play_pattern TEXT, outcome TEXT,
                             pass_height TEXT, position TEXT);
        INSERT INTO events VALUES ('a', 'Pass', 'Regular Play', 'Complete', 'Ground Pass', 'Left Back'),
                                  ('b', 'Pass', 'From Corner', NULL, 'High Pass', 'Goalkeeper'),
                                  ('c', 'Shot', 'Regular Play', 'Goal', NULL, 'Center Forward');
        """
    )
    conn.commit()
    conn.close()

    schema = get_database_schema(db_path)
    assert "CREATE TABLE teams" in schema and "CREATE TABLE events" in schema
    assert "- event_type: 'Pass', 'Shot'" in schema  # most frequent value first
    assert "None" not in schema.split("Allowed values")[1].split("Notes")[0]


async def test_matchday_context_is_fixed_at_startup():
    async with Client(build_server("2015-11-01", "Liverpool")) as client:
        result = await client.call_tool("get_matchday_context", {})
    assert result.structured_content == {"simulated_date": "2015-11-01", "opponent": "Liverpool"}


async def test_model_cannot_change_the_date():
    async with Client(build_server("2015-11-01")) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    for name in ("query_match_database", "search_scouting_reports"):
        params = set(tools[name].input_schema["properties"])
        assert not any("date" in p for p in params), f"{name} must not expose a date parameter"


def test_invalid_startup_date_is_rejected():
    with pytest.raises(ValueError):
        build_server("not-a-date")


@needs_db
async def test_server_hides_future_matches():
    async with Client(build_server("2015-11-01")) as client:
        result = await client.call_tool("query_match_database", {"sql": "SELECT COUNT(*) AS n FROM matches"})
    assert result.structured_content["rows"] == [{"n": 107}]


@needs_chroma
async def test_server_hides_future_scouting_reports():
    # Arsenal's report is about the match of 2015-11-08.
    async with Client(build_server("2015-11-01")) as client:
        result = await client.call_tool("search_scouting_reports", {"query": "pressing", "team": "Arsenal"})
    assert "dated before 2015-11-01" in result.structured_content["error"]
