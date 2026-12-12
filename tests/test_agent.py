"""Tests for the agent loop, using a scripted fake LLM (no Ollama needed) and the in-process MCP server."""

import pytest

from src.agent import run_agent_async
from src.mcp_server import build_server, server
from src.tools.sql_tool import DEFAULT_DB_PATH

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _tool_call(name, **arguments):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def _answer(text):
    return {"role": "assistant", "content": text}


class FakeLLM:
    """Returns pre-written assistant messages and records what it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, messages, tools):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})
        return self.replies.pop(0)


@pytest.mark.skipif(not DEFAULT_DB_PATH.exists(), reason="StatsBomb DB not generated")
async def test_agent_retries_after_sql_error_and_answers():
    llm = FakeLLM(
        _tool_call("query_match_database", sql="SELECT team_nme FROM teams"),  # wrong column
        _tool_call("query_match_database", sql="SELECT COUNT(*) AS n FROM teams"),  # fixed
        _answer("There are 20 teams."),
    )
    result = await run_agent_async(
        "How many teams?", opponent="Liverpool", simulated_date="2015-11-01", chat_fn=llm, server=server
    )

    assert result.answer == "There are 20 teams."
    assert [s.is_error for s in result.steps] == [True, False]
    assert result.steps[1].result["rows"] == [{"n": 20}]
    assert result.llm_calls == 3

    # The SQL error was sent back to the model before its second attempt.
    second_call_messages = llm.calls[1]["messages"]
    assert second_call_messages[-1]["role"] == "tool"
    assert "no such column: team_nme" in second_call_messages[-1]["content"]


async def test_system_prompt_contains_context_schema_and_tools():
    llm = FakeLLM(_answer("ok"))
    result = await run_agent_async("Hi", chat_fn=llm, server=build_server("2015-11-01", "Liverpool"))
    assert result.context == {"simulated_date": "2015-11-01", "opponent": "Liverpool"}

    system = llm.calls[0]["messages"][0]["content"]
    assert "2015-11-01" in system and "Upcoming opponent: Liverpool" in system
    assert "Database schema" in system
    tool_names = {t["function"]["name"] for t in llm.calls[0]["tools"]}
    assert tool_names == {
        "get_matchday_context", "get_database_schema", "query_match_database", "search_scouting_reports"
    }


async def test_agent_stops_after_max_steps():
    llm = FakeLLM(*[_tool_call("query_match_database", sql="DROP TABLE teams")] * 3)
    result = await run_agent_async("Loop forever", chat_fn=llm, server=server, max_steps=3)

    assert len(result.steps) == 3
    assert all(s.is_error for s in result.steps)
    assert "could not finish" in result.answer


async def test_string_arguments_are_accepted():
    llm = FakeLLM(
        {"role": "assistant", "content": "",
         "tool_calls": [{"function": {"name": "query_match_database", "arguments": '{"sql": "DELETE FROM teams"}'}}]},
        _answer("done"),
    )
    result = await run_agent_async("q", chat_fn=llm, server=server)
    assert result.steps[0].arguments == {"sql": "DELETE FROM teams"}
    assert result.steps[0].is_error


async def test_invalid_json_arguments_become_a_tool_error_not_a_crash():
    llm = FakeLLM(
        {"role": "assistant", "content": "",
         "tool_calls": [{"function": {"name": "query_match_database", "arguments": "{not json"}}]},
        _answer("sorry"),
    )
    result = await run_agent_async("q", chat_fn=llm, server=server)
    assert result.steps[0].is_error
    assert result.answer == "sorry"


async def test_trace_is_json_serialisable():
    import json

    llm = FakeLLM(_tool_call("query_match_database", sql="DROP TABLE teams"), _answer("no"))
    result = await run_agent_async("q", chat_fn=llm, server=server)
    trace = json.loads(json.dumps(result.to_dict()))
    assert trace["steps"][0]["tool"] == "query_match_database"
    assert trace["answer"] == "no"
