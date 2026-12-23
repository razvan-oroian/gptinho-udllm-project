"""Unit tests for the query_match_database tool."""

import sqlite3
from pathlib import Path

import pytest

from src.tools.sql_tool import DEFAULT_DB_PATH, query_match_database


@pytest.fixture
def tiny_db(tmp_path: Path) -> Path:
    """A small throwaway database, so the tests don't depend on the full StatsBomb download."""
    db_path = tmp_path / "tiny.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE teams (team_id INTEGER PRIMARY KEY, team_name TEXT);
        INSERT INTO teams VALUES (1, 'Liverpool'), (2, 'Chelsea'), (3, 'Arsenal');
        CREATE TABLE players (player_id INTEGER PRIMARY KEY, player_name TEXT, team_id INTEGER);
        INSERT INTO players VALUES (10, 'Emre Can', 1), (11, 'Stéphane Sessègnon', 2);
        """
    )
    conn.commit()
    conn.close()
    return db_path


# --- Valid queries ---------------------------------------------------------

def test_select_returns_rows_and_columns(tiny_db):
    result = query_match_database("SELECT team_name FROM teams ORDER BY team_id", db_path=tiny_db)
    assert "error" not in result
    assert result["columns"] == ["team_name"]
    assert [r["team_name"] for r in result["rows"]] == ["Liverpool", "Chelsea", "Arsenal"]
    assert result["row_count"] == 3
    assert result["truncated"] is False


def test_with_query_and_trailing_semicolon_are_allowed(tiny_db):
    sql = "WITH t AS (SELECT * FROM teams) SELECT COUNT(*) AS n FROM t;"
    result = query_match_database(sql, db_path=tiny_db)
    assert result["rows"] == [{"n": 3}]


def test_lowercase_select_is_allowed(tiny_db):
    result = query_match_database("select player_name from players where player_id = 11", db_path=tiny_db)
    assert result["rows"] == [{"player_name": "Stéphane Sessègnon"}]


def test_empty_result_is_not_an_error(tiny_db):
    result = query_match_database("SELECT * FROM teams WHERE team_name = 'Everton'", db_path=tiny_db)
    assert result == {"columns": [], "rows": [], "row_count": 0, "truncated": False}


def test_rows_are_capped_at_max_rows(tiny_db):
    result = query_match_database("SELECT team_name FROM teams", db_path=tiny_db, max_rows=2)
    assert result["row_count"] == 2
    assert result["truncated"] is True


# --- Errors the agent should be able to fix and retry -----------------------

def test_wrong_column_returns_error_message(tiny_db):
    result = query_match_database("SELECT player_nme FROM players", db_path=tiny_db)
    assert "no such column: player_nme" in result["error"]


def test_wrong_table_returns_error_message(tiny_db):
    result = query_match_database("SELECT * FROM playerz", db_path=tiny_db)
    assert "no such table: playerz" in result["error"]


def test_missing_database_returns_error(tmp_path):
    result = query_match_database("SELECT 1", db_path=tmp_path / "missing.db")
    assert "Database not found" in result["error"]


# --- Safety -----------------------------------------------------------------

@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM teams",
        "DROP TABLE teams",
        "UPDATE teams SET team_name = 'x'",
        "INSERT INTO teams VALUES (4, 'Everton')",
        "",
        "   ",
    ],
)
def test_non_select_statements_are_rejected(tiny_db, sql):
    result = query_match_database(sql, db_path=tiny_db)
    assert "error" in result
    assert _team_count(tiny_db) == 3


def test_multiple_statements_are_rejected(tiny_db):
    result = query_match_database("SELECT 1; DROP TABLE teams", db_path=tiny_db)
    assert "single SQL statement" in result["error"]
    assert _team_count(tiny_db) == 3


def test_read_only_mode_blocks_writes_hidden_behind_with(tiny_db):
    # Starts with WITH, so it passes the text check — the read-only connection must still block it.
    sql = "WITH x AS (SELECT 1) DELETE FROM teams"
    result = query_match_database(sql, db_path=tiny_db)
    assert "readonly" in result["error"].replace("-", "").lower()
    assert _team_count(tiny_db) == 3


def test_slow_query_is_stopped(tiny_db):
    # Infinite recursive query: without the timeout this would never finish.
    sql = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT COUNT(*) FROM c"
    result = query_match_database(sql, db_path=tiny_db, timeout_s=0.5)
    assert "stopped" in result["error"]


# --- Against the real StatsBomb database (skipped if not generated) ---------

@pytest.mark.skipif(not DEFAULT_DB_PATH.exists(), reason="StatsBomb DB not generated")
def test_real_db_chelsea_liverpool_score():
    sql = """
        SELECT ht.team_name AS home, m.home_score, at.team_name AS away, m.away_score
        FROM matches m
        JOIN teams ht ON m.home_team_id = ht.team_id
        JOIN teams at ON m.away_team_id = at.team_id
        WHERE m.match_date = '2015-10-31' AND ht.team_name = 'Chelsea'
    """
    result = query_match_database(sql)
    assert result["rows"] == [{"home": "Chelsea", "home_score": 1, "away": "Liverpool", "away_score": 3}]


def _team_count(db_path: Path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM teams").fetchone()[0]
    finally:
        conn.close()


# --- Simulated matchday: no data from the future ----------------------------

@pytest.fixture
def season_db(tmp_path: Path) -> Path:
    """Three matches on different dates, one event each."""
    db_path = tmp_path / "season.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE matches (match_id INTEGER PRIMARY KEY, match_date TEXT);
        INSERT INTO matches VALUES (1, '2015-10-17'), (2, '2015-10-31'), (3, '2015-11-08');
        CREATE TABLE events (event_id TEXT PRIMARY KEY, match_id INTEGER, event_type TEXT);
        INSERT INTO events VALUES ('a', 1, 'Pass'), ('b', 2, 'Shot'), ('c', 3, 'Shot');
        """
    )
    conn.commit()
    conn.close()
    return db_path


