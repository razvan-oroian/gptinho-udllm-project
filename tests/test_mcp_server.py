"""Tests for the MCP server: the tools must be listed and callable through the MCP protocol."""

import sqlite3

import pytest
from mcp import Client

from src.mcp_server import server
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


async def test_server_lists_the_three_tools():
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {"get_database_schema", "query_match_database", "search_scouting_reports"}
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
