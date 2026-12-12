"""Tool: get_database_schema — describes the SQLite database so the agent can write correct SQL.

The text contains each table's CREATE statement plus the allowed values of the categorical
columns of `events` (event_type, play_pattern, outcome, ...). Without these the model has to
guess spellings such as 'Dispossessed' or 'Ball Receipt*', and its SQL silently returns nothing.
"""

from __future__ import annotations

import sqlite3
from functools import lru_cache
from pathlib import Path

from .sql_tool import DEFAULT_DB_PATH

# Categorical columns of `events` whose distinct values are listed for the model.
CATEGORICAL_COLUMNS = ["event_type", "play_pattern", "outcome", "pass_height", "position"]

COLUMN_NOTES = """\
Notes:
- Losing the ball (turnover) = event_type 'Dispossessed' or 'Miscontrol'.
  'Ball Recovery' and 'Interception' mean WINNING the ball, not losing it.
- events.position is the player's position in that match; midfielders: position LIKE '%Midfield%'.
- events.under_pressure and events.counterpress are 0/1 flags.
- events.location_x / location_y are pitch coordinates (x: 0-120 towards the opponent's goal, y: 0-80).
- matches.match_date is a 'YYYY-MM-DD' string; events have no date, join matches on match_id to filter by date.
- Team names are full names, e.g. 'Manchester City', 'Leicester City', 'Tottenham Hotspur'.
- events.team_id is the team of the player performing the event: to count a team's events, filter
  events.team_id (a team plays both home and away, so do not filter only home_team_id or away_team_id)."""


@lru_cache(maxsize=4)
def get_database_schema(db_path: Path | str = DEFAULT_DB_PATH) -> str:
    """Return a text description of the tables, columns and categorical values."""
    db_path = Path(db_path)
    if not db_path.exists():
        return f"Database not found at {db_path}."

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        tables = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        parts = ["Tables:"]
        parts += [sql.strip() + ";" for _, sql in tables]

        if any(name == "events" for name, _ in tables):
            parts.append("\nAllowed values of categorical columns in `events`:")
            for col in CATEGORICAL_COLUMNS:
                values = [
                    row[0]
                    for row in conn.execute(
                        f"SELECT {col} FROM events WHERE {col} IS NOT NULL GROUP BY {col} ORDER BY COUNT(*) DESC"
                    )
                ]
                parts.append(f"- {col}: " + ", ".join(repr(v) for v in values))
            parts.append("\n" + COLUMN_NOTES)
        return "\n".join(parts)
    finally:
        conn.close()
