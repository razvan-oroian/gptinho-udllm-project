"""MCP server exposing GPTinho's data tools to the agent."""

from .server import DATE_ENV, OPPONENT_ENV, build_server, server

__all__ = ["DATE_ENV", "OPPONENT_ENV", "build_server", "server"]