def test_without_date_all_matches_are_visible(season_db):
    result = query_match_database("SELECT COUNT(*) AS n FROM matches", db_path=season_db)
    assert result["rows"] == [{"n": 3}]


def test_future_matches_are_hidden(season_db):
    result = query_match_database(
        "SELECT match_id FROM matches ORDER BY match_id", db_path=season_db, before_date="2015-11-01"
    )
    assert [r["match_id"] for r in result["rows"]] == [1, 2]


def test_matchday_itself_is_hidden(season_db):
    # Preparing for the match on 2015-10-31: that match has not been played yet.
    result = query_match_database("SELECT COUNT(*) AS n FROM matches", db_path=season_db, before_date="2015-10-31")
    assert result["rows"] == [{"n": 1}]


def test_future_events_are_hidden_even_without_a_join(season_db):
    # The model forgot to filter by date: the server still hides the event of match 3.
    result = query_match_database(
        "SELECT COUNT(*) AS shots FROM events WHERE event_type = 'Shot'", db_path=season_db, before_date="2015-11-01"
    )
    assert result["rows"] == [{"shots": 1}]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM main.matches",
        'SELECT COUNT(*) FROM "main".events',
        "SELECT COUNT(*) FROM [main] . matches",
        "SELECT COUNT(*) FROM MAIN.matches",
    ],
)
def test_bypassing_the_views_with_main_prefix_is_rejected(season_db, sql):
    result = query_match_database(sql, db_path=season_db, before_date="2015-11-01")
    assert "main." in result["error"]


def test_column_named_like_main_is_not_rejected(season_db):
    # Only the schema prefix is blocked, not every word containing "main".
    result = query_match_database("SELECT 1 AS remains", db_path=season_db, before_date="2015-11-01")
    assert result["rows"] == [{"remains": 1}]


def test_invalid_date_returns_error(season_db):
    result = query_match_database("SELECT 1", db_path=season_db, before_date="1 Nov 2015")
    assert "Invalid simulated date" in result["error"]


@pytest.mark.skipif(not DEFAULT_DB_PATH.exists(), reason="StatsBomb DB not generated")
def test_real_db_only_107_matches_before_november():
    result = query_match_database(
        "SELECT COUNT(*) AS n, MAX(match_date) AS last FROM matches", before_date="2015-11-01"
    )
    assert result["rows"] == [{"n": 107, "last": "2015-10-31"}]
