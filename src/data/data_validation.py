"""Data validation utilities for StatsBomb ETL and PDF/RAG ingestion pipelines."""

from __future__ import annotations

import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .db_schema import get_db_connection

if TYPE_CHECKING:
    from src.rag.chunker import TacticalChunk
    from src.rag.pdf_ingestion import ExtractedReport

logger = logging.getLogger(__name__)

_REQUIRED_CHUNK_METADATA_KEYS = {"source", "team", "opponent", "match_date", "scout"}


class DataValidationError(Exception):
    """Raised when critical ingestion data validation checks fail."""


@dataclass
class ValidationReport:
    """Structured summary of an ingestion validation stage."""

    stage: str
    records_checked: int
    records_valid: int
    records_invalid: int
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "is_valid": self.is_valid,
            "records_checked": self.records_checked,
            "records_valid": self.records_valid,
            "records_invalid": self.records_invalid,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _is_valid_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _is_non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_raw_matches(
    matches: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], ValidationReport]:
    """Validate raw StatsBomb match records before SQLite insertion."""
    if not isinstance(matches, list) or len(matches) == 0:
        report = ValidationReport(
            stage="raw_matches",
            records_checked=0,
            records_valid=0,
            records_invalid=0,
            errors=["Matches payload must be a non-empty list."],
        )
        return [], report

    valid_matches: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []
    seen_ids: set[int] = set()

    for idx, match in enumerate(matches):
        if not isinstance(match, dict):
            errors.append(f"Match at index {idx} is not a dictionary.")
            continue

        match_id = match.get("match_id")
        match_date = match.get("match_date")
        home_team = match.get("home_team") or {}
        away_team = match.get("away_team") or {}

        match_errors: list[str] = []

        if not isinstance(match_id, int) or isinstance(match_id, bool):
            match_errors.append(f"Match index {idx}: invalid or missing match_id ({match_id!r}).")
        elif match_id in seen_ids:
            match_errors.append(f"Duplicate match_id {match_id}.")

        if not _is_valid_date(match_date):
            match_errors.append(f"Match {match_id}: invalid match_date ({match_date!r}).")

        home_id = home_team.get("home_team_id") if isinstance(home_team, dict) else None
        home_name = home_team.get("home_team_name") if isinstance(home_team, dict) else None
        away_id = away_team.get("away_team_id") if isinstance(away_team, dict) else None
        away_name = away_team.get("away_team_name") if isinstance(away_team, dict) else None

        if not isinstance(home_id, int) or isinstance(home_id, bool) or not isinstance(home_name, str) or not home_name.strip():
            match_errors.append(f"Match {match_id}: invalid home_team metadata.")
        if not isinstance(away_id, int) or isinstance(away_id, bool) or not isinstance(away_name, str) or not away_name.strip():
            match_errors.append(f"Match {match_id}: invalid away_team metadata.")
        if isinstance(home_id, int) and isinstance(away_id, int) and home_id == away_id:
            match_errors.append(f"Match {match_id}: home_team_id and away_team_id cannot be identical ({home_id}).")

        home_score = match.get("home_score")
        away_score = match.get("away_score")
        if home_score is not None and not _is_non_negative_int(home_score):
            match_errors.append(f"Match {match_id}: invalid home_score ({home_score!r}).")
        if away_score is not None and not _is_non_negative_int(away_score):
            match_errors.append(f"Match {match_id}: invalid away_score ({away_score!r}).")

        if match_errors:
            errors.extend(match_errors)
            continue

        seen_ids.add(match_id)
        valid_matches.append(match)

    report = ValidationReport(
        stage="raw_matches",
        records_checked=len(matches),
        records_valid=len(valid_matches),
        records_invalid=len(matches) - len(valid_matches),
        errors=errors,
        warnings=warnings,
    )
    return valid_matches, report


