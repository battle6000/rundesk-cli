"""The column that says a message arrived as read-only work, and what the records refuse about it.

**The step is additive and changes no row already there**: every message a release before it kept
was ordinary, and stays exactly as it was. **The constraint is the specification**: `access` holds
nothing or `read`, and the table refuses anything else. **The step is safe against an agent that
does not need it**, because `ALTER TABLE ADD COLUMN` has no `IF NOT EXISTS`.

Run directly: `python3 tests/test_agent_read_only_work_step.py`
"""

import sqlite3
import unittest

import support
from rundesk.agents import directory, migration, records
from rundesk.channels import arriving
from rundesk.core import paths

#: The step this suite is about, by the name the runner records it under.
THE_STEP = "0015_work_that_arrives_read_only"

#: The column it adds. Spelled here rather than imported: a step may not be imported by anything,
#: and a suite that read the name out of the file it tests would pass while the schema said otherwise.
THE_COLUMN = "access"


class WorkThatArrivesReadOnly(support.Isolated):
    """A real agent, made the way the product makes one — the schema is the shipped steps'."""

    def setUp(self):
        super().setUp()
        paths.agents().mkdir(parents=True, exist_ok=True)
        directory.made("ada", "a-stand-in")
        self.at = directory.records("ada")

    def columns(self):
        with records.reading(self.at) as conn:
            return [row[1] for row in conn.execute("PRAGMA table_info(conversation_messages)")]

    def rows(self, sql, *values):
        with records.reading(self.at) as conn:
            return [tuple(row) for row in conn.execute(sql, values)]

    def write(self, sql, *values):
        with records.writing(self.at) as conn:
            conn.execute(sql, values)

    def without_the_column(self):
        """Stand this agent where a release before this one left it: unstamped, and no column."""
        self.write("DELETE FROM migrations WHERE key >= ?", THE_STEP)
        self.write(f"ALTER TABLE conversation_messages DROP COLUMN {THE_COLUMN}")


class WhatTheStepAdds(WorkThatArrivesReadOnly):

    def test_a_fresh_agent_already_holds_it(self):
        self.assertIn(THE_COLUMN, self.columns())

    def test_an_agent_that_predates_it_has_it_after_being_carried(self):
        self.without_the_column()
        self.assertNotIn(THE_COLUMN, self.columns())
        self.assertIsNone(migration.carry_one("ada"))
        self.assertIn(THE_COLUMN, self.columns())
        self.assertEqual([(THE_STEP,)],
                         self.rows("SELECT key FROM migrations WHERE key = ?", THE_STEP))

    def test_running_it_on_an_agent_that_already_has_it_changes_nothing(self):
        self.write("DELETE FROM migrations WHERE key >= ?", THE_STEP)
        self.assertIsNone(migration.carry_one("ada"))
        self.assertEqual(1, self.columns().count(THE_COLUMN))
        self.assertEqual([], migration.outstanding(migration.recorded(self.at)))


class WhatItLeavesAlone(WorkThatArrivesReadOnly):

    def test_a_message_kept_before_it_stays_ordinary_and_is_still_recovered_as_one(self):
        self.without_the_column()
        self.write("INSERT INTO conversations (source, source_id, channel, created_at) "
                   "VALUES ('channel', '1180', 'discord', '2026-11-01T00:00:00Z')")
        self.write("INSERT INTO conversation_messages (conversation_id, author, author_id, body, "
                   "external_id, created_at) VALUES (1, 'user', '2207', 'hello', '8841', "
                   "'2026-11-01T00:00:00Z')")
        self.assertIsNone(migration.carry_one("ada"))
        self.assertEqual([(None,)], self.rows(f"SELECT {THE_COLUMN} FROM conversation_messages"))
        self.assertEqual([False], [one.read_only for one in arriving.pending_on_channels("ada", 9)])


class WhatTheRecordsRefuse(WorkThatArrivesReadOnly):

    def test_only_nothing_or_read_is_kept(self):
        arriving.recorded("ada", "discord", "1180", "2207", "hello", "8841")
        for refused in ("write", "READ", ""):
            with self.subTest(access=refused):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.write(f"UPDATE conversation_messages SET {THE_COLUMN} = ?", refused)
        self.write(f"UPDATE conversation_messages SET {THE_COLUMN} = 'read'")
        self.assertEqual([True], [one.read_only for one in arriving.pending_on_channels("ada", 9)])


if __name__ == "__main__":
    unittest.main()
