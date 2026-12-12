"""Tool: query_match_database — runs agent-generated SQL against the StatsBomb SQLite DB.

Safety rules:
  * the database is opened read-only (nothing can be modified or deleted);
  * only a single SELECT / WITH statement is accepted;
  * at most `max_rows` rows are returned;
  * a query that runs longer than `timeout_s` seconds is stopped;
  * errors are returned as {"error": ...} instead of raising, so the agent can fix its SQL and retry.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

# Absolute path, so the tool works no matter which folder the MCP server is started from.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "processed" / "gptinho.db"
DEFAULT_MAX_ROWS = 50
DEFAULT_TIMEOUT_S = 10.0


def _validate_sql(sql: str) -> str | None:
    """Return an error message if the SQL is not allowed, otherwise None."""
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        return "Empty query."
    if ";" in cleaned:
        return "Only a single SQL statement is allowed."
    first_word = cleaned.split(None, 1)[0].upper()
    if first_word not in ("SELECT", "WITH"):
        return f"Only SELECT queries are allowed (got '{first_word}')."
    return None


def query_match_database(
    sql: str,
    db_path: Path | str = DEFAULT_DB_PATH,
    max_rows: int = DEFAULT_MAX_ROWS,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Execute a read-only SQL query and return {"columns", "rows", "row_count", "truncated"} or {"error"}."""
    error = _validate_sql(sql)
    if error:
        return {"error": error}

    db_path = Path(db_path)
    if not db_path.exists():
        return {"error": f"Database not found at {db_path}."}

    # mode=ro -> SQLite itself refuses any write, even if validation missed something.
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    # Stop queries that take too long: SQLite calls this handler periodically,
    # and a non-zero return value aborts the query.
    deadline = time.monotonic() + timeout_s
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)

    try:
        cursor = conn.execute(sql.strip().rstrip(";"))
        fetched = cursor.fetchmany(max_rows + 1)
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc):
            return {"error": f"Query took longer than {timeout_s:.0f}s and was stopped. Add filters or a LIMIT."}
        return {"error": f"SQL error: {exc}"}
    except sqlite3.Error as exc:
        return {"error": f"SQL error: {exc}"}
    finally:
        conn.close()

    truncated = len(fetched) > max_rows
    rows = [dict(r) for r in fetched[:max_rows]]
    columns = list(rows[0].keys()) if rows else []
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
    }
