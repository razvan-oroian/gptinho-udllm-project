"""Tool: search_scouting_reports — semantic search over the scouting reports stored in ChromaDB.

Wraps ScoutingVectorStore (src/rag) and adapts it for the agent:
  * a team is mandatory, so results never mix notes about different teams (metadata pre-filtering);
  * team names are matched case-insensitively ("liverpool" -> "Liverpool");
  * if there are no reports for that team, the error lists the teams that do have reports;
  * errors are returned as {"error": ...} instead of raising, like query_match_database.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from src.rag import ScoutingVectorStore

from .sql_tool import parse_iso_date

# Absolute path, so the tool works no matter which folder the MCP server is started from.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CHROMA_DIR = PROJECT_ROOT / "data" / "chromadb"
DEFAULT_COLLECTION = "tactical_scouting_reports"
DEFAULT_N_RESULTS = 3
MAX_N_RESULTS = 10
MAX_CANDIDATES = 50  # chunks fetched per team before dropping reports dated after the matchday


@lru_cache(maxsize=4)
def _get_store(persist_dir: str, collection_name: str) -> ScoutingVectorStore:
    """Open ChromaDB once and reuse it (opening it on every call is slow)."""
    return ScoutingVectorStore(persist_dir=persist_dir, collection_name=collection_name)


def available_teams(store: ScoutingVectorStore) -> list[str]:
    """Teams that have at least one scouting report indexed."""
    metadatas = store.collection.get(include=["metadatas"])["metadatas"] or []
    return sorted({m["team"] for m in metadatas if m and m.get("team")})


def _resolve_team(team: str, teams: list[str]) -> str | None:
    """Match the agent's team name to the exact name stored in ChromaDB."""
    wanted = team.strip().lower()
    for t in teams:
        if t.lower() == wanted:
            return t
    # Allow a unique partial match, e.g. "Leicester" -> "Leicester City".
    partial = [t for t in teams if wanted in t.lower()]
    return partial[0] if len(partial) == 1 else None


def search_scouting_reports(
    query: str,
    team: str,
    n_results: int = DEFAULT_N_RESULTS,
    persist_dir: Path | str = DEFAULT_CHROMA_DIR,
    collection_name: str = DEFAULT_COLLECTION,
    before_date: str | None = None,
) -> dict[str, Any]:
    """Return {"team", "results": [{"text", "team", "opponent", "match_date", "source"}]} or {"error"}.

    With `before_date` (the simulated matchday), only reports about matches played before
    that date are returned, so the agent cannot read notes written "in the future".
    """
    if not query or not query.strip():
        return {"error": "Empty search query."}
    if not team or not team.strip():
        return {"error": "A team name is required."}
    try:
        before_date = parse_iso_date(before_date)
    except ValueError:
        return {"error": f"Invalid simulated date '{before_date}', expected YYYY-MM-DD."}

    store = _get_store(str(persist_dir), collection_name)
    teams = available_teams(store)
    if not teams:
        return {"error": "No scouting reports are indexed."}

    resolved = _resolve_team(team, teams)
    if resolved is None:
        return {"error": f"No scouting reports for '{team}'. Teams with reports: {', '.join(teams)}."}

    n_results = max(1, min(int(n_results), MAX_N_RESULTS))
    if before_date is None:
        hits = store.search(query=query.strip(), n_results=n_results, metadata_filter={"team": resolved})
    else:
        # ChromaDB can only compare numbers in `where`, and match_date is a string, so we fetch
        # more candidates for the team and drop the future ones here (dates sort as text).
        candidates = store.search(
            query=query.strip(), n_results=MAX_CANDIDATES, metadata_filter={"team": resolved}
        )
        hits = [h for h in candidates if str(h["metadata"].get("match_date", "")) < before_date][:n_results]
        if candidates and not hits:
            return {"error": f"No scouting reports for {resolved} dated before {before_date}."}

    results = [
        {
            "text": hit["document"],
            "team": hit["metadata"].get("team"),
            "opponent": hit["metadata"].get("opponent"),
            "match_date": hit["metadata"].get("match_date"),
            "source": hit["metadata"].get("source"),
        }
        for hit in hits
    ]
    return {"team": resolved, "results": results}