def validate_raw_events(
    events: list[dict[str, Any]],
    match_id: int,
) -> tuple[list[dict[str, Any]], ValidationReport]:
    """Validate raw StatsBomb event records for a single match."""
    if not isinstance(events, list):
        report = ValidationReport(
            stage=f"raw_events:{match_id}",
            records_checked=0,
            records_valid=0,
            records_invalid=0,
            errors=[f"Match {match_id}: events payload must be a list."],
        )
        return [], report

    valid_events: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []
    seen_ids: set[str] = set()

    if len(events) == 0:
        warnings.append(f"Match {match_id}: event list is empty.")

    for idx, event in enumerate(events):
        if not isinstance(event, dict):
            errors.append(f"Match {match_id} event index {idx}: not a dictionary.")
            continue

        event_errors: list[str] = []
        event_id = event.get("id")
        if not isinstance(event_id, str) or not event_id.strip():
            event_errors.append(f"Match {match_id} event index {idx}: missing or invalid event id.")
        elif event_id in seen_ids:
            event_errors.append(f"Match {match_id}: duplicate event id {event_id}.")

        event_type = (event.get("type") or {}).get("name") if isinstance(event.get("type"), dict) else None
        if not isinstance(event_type, str) or not event_type.strip():
            event_errors.append(f"Match {match_id} event {event_id}: missing type.name.")

        team_info = event.get("team")
        team_id = team_info.get("id") if isinstance(team_info, dict) else None
        if not isinstance(team_id, int) or isinstance(team_id, bool):
            event_errors.append(f"Match {match_id} event {event_id}: missing or invalid team.id.")

        minute = event.get("minute")
        if minute is not None and not _is_non_negative_int(minute):
            event_errors.append(f"Match {match_id} event {event_id}: invalid minute ({minute!r}).")

        period = event.get("period")
        if period is not None and (not isinstance(period, int) or isinstance(period, bool) or period < 1):
            event_errors.append(f"Match {match_id} event {event_id}: invalid period ({period!r}).")

        if event_errors:
            errors.extend(event_errors)
            continue

        # Pitch coordinate check is a warning so slight StatsBomb boundary overshoots do not drop valid events.
        loc = event.get("location")
        if isinstance(loc, list) and len(loc) >= 2:
            x, y = loc[0], loc[1]
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                if not (0 <= x <= 120 and 0 <= y <= 80):
                    warnings.append(
                        f"Match {match_id} event {event_id}: out-of-bounds location ({x}, {y})."
                    )

        seen_ids.add(event_id)
        valid_events.append(event)

    report = ValidationReport(
        stage=f"raw_events:{match_id}",
        records_checked=len(events),
        records_valid=len(valid_events),
        records_invalid=len(events) - len(valid_events),
        errors=errors,
        warnings=warnings,
    )
    return valid_events, report


def validate_sqlite_database(
    db_path: Path | str,
    expected_min_teams: int = 1,
    expected_min_matches: int = 1,
) -> ValidationReport:
    """Validate post-ingestion SQLite database integrity, counts, and constraints."""
    path = Path(db_path)
    if not path.exists():
        return ValidationReport(
            stage="sqlite_database",
            records_checked=0,
            records_valid=0,
            records_invalid=1,
            errors=[f"SQLite database does not exist at {path}."],
        )

    errors: list[str] = []
    warnings: list[str] = []
    total_records = 0

    conn = get_db_connection(path)
    try:
        cur = conn.cursor()

        cur.execute("PRAGMA foreign_key_check;")
        fk_violations = cur.fetchall()
        if fk_violations:
            errors.append(f"Detected {len(fk_violations)} foreign key violation(s).")

        counts: dict[str, int] = {}
        for table in ("teams", "matches", "players", "events"):
            cur.execute(f"SELECT COUNT(*) FROM {table};")
            counts[table] = int(cur.fetchone()[0])
            total_records += counts[table]

        if counts["teams"] < expected_min_teams:
            errors.append(f"Expected at least {expected_min_teams} team(s), found {counts['teams']}.")
        if counts["matches"] < expected_min_matches:
            errors.append(f"Expected at least {expected_min_matches} match(es), found {counts['matches']}.")
        if counts["players"] == 0:
            errors.append("Players table is empty.")
        if counts["events"] == 0:
            errors.append("Events table is empty.")

        integrity_queries = [
            ("teams_null_name", "SELECT COUNT(*) FROM teams WHERE team_name IS NULL OR TRIM(team_name) = '';", "teams with empty team_name"),
            ("matches_null_date", "SELECT COUNT(*) FROM matches WHERE match_date IS NULL OR TRIM(match_date) = '';", "matches with empty match_date"),
            ("matches_negative_score", "SELECT COUNT(*) FROM matches WHERE home_score < 0 OR away_score < 0;", "matches with negative scores"),
            ("events_null_type", "SELECT COUNT(*) FROM events WHERE event_type IS NULL OR TRIM(event_type) = '';", "events with empty event_type"),
            ("events_negative_minute", "SELECT COUNT(*) FROM events WHERE minute < 0;", "events with negative minute"),
        ]

        invalid_rows = 0
        for _, sql, label in integrity_queries:
            cur.execute(sql)
            bad = int(cur.fetchone()[0])
            if bad > 0:
                invalid_rows += bad
                errors.append(f"Found {bad} {label}.")

        cur.execute(
            """
            SELECT m.match_id
            FROM matches m
            LEFT JOIN events e ON e.match_id = m.match_id
            WHERE e.event_id IS NULL;
            """
        )
        matches_without_events = [row[0] for row in cur.fetchall()]
        if matches_without_events:
            warnings.append(
                f"{len(matches_without_events)} match(es) have 0 associated events (e.g. {matches_without_events[:5]})."
            )
    finally:
        conn.close()

    return ValidationReport(
        stage="sqlite_database",
        records_checked=total_records,
        records_valid=max(0, total_records - invalid_rows),
        records_invalid=invalid_rows,
        errors=errors,
        warnings=warnings,
    )


