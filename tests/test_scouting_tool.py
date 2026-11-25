"""Unit tests for the search_scouting_reports tool."""

from pathlib import Path

import pytest

from src.rag import ScoutingVectorStore, TacticalChunk
from src.tools.scouting_tool import DEFAULT_CHROMA_DIR, search_scouting_reports


def _chunk(idx: int, team: str, opponent: str, date: str, text: str) -> TacticalChunk:
    return TacticalChunk(
        chunk_id=f"test_{team}#chunk-{idx}",
        text=text,
        metadata={
            "source": f"scouting_{team.lower().replace(' ', '_')}.pdf",
            "chunk_index": idx,
            "team": team,
            "opponent": opponent,
            "match_date": date,
            "fixture": f"{team} vs {opponent}",
            "scout": "Test Scout",
        },
    )


@pytest.fixture(scope="module")
def tiny_chroma(tmp_path_factory) -> str:
    """A small ChromaDB with a few hand-written chunks, independent of the real reports."""
    persist_dir = str(tmp_path_factory.mktemp("chroma"))
    store = ScoutingVectorStore(persist_dir=persist_dir, collection_name="test_tool")
    store.add_chunks([
        _chunk(0, "Liverpool", "Chelsea", "2015-10-31",
               "When pressed high, Liverpool center-backs play long diagonal passes to the wings."),
        _chunk(1, "Liverpool", "Chelsea", "2015-10-31",
               "Liverpool defend set pieces with a zonal marking system."),
        _chunk(0, "Leicester City", "Manchester United", "2015-11-28",
               "Leicester City counter attack quickly, with Vardy running behind the defensive line."),
    ])
    return persist_dir


def _search(tiny_chroma, query, team, **kwargs):
    return search_scouting_reports(query, team, persist_dir=tiny_chroma, collection_name="test_tool", **kwargs)


def test_returns_only_chunks_of_the_requested_team(tiny_chroma):
    result = _search(tiny_chroma, "counter attack behind the defence", "Liverpool", n_results=5)
    assert result["team"] == "Liverpool"
    assert len(result["results"]) == 2
    assert all(r["team"] == "Liverpool" for r in result["results"])


def test_most_relevant_chunk_comes_first(tiny_chroma):
    result = _search(tiny_chroma, "build-up when pressed high", "Liverpool", n_results=2)
    assert "pressed high" in result["results"][0]["text"]


def test_result_fields(tiny_chroma):
    hit = _search(tiny_chroma, "pressing", "Liverpool", n_results=1)["results"][0]
    assert set(hit) == {"text", "team", "opponent", "match_date", "source"}
    assert hit["opponent"] == "Chelsea"
    assert hit["match_date"] == "2015-10-31"


@pytest.mark.parametrize("team", ["liverpool", "  LIVERPOOL ", "Leicester", "leicester city"])
def test_team_name_is_matched_flexibly(tiny_chroma, team):
    result = _search(tiny_chroma, "tactics", team)
    assert "error" not in result
    assert result["team"] in {"Liverpool", "Leicester City"}


def test_unknown_team_lists_available_teams(tiny_chroma):
    result = _search(tiny_chroma, "pressing", "Everton")
    assert "No scouting reports for 'Everton'" in result["error"]
    assert "Leicester City, Liverpool" in result["error"]


@pytest.mark.parametrize("query, team", [("", "Liverpool"), ("   ", "Liverpool"), ("pressing", "")])
def test_empty_inputs_return_error(tiny_chroma, query, team):
    assert "error" in _search(tiny_chroma, query, team)


def test_n_results_is_capped(tiny_chroma):
    result = _search(tiny_chroma, "tactics", "Liverpool", n_results=1000)
    assert len(result["results"]) == 2  # only 2 Liverpool chunks exist; no crash on a huge n_results


@pytest.mark.skipif(not (Path(DEFAULT_CHROMA_DIR) / "chroma.sqlite3").exists(), reason="ChromaDB not indexed")
def test_real_reports_liverpool_build_up():
    result = search_scouting_reports("how does the team build up when pressed high", "Liverpool", n_results=1)
    assert "bypass the midfield pivot" in result["results"][0]["text"]
