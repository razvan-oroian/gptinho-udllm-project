"""Unit tests for SQLite database schema and StatsBomb ingestion."""

import sqlite3
import pytest
from pathlib import Path
from src.data.data_validation import (
    validate_raw_events,
    validate_raw_matches,
    validate_sqlite_database,
)
from src.data.db_schema import init_db, get_db_connection

TEST_DB_PATH = "data/processed/test_gptinho.db"


@pytest.fixture(scope="module")
def db_conn():
    Path(TEST_DB_PATH).unlink(missing_ok=True)
    conn = init_db(TEST_DB_PATH)
    yield conn
    conn.close()
    Path(TEST_DB_PATH).unlink(missing_ok=True)


def test_schema_tables_exist(db_conn):
    cur = db_conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = {row[0] for row in cur.fetchall()}
    assert "teams" in tables
    assert "players" in tables
    assert "matches" in tables
    assert "events" in tables


def test_schema_indexes_exist(db_conn):
    cur = db_conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='index';")
    indexes = {row[0] for row in cur.fetchall()}
    assert "idx_events_match" in indexes
    assert "idx_events_team_type" in indexes
    assert "idx_events_player_pressure" in indexes
    assert "idx_matches_date" in indexes


def test_foreign_key_enforcement(db_conn):
    cur = db_conn.cursor()
    # Inserting player with non-existent team_id must fail when FK is enabled
    with pytest.raises(sqlite3.IntegrityError):
        cur.execute(
            "INSERT INTO players (player_id, player_name, team_id) VALUES (?, ?, ?);",
            (99999, "Ghost Player", 88888),
        )


def test_team_and_player_insertion(db_conn):
    cur = db_conn.cursor()
    cur.execute("INSERT INTO teams (team_id, team_name, country) VALUES (1, 'Liverpool', 'England');")
    cur.execute("INSERT INTO players (player_id, player_name, team_id, position) VALUES (10, 'Philippe Coutinho', 1, 'Attacking Midfield');")
    db_conn.commit()

    cur.execute("SELECT p.player_name, t.team_name FROM players p JOIN teams t ON p.team_id = t.team_id WHERE p.player_id = 10;")
    row = cur.fetchone()
    assert row[0] == "Philippe Coutinho"
    assert row[1] == "Liverpool"


def test_validate_raw_matches():
    valid_match = {
        "match_id": 1001,
        "match_date": "2015-10-31",
        "home_team": {"home_team_id": 1, "home_team_name": "Chelsea"},
        "away_team": {"away_team_id": 2, "away_team_name": "Liverpool"},
        "home_score": 1,
        "away_score": 3,
    }
    bad_same_team = {
        "match_id": 1002,
        "match_date": "2015-10-31",
        "home_team": {"home_team_id": 1, "home_team_name": "Chelsea"},
        "away_team": {"away_team_id": 1, "away_team_name": "Chelsea"},
        "home_score": -1,
        "away_score": 0,
    }
    duplicate_match = {**valid_match}

    valid, report = validate_raw_matches([valid_match, bad_same_team, duplicate_match])
    assert len(valid) == 1
    assert report.records_checked == 3
    assert report.records_valid == 1
    assert report.records_invalid == 2
    assert not report.is_valid


def test_validate_raw_events():
    events = [
        {"id": "ev-1", "type": {"name": "Pass"}, "team": {"id": 1}, "minute": 12, "period": 1, "location": [40.0, 20.0]},
        {"id": "ev-1", "type": {"name": "Pass"}, "team": {"id": 1}, "minute": 13, "period": 1},
        {"id": "ev-2", "type": {"name": "Shot"}, "team": {"id": 1}, "minute": -5, "period": 1},
        {"id": "ev-3", "type": {"name": "Carry"}, "team": {"id": 1}, "minute": 20, "period": 1, "location": [121.5, 40.0]},
    ]
    valid, report = validate_raw_events(events, match_id=1001)
    assert len(valid) == 2
    assert report.records_invalid == 2
    assert not report.is_valid
    assert len(report.warnings) == 1


def test_validate_sqlite_database_on_populated_db(db_conn):
    cur = db_conn.cursor()
    cur.execute("INSERT OR IGNORE INTO teams (team_id, team_name, country) VALUES (2, 'Chelsea', 'England');")
    cur.execute(
        """INSERT OR IGNORE INTO matches (
            match_id, competition_id, season_id, season_name,
            match_date, match_week, home_team_id, away_team_id,
            home_score, away_score
        ) VALUES (500, 2, 27, '2015/2016', '2015-10-31', 11, 2, 1, 1, 3);"""
    )
    cur.execute(
        """INSERT OR IGNORE INTO events (
            event_id, match_id, index_num, period, timestamp,
            minute, second, event_type, team_id, player_id
        ) VALUES ('ev-test-1', 500, 1, 1, '00:00:05.000', 0, 5, 'Pass', 1, 10);"""
    )
    db_conn.commit()

    report = validate_sqlite_database(TEST_DB_PATH)
    assert report.is_valid, f"Expected valid test DB, got errors: {report.errors}"
    assert report.records_checked >= 4
