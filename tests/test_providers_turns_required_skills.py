"""A turn that names a required skill, driven end to end through `turns.run`.

Every case here runs the real admission path against `tests/samples/a-stand-in` — the same whole
adapter `test_providers_turns.py` drives — so "the brain never started" is proven by the absence of
the turn records a real launch always leaves (`instructions`, `sent`, …), never assumed from a mock.

Run directly: `python3 tests/test_providers_turns_required_skills.py`
"""

import json
import unittest

from fixtures_skills import a_published_catalog, a_skill

import support
from rundesk.agents import directory, records, requiring
from rundesk.channels import arriving
from rundesk.core import secrets
from rundesk.providers import kept, protocol, turns
from rundesk.providers import required_skills as skill_gate
from rundesk.skills import catalogs, grants, library, needs


class WithAGatedAgent(support.Isolated):
    """One agent, and a catalog holding a skill that needs nothing and one that needs Jira."""

    def setUp(self):
        super().setUp()
        self.agent = "ava"
        directory.made(self.agent, support.A_STAND_IN)
        library.where().mkdir(parents=True, exist_ok=True)
        source = a_published_catalog(self.home / "published", name="acme", skills=())
        for one in ("writing-plans", "jira"):
            a_skill(source / library.INSIDE / one,
                    needs={"JIRA_TOKEN": "an API token"} if one == "jira" else None)
        with catalogs.brought(str(source)) as coming:
            catalogs.installed(coming)

    def grant(self, address: str) -> grants.Grant:
        return grants.granted(self.agent, library.look_up(address))

    def require_standing(self, *names: str) -> None:
        records.stated(directory.records(self.agent),
                       {"required_skill_names": requiring.encoded(names)})

    def asking(self, said: str = "what changed today?", **also) -> turns.Request:
        landed = arriving.recorded(self.agent, "discord", "ops", "2207", said)
        return turns.Request(agent=self.agent, prompt=said, conversation=landed.conversation,
                             source=arriving.FROM_CHANNEL, place="ops", **also)


class AnAgentWithNoRequirement(WithAGatedAgent):
    def test_an_ordinary_turn_runs_as_before(self):
        got = turns.run(self.asking())
        self.assertEqual(kept.DONE, got.turn_status)

    def test_no_required_skills_record_is_written(self):
        got = turns.run(self.asking())
        kinds = [one["record_type"] for one in kept.list_turn_records(self.agent, got.turn)]
        self.assertNotIn(turns.REQUIRED_SKILLS, kinds)


class AMissingRequiredSkillRefusesBeforeTheBrain(WithAGatedAgent):
    def test_the_turn_is_failed_with_the_gates_own_code(self):
        got = turns.run(self.asking(required_skills=("writing-plans",)))
        self.assertEqual(kept.FAILED, got.turn_status)
        self.assertEqual(protocol.REQUIRED_SKILL_NOT_READY, got.failure_code)
        self.assertIn("writing-plans", got.failure_message)

    def test_the_brain_never_started(self):
        """A real launch always leaves `instructions` and `sent` turn records — see
        `test_providers_turns.py:test_what_it_did_is_written_in_the_order_it_happened`. Their
        absence, not a mock, is the proof nothing was launched."""
        got = turns.run(self.asking(required_skills=("writing-plans",)))
        kinds = [one["record_type"] for one in kept.list_turn_records(self.agent, got.turn)]
        self.assertNotIn(turns.INSTRUCTIONS, kinds)
        self.assertNotIn(turns.SENT, kinds)

    def test_no_reply_was_written_into_the_conversation(self):
        turns.run(self.asking(required_skills=("writing-plans",)))
        said = arriving.messages(self.agent, 1)
        answers = [one for one in said if one["author"] == arriving.BY_AGENT]
        self.assertEqual([], answers)

    def test_durable_evidence_names_exactly_what_was_missing(self):
        got = turns.run(self.asking(required_skills=("writing-plans",)))
        [record] = [one for one in kept.list_turn_records(self.agent, got.turn)
                    if one["record_type"] == turns.REQUIRED_SKILLS]
        found = json.loads(record["event_data"])["required_skills"]
        self.assertEqual([{"name": "writing-plans", "sources": ["assignment"], "held": False,
                          "verdict": skill_gate.MISSING, "said": "not granted to this agent",
                          "ready": False}], found)

    def test_the_turn_is_still_visible_by_rundesk_turns(self):
        """A refusal is a real, inspectable turn — never a silent no-op."""
        got = turns.run(self.asking(required_skills=("writing-plans",)))
        row = kept.get_turn(self.agent, got.turn)
        self.assertEqual("failed", row["turn_status"])


