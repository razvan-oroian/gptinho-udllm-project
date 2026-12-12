"""GPTinho agent: a local LLM (via Ollama) that answers tactical questions using the MCP tools.

Loop:
  1. start the MCP server and fetch its tools + the database schema;
  2. send the question, the matchday context and the tool list to the LLM;
  3. if the LLM asks for a tool, call it through MCP and send the result back
     (errors are sent back too, so the LLM can fix its SQL and retry);
  4. when the LLM answers without asking for a tool, that is the final answer.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import requests
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from src.mcp_server import DATE_ENV, OPPONENT_ENV
from src.tools.sql_tool import PROJECT_ROOT

DEFAULT_MODEL = "qwen3.5:9b"
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
MAX_STEPS = 8  # max LLM calls per question, so a confused model cannot loop forever


def stdio_server(simulated_date: str | None = None, opponent: str | None = None) -> StdioServerParameters:
    """How to start the MCP server as a subprocess, with the matchday context fixed at startup."""
    env = {"PYTHONIOENCODING": "utf-8"}
    if simulated_date:
        env[DATE_ENV] = simulated_date
    if opponent:
        env[OPPONENT_ENV] = opponent
    return StdioServerParameters(
        command=sys.executable, args=["-m", "src.mcp_server"], cwd=str(PROJECT_ROOT), env=env
    )

SYSTEM_PROMPT = """\
You are GPTinho, a tactical assistant for a football coaching staff preparing for a match
in the 2015/2016 Premier League season.

How to work:
- For numbers (results, passes, turnovers, fouls, shots...) call query_match_database with SQLite SQL.
- For qualitative insights (build-up, pressing triggers, weaknesses) call search_scouting_reports.
- Hybrid questions need both tools.
- If a tool returns an "error", read it, fix your request and call the tool again.
- The tools only see matches and reports from before today's simulated date, so "this season"
  means the matches played so far.
- Only state numbers that a tool returned. Never invent statistics.
- If the data needed is not available, say so clearly instead of guessing.
- Answer in a few sentences, like a briefing for a coach.

Matchday context:
{context}

Database schema:
{schema}
"""


@dataclass
class ToolStep:
    """One tool call made by the agent (kept for debugging and evaluation)."""

    tool: str
    arguments: dict[str, Any]
    result: Any
    is_error: bool


@dataclass
class AgentResult:
    question: str
    answer: str
    steps: list[ToolStep] = field(default_factory=list)
    llm_calls: int = 0
    context: dict[str, Any] = field(default_factory=dict)

    @property
    def sql_queries(self) -> list[str]:
        return [s.arguments.get("sql", "") for s in self.steps if s.tool == "query_match_database"]

    def to_dict(self) -> dict[str, Any]:
        """JSON-serialisable trace of the run (question -> tool calls -> answer)."""
        return asdict(self)


ChatFn = Callable[[list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]]


def ollama_chat_fn(model: str = DEFAULT_MODEL, think: bool = False, temperature: float = 0.2) -> ChatFn:
    """Return a function that sends messages + tools to Ollama and returns the assistant message."""

    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        response = requests.post(
            f"{OLLAMA_URL}/api/chat",
            json={
                "model": model,
                "messages": messages,
                "tools": tools,
                "stream": False,
                "think": think,
                "options": {"temperature": temperature},
            },
            timeout=600,
        )
        response.raise_for_status()
        return response.json()["message"]

    return chat


def _to_ollama_tool(tool: Any) -> dict[str, Any]:
    """Convert an MCP tool description to the format Ollama expects."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": tool.input_schema,
        },
    }


def _tool_output(result: Any) -> tuple[Any, bool]:
    """Extract the useful payload of an MCP tool result and whether it is an error."""
    if result.structured_content is not None:
        payload = result.structured_content
        if isinstance(payload, dict) and set(payload) == {"result"}:
            payload = payload["result"]  # tools returning a plain value are wrapped by MCP
    else:
        payload = "\n".join(getattr(c, "text", str(c)) for c in result.content)
    is_error = bool(result.is_error) or (isinstance(payload, dict) and "error" in payload)
    return payload, is_error


def _context_text(context: dict[str, Any]) -> str:
    lines = []
    if context.get("simulated_date"):
        lines.append(f"- Today's (simulated) date: {context['simulated_date']}")
    if context.get("opponent"):
        lines.append(f"- Upcoming opponent: {context['opponent']}")
    return "\n".join(lines) or "- No fixture selected."


def _parse_arguments(raw: Any) -> dict[str, Any]:
    """Tool arguments usually arrive as a dict, but some models send a JSON string."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


async def run_agent_async(
    question: str,
    *,
    opponent: str | None = None,
    simulated_date: str | None = None,
    chat_fn: ChatFn | None = None,
    server: Any = None,
    max_steps: int = MAX_STEPS,
    on_step: Callable[[ToolStep], None] | None = None,
) -> AgentResult:
    """Answer one question. `server` defaults to the MCP server started as a subprocess with the
    given matchday context; tests pass an in-process server built with build_server()."""
    chat_fn = chat_fn or ollama_chat_fn()
    server = server if server is not None else stdio_server(simulated_date, opponent)
    result = AgentResult(question=question, answer="")

    async with Client(server) as client:
        tools = [_to_ollama_tool(t) for t in (await client.list_tools()).tools]
        # Context injection: the MCP server provides the matchday context and the schema.
        context, _ = _tool_output(await client.call_tool("get_matchday_context", {}))
        schema, _ = _tool_output(await client.call_tool("get_database_schema", {}))
        result.context = context if isinstance(context, dict) else {}

        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": SYSTEM_PROMPT.format(context=_context_text(result.context), schema=schema),
            },
            {"role": "user", "content": question},
        ]

        for _ in range(max_steps):
            message = await asyncio.to_thread(chat_fn, messages, tools)
            result.llm_calls += 1
            tool_calls = message.get("tool_calls") or []
            messages.append(
                {"role": "assistant", "content": message.get("content", ""), "tool_calls": tool_calls}
            )

            if not tool_calls:
                result.answer = (message.get("content") or "").strip()
                return result

            for call in tool_calls:
                name = call["function"]["name"]
                arguments = _parse_arguments(call["function"].get("arguments"))

                payload, is_error = _tool_output(await client.call_tool(name, arguments))
                step = ToolStep(tool=name, arguments=arguments, result=payload, is_error=is_error)
                result.steps.append(step)
                if on_step:
                    on_step(step)

                messages.append({
                    "role": "tool",
                    "tool_name": name,
                    "content": payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
                })

    result.answer = "I could not finish the analysis within the allowed number of steps."
    return result


def run_agent(question: str, **kwargs: Any) -> AgentResult:
    """Synchronous wrapper around run_agent_async."""
    return asyncio.run(run_agent_async(question, **kwargs))
