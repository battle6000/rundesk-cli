"""`0015`, which gives an agent a standing required-skill list and a delegation its own.

Two columns land in this one step: `config.required_skill_names`, the same nullable-JSON-array
shape `0007` gave `delegates_to`, and `delegations.required_skill_names`, added the same
conditional way `0011` added its own delegation-scoped provenance columns — asked about before
either is added, so carrying an agent already at this schema twice is the same as carrying it once.

Run directly: `python3 tests/test_agent_required_skills_step.py`
"""

import sqlite3
import unittest

import support
from rundesk.agents import directory, migration, records
from rundesk.core import paths

THE_STEP = "0015_the_skills_a_turn_may_not_begin_without"


class OneAgentsRequiredSkills(support.Isolated):
    """A real agent, made the way the product makes one — the schema is the shipped step's."""

    def setUp(self):
        super().setUp()
        paths.agents().mkdir(parents=True, exist_ok=True)
        directory.made("ava", "a-stand-in")
        self.at = directory.records("ava")

    def rows(self, sql, *values):
        with records.reading(self.at) as conn:
            return list(conn.execute(sql, values))

    def write(self, sql, *values):
        with records.writing(self.at) as conn:
            conn.execute(sql, values)

    def back_to_before(self, step):
        """Unstamp this step and every one after it, the way a real older agent stands."""
        self.write("DELETE FROM migrations WHERE key >= ?", step)

    def a_conversation_and_a_turn(self):
        with records.writing(self.at) as conn:
            conn.execute(
                "INSERT INTO conversations (source, source_id, created_at) VALUES (?, ?, ?)",
                ("terminal", "one", "2026-09-13T00:00:00Z"))
            conversation = conn.execute("SELECT id FROM conversations").fetchone()[0]
            conn.execute(
                "INSERT INTO turns (conversation_id, provider_name, access_mode, turn_status,"
                " created_at) VALUES (?, ?, ?, ?, ?)",
                (conversation, "a-stand-in", "work", "done", "2026-09-13T00:00:00Z"))
            turn = conn.execute("SELECT id FROM turns").fetchone()[0]
        return conversation, turn

    def a_delegation(self, **moving):
        conversation, turn = getattr(self, "_pointing", (None, None))
        if conversation is None:
            conversation, turn = self.a_conversation_and_a_turn()
            self._pointing = (conversation, turn)
        said = {"delegation_id": "del-1-aaaa", "to_agent": "bob",
                "parent_conversation": conversation, "parent_turn": turn,
                "created_at": "2026-09-13T00:00:00Z", "latest_at": "2026-09-13T00:00:00Z"}
        said.update(moving)
        names = ", ".join(said)
        holes = ", ".join("?" for _ in said)
        self.write(f"INSERT INTO delegations ({names}) VALUES ({holes})", *said.values())


class TheStandingColumn(OneAgentsRequiredSkills):

    def test_a_made_agent_has_run_it_and_requires_nothing_by_default(self):
        self.assertIn(THE_STEP, [one[0] for one in self.rows("SELECT key FROM migrations")])
        self.assertEqual([(None,)],
                         [tuple(one) for one in
                          self.rows("SELECT required_skill_names FROM config")])

    def test_an_agent_carried_forward_gains_the_column_with_no_invented_history(self):
        self.write("ALTER TABLE config DROP COLUMN required_skill_names")
        self.back_to_before(THE_STEP)

        self.assertIsNone(migration.carry_one("ava"))

        self.assertIn("required_skill_names",
                      [one[1] for one in self.rows("PRAGMA table_info(config)")])
        self.assertEqual([(None,)],
                         [tuple(one) for one in
                          self.rows("SELECT required_skill_names FROM config")])

    def test_only_null_or_a_json_array_may_be_stored(self):
        self.write("UPDATE config SET required_skill_names = '[\"writing-skills\"]'")
        for invalid in ("not json", '"writing-skills"', '{"name":"writing-skills"}'):
            with self.subTest(invalid=invalid), self.assertRaises(sqlite3.IntegrityError):
                self.write("UPDATE config SET required_skill_names = ?", invalid)

    def test_running_it_twice_keeps_what_an_owner_already_declared(self):
        self.write("UPDATE config SET required_skill_names = '[\"writing-skills\"]'")
        self.back_to_before(THE_STEP)

        self.assertIsNone(migration.carry_one("ava"))

        self.assertEqual(
            [('["writing-skills"]',)],
            [tuple(one) for one in self.rows("SELECT required_skill_names FROM config")],
            "a second run reset a standing declaration that was already there")


class TheDelegationColumn(OneAgentsRequiredSkills):

    def test_a_made_agent_has_run_it_and_the_column_is_nullable(self):
        self.a_delegation()
        self.assertEqual([(None,)], [tuple(one) for one in self.rows(
            "SELECT required_skill_names FROM delegations")])

    def test_an_agent_carried_forward_gains_it_without_losing_rows(self):
        self.a_delegation()
        self.write("ALTER TABLE delegations DROP COLUMN required_skill_names")
        self.back_to_before(THE_STEP)

        self.assertIsNone(migration.carry_one("ava"))

        self.assertIn("required_skill_names",
                      [one[1] for one in self.rows("PRAGMA table_info(delegations)")])
        self.assertEqual([("del-1-aaaa", None)], [tuple(one) for one in self.rows(
            "SELECT delegation_id, required_skill_names FROM delegations")])

    def test_running_it_twice_preserves_an_assignment_already_recorded(self):
        self.a_delegation()
        self.write("UPDATE delegations SET required_skill_names = '[\"writing-skills\"]'")
        self.back_to_before(THE_STEP)

        self.assertIsNone(migration.carry_one("ava"))

        self.assertEqual(
            [('["writing-skills"]',)],
            [tuple(one) for one in
             self.rows("SELECT required_skill_names FROM delegations")])


if __name__ == "__main__":
    unittest.main()