class ADoctorTroubledRequiredSkillAlsoRefuses(WithAGatedAgent):
    def test_granted_but_unconfigured_still_refuses(self):
        self.grant("acme/jira")
        got = turns.run(self.asking(required_skills=("jira",)))
        self.assertEqual(kept.FAILED, got.turn_status)
        self.assertIn("jira", got.failure_message)

    def test_configuring_it_lets_the_same_requirement_run(self):
        self.grant("acme/jira")
        secrets_before = turns.run(self.asking(required_skills=("jira",)))
        self.assertEqual(kept.FAILED, secrets_before.turn_status)
        secrets.stated(needs.named("JIRA_TOKEN", ""), "a-token")
        got = turns.run(self.asking(required_skills=("jira",)))
        self.assertEqual(kept.DONE, got.turn_status)


class AnUnrelatedTroubledGrantDoesNotBlock(WithAGatedAgent):
    def test_an_unnamed_troubled_grant_never_stops_the_turn(self):
        self.grant("acme/jira")  # held, unconfigured, never required
        got = turns.run(self.asking())
        self.assertEqual(kept.DONE, got.turn_status)


class AReadySkillAdmitsAndLeavesEvidence(WithAGatedAgent):
    def test_a_held_and_ready_required_skill_runs(self):
        self.grant("acme/writing-plans")
        got = turns.run(self.asking(required_skills=("writing-plans",)))
        self.assertEqual(kept.DONE, got.turn_status)

    def test_the_admitted_turn_still_carries_evidence_of_what_was_checked(self):
        self.grant("acme/writing-plans")
        got = turns.run(self.asking(required_skills=("writing-plans",)))
        [record] = [one for one in kept.list_turn_records(self.agent, got.turn)
                    if one["record_type"] == turns.REQUIRED_SKILLS]
        found = json.loads(record["event_data"])["required_skills"]
        self.assertEqual("writing-plans", found[0]["name"])
        self.assertTrue(found[0]["ready"])

    def test_the_directive_reaches_the_composed_prompt(self):
        self.grant("acme/writing-plans")
        got = turns.run(self.asking(required_skills=("writing-plans",)))
        [record] = [one for one in kept.list_turn_records(self.agent, got.turn)
                    if one["record_type"] == turns.INSTRUCTIONS]
        layers = {one["name"] for one in json.loads(record["event_data"])["layers"]}
        self.assertIn(turns.REQUIRED_SKILLS_ADDITION, layers)


class StandingAndAssignmentUnion(WithAGatedAgent):
    def test_a_standing_requirement_alone_gates_every_turn(self):
        self.require_standing("writing-plans")
        got = turns.run(self.asking())
        self.assertEqual(kept.FAILED, got.turn_status)

    def test_granting_the_standing_requirement_admits_it(self):
        self.require_standing("writing-plans")
        self.grant("acme/writing-plans")
        got = turns.run(self.asking())
        self.assertEqual(kept.DONE, got.turn_status)

    def test_standing_and_assignment_both_must_be_satisfied(self):
        self.require_standing("writing-plans")
        self.grant("acme/writing-plans")
        # The standing name is ready; the assignment names a second, ungranted one.
        got = turns.run(self.asking(required_skills=("jira",)))
        self.assertEqual(kept.FAILED, got.turn_status)
        self.assertIn("jira", got.failure_message)
        self.assertNotIn("writing-plans", got.failure_message)

    def test_a_name_required_both_ways_is_recorded_with_both_sources(self):
        self.grant("acme/writing-plans")
        self.require_standing("writing-plans")
        got = turns.run(self.asking(required_skills=("writing-plans",)))
        [record] = [one for one in kept.list_turn_records(self.agent, got.turn)
                    if one["record_type"] == turns.REQUIRED_SKILLS]
        found = json.loads(record["event_data"])["required_skills"]
        self.assertEqual(["standing", "assignment"], found[0]["sources"])


class GatewayReplacementStillEnforcesTheStandingRequirement(WithAGatedAgent):
    """`run_if` is the entry `_resumed` uses to replay a turn after a gateway restart or update.

    A lifecycle continuation carries no assignment-scoped skill of its own — it rebuilds a
    person-facing `Request` from the origin turn's own facts — so what has to keep holding is the
    agent's own **standing** declaration, read fresh inside `_admit` on every admission regardless
    of which entry point reached it. Proven here through the same entry point `_resumed` uses,
    rather than assumed from `run`'s own passing cases above.
    """

    def test_run_if_refuses_a_standing_requirement_exactly_as_run_does(self):
        self.require_standing("writing-plans")
        got = turns.run_if(self.asking(), admitting=lambda: True)
        self.assertIsNotNone(got)
        self.assertEqual(kept.FAILED, got.turn_status)
        self.assertEqual(protocol.REQUIRED_SKILL_NOT_READY, got.failure_code)

    def test_run_if_admits_once_the_standing_requirement_is_granted(self):
        self.require_standing("writing-plans")
        self.grant("acme/writing-plans")
        got = turns.run_if(self.asking(), admitting=lambda: True)
        self.assertIsNotNone(got)
        self.assertEqual(kept.DONE, got.turn_status)


if __name__ == "__main__":
    unittest.main()
