"""Keep the standing and per-delegation required-skill names a turn is admitted against.

`config.required_skill_names` is an agent's own standing declaration: `NULL` preserves the
compatible default of none required, and a JSON array names the exact closed set — the same shape
`0007` gave `delegates_to`. `delegations.required_skill_names` carries the assignment-scoped names
one `ask --require-skill` handed to a single delegation, the same requested-vs-standing separation
`0011` gave a delegation's provider and model, so a pickup, an `asked resume`, and a row an older
release wrote each read the same durable fact rather than three different ones.

Imports nothing of rundesk's, never ends the runner's transaction, and is safe to run again.
"""

import sqlite3
from pathlib import Path
from typing import List

STANDING_REQUIRED_SKILLS = """
ALTER TABLE config ADD COLUMN required_skill_names TEXT
  CHECK (required_skill_names IS NULL OR
         (json_valid(required_skill_names) AND json_type(required_skill_names) = 'array'));
"""


def carry(conn: sqlite3.Connection, where: Path) -> None:
    """Add the standing column, and the delegation column where that table exists."""
    if "required_skill_names" not in _columns(conn, "config"):
        conn.execute(STANDING_REQUIRED_SKILLS)
    if ("delegations" in _tables(conn)
            and "required_skill_names" not in _columns(conn, "delegations")):
        conn.execute("ALTER TABLE delegations ADD COLUMN required_skill_names TEXT")


def _tables(conn: sqlite3.Connection) -> List[str]:
    """Which tables this agent has now."""
    return [str(one[0]) for one in
            conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()]


def _columns(conn: sqlite3.Connection, table: str) -> List[str]:
    """Which columns the literally named table has."""
    return [str(one[1]) for one in conn.execute(f"PRAGMA table_info({table})").fetchall()]
