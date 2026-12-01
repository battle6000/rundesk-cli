"""Whether one message that arrived is read-only work, kept beside the message itself.

A channel adapter may hand rundesk a message as **read-only work**: something to read and answer,
run in a turn that may change nothing. Max does it for a Reply draft and a custom Feed update. What
makes that a fact rather than a request is that it outlives the gateway that heard it. A gateway
that ends after recording a message and before a turn admits it leaves the row pending, and the
next gateway's sweep answers it; a sweep that could not tell a read-only row from any other would
run it with the whole machine available, which is exactly what the adapter asked rundesk not to do.

So `conversation_messages` gains `access`, read as a closed pair:

| `access` | What it means |
|---|---|
| `NULL` | an ordinary message, answered as every message before this release was |
| `'read'` | read-only work: only ever answered by a read-only turn |

**Every row already on disk is the first line of that table**, and nothing is back-filled: no
release before this one could hear read-only work, so *ordinary* is the truth about every row. The
`CHECK` arrives with the column and is satisfied by every one of them.

Imports nothing of rundesk's, never `executescript`, never ends the runner's transaction, and is
safe against an agent that does not need it.
"""

import sqlite3
from pathlib import Path
from typing import List

#: What is added to `conversation_messages`. Nullable, because *ordinary* is the answer for every
#: row that exists and for nearly every row that will; a second spelling of it would be a value a
#: reader has to be told about.
COLUMN = ("access", "TEXT CHECK (access IS NULL OR access = 'read')")


def carry(conn: sqlite3.Connection, where: Path) -> None:
    """Let a message say it is read-only work. Leaves an agent without that table.

    `where` is this agent's own directory. This step changes no files in it, and takes it because
    the contract every step is written to is the same one.
    """
    if "conversation_messages" not in _tables(conn):
        # Unreachable in the ordinary order, where `0003` has already laid the table down, and
        # checked anyway: a step never assumes the shape it starts from.
        return
    if COLUMN[0] in _columns(conn, "conversation_messages"):
        # `ALTER TABLE ADD COLUMN` has no `IF NOT EXISTS`, and a step has to be safe against an
        # agent that does not need it.
        return
    conn.execute(f"ALTER TABLE conversation_messages ADD COLUMN {COLUMN[0]} {COLUMN[1]}")


def _tables(conn: sqlite3.Connection) -> List[str]:
    """Which tables this agent has now."""
    return [str(one[0]) for one in
            conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()]


def _columns(conn: sqlite3.Connection, table: str) -> List[str]:
    """Which columns the literally named table has. `table` is never a caller's word."""
    return [str(one[1]) for one in conn.execute(f"PRAGMA table_info({table})").fetchall()]