def validate_extracted_reports(
    reports: list[ExtractedReport],
    db_path: Path | str | None = None,
) -> tuple[list[ExtractedReport], ValidationReport]:
    """Validate extracted PDF scouting reports and metadata before chunking/indexing."""
    if not reports:
        report = ValidationReport(
            stage="extracted_reports",
            records_checked=0,
            records_valid=0,
            records_invalid=0,
            errors=["No extracted scouting reports provided."],
        )
        return [], report

    known_teams: set[str] | None = None
    if db_path is not None and Path(db_path).exists():
        conn = get_db_connection(db_path)
        try:
            cur = conn.cursor()
            cur.execute("SELECT team_name FROM teams;")
            known_teams = {row[0] for row in cur.fetchall()}
        finally:
            conn.close()

    valid_reports: list[ExtractedReport] = []
    errors: list[str] = []
    warnings: list[str] = []

    for rep in reports:
        rep_errors: list[str] = []
        if len(rep.full_text.strip()) < 100:
            rep_errors.append(f"{rep.source_file}: extracted text too short ({len(rep.full_text.strip())} chars).")
        if not rep.team or rep.team == "Unknown":
            rep_errors.append(f"{rep.source_file}: missing or 'Unknown' team metadata.")
        if not rep.opponent or rep.opponent == "Unknown":
            rep_errors.append(f"{rep.source_file}: missing or 'Unknown' opponent metadata.")
        if not rep.fixture or rep.fixture == "Unknown":
            rep_errors.append(f"{rep.source_file}: missing or 'Unknown' fixture metadata.")
        if not rep.scout or rep.scout == "Staff":
            rep_errors.append(f"{rep.source_file}: missing or default 'Staff' scout metadata.")
        if not _is_valid_date(rep.match_date):
            rep_errors.append(f"{rep.source_file}: invalid match_date ({rep.match_date!r}).")

        if rep_errors:
            errors.extend(rep_errors)
            continue

        if known_teams is not None:
            if rep.team not in known_teams:
                warnings.append(f"{rep.source_file}: team {rep.team!r} not found in SQLite teams table.")
            if rep.opponent not in known_teams:
                warnings.append(f"{rep.source_file}: opponent {rep.opponent!r} not found in SQLite teams table.")

        valid_reports.append(rep)

    report = ValidationReport(
        stage="extracted_reports",
        records_checked=len(reports),
        records_valid=len(valid_reports),
        records_invalid=len(reports) - len(valid_reports),
        errors=errors,
        warnings=warnings,
    )
    return valid_reports, report


def validate_chunks(
    chunks: list[TacticalChunk],
    max_chunk_size: int = 1200,
) -> ValidationReport:
    """Validate chunked scouting report payloads before ChromaDB upsert."""
    if not chunks:
        return ValidationReport(
            stage="rag_chunks",
            records_checked=0,
            records_valid=0,
            records_invalid=0,
            errors=["No chunks produced from scouting reports."],
        )

    errors: list[str] = []
    warnings: list[str] = []
    seen_ids: set[str] = set()
    invalid_count = 0

    for idx, chunk in enumerate(chunks):
        chunk_errors: list[str] = []
        if not chunk.chunk_id or not chunk.chunk_id.strip():
            chunk_errors.append(f"Chunk index {idx}: missing chunk_id.")
        elif chunk.chunk_id in seen_ids:
            chunk_errors.append(f"Duplicate chunk_id {chunk.chunk_id!r}.")
        else:
            seen_ids.add(chunk.chunk_id)

        if not chunk.text or not chunk.text.strip():
            chunk_errors.append(f"Chunk {chunk.chunk_id!r}: empty text.")
        elif len(chunk.text) > max_chunk_size:
            warnings.append(
                f"Chunk {chunk.chunk_id!r}: length {len(chunk.text)} exceeds max_chunk_size={max_chunk_size}."
            )

        meta = chunk.metadata or {}
        for key in sorted(_REQUIRED_CHUNK_METADATA_KEYS):
            val = meta.get(key)
            if not isinstance(val, str) or not val.strip():
                chunk_errors.append(f"Chunk {chunk.chunk_id!r}: missing metadata key {key!r}.")

        if chunk_errors:
            invalid_count += 1
            errors.extend(chunk_errors)

    return ValidationReport(
        stage="rag_chunks",
        records_checked=len(chunks),
        records_valid=len(chunks) - invalid_count,
        records_invalid=invalid_count,
        errors=errors,
        warnings=warnings,
    )


def run_full_ingestion_validation(
    db_path: Path | str = "data/processed/gptinho.db",
    reports_dir: Path | str = "data/raw/scouting_reports",
) -> dict[str, Any]:
    """Run validation across SQLite database, PDF scouting reports, and RAG chunks."""
    from src.rag.chunker import chunk_all_reports
    from src.rag.pdf_ingestion import load_all_scouting_pdfs

    db_report = validate_sqlite_database(db_path)
    reports = load_all_scouting_pdfs(reports_dir, validate=False)
    valid_reports, pdf_report = validate_extracted_reports(reports, db_path=db_path)
    chunks = chunk_all_reports(valid_reports)
    chunk_report = validate_chunks(chunks)

    stages = [db_report, pdf_report, chunk_report]
    all_valid = all(stage.is_valid for stage in stages)

    return {
        "all_valid": all_valid,
        "stages": {stage.stage: stage.to_dict() for stage in stages},
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    summary = run_full_ingestion_validation()
    print(json.dumps(summary, indent=2))
    sys.exit(0 if summary["all_valid"] else 1)
