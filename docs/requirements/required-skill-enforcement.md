---
id: RSK
name: A turn may not begin without a named skill, held and ready
last_verified: 2026-09-13
---

## What this is

An agent, or one turn's own assignment, can name a skill that must be held and doctor-ready before
that turn is admitted. Two closed sources declare one: an agent's own **standing** list
(`rundesk skills require`/`unrequire`) and a single turn's own **assignment**
(`ask --require-skill`, repeatable, or a delegation's own durable row). Every name either source
declares is validated through the same grammar a skill's own directory name has to pass
(`skills.library.skill_trouble`) before it is stored, and again by the gate itself at every
admission, so a value that reached the column some other way still fails closed. The admission gate
unions the distinct valid names from both sources, checks each against `skills.grants`/
`skills.doctor`, and refuses the turn — before it ever reaches a brain — if one is missing or
troubled, durably, with a reason an operator can act on. A name nobody required is unaffected: an
ordinary granted skill's own trouble stays informational.

**What "before it ever reaches a brain" does not claim.** The provider's own `--capabilities` probe
(`providers.adapters.capabilities`) runs earlier in admission for every turn, required skills or
not — existing, unrelated behavior this feature neither touches nor claims to prevent. Only the
turn's own conversation with a brain is what a refusal stops.

## Why it exists

- A workflow an owner has explicitly made a condition of running is never silently skipped because
  the skill behind it was revoked, never granted, or fell out of a doctor-ready state.
- A refusal is auditable rather than a turn that quietly ran without what it was told it needed —
  `rundesk turns` shows exactly which names were missing or troubled and why, on the exact turn.
- Declaring a requirement never claims more than it can prove: the gate verifies a skill is held and
  ready, never that a brain actually opened or followed it — the provider protocol this product
  drives exposes only target-free activity, and nothing here claims otherwise.

## Requirements

Evidence on every completed row names exact test methods in the current suite. The repository test
`test_every_completed_requirement_names_current_test_evidence` in
`tests/test_required_skills_requirements.py` keeps those citations discoverable when tests are
renamed or removed.

|  | ID | Requirement | Evidence |
|:--:|---|---|---|
| ✅ | R-RSK-1 | An agent's standing required-skill list is declared and withdrawn only through `rundesk skills require`/`unrequire`, stored as a closed nullable-JSON-array shape, and read back exactly as declared | `test_a_fresh_agent_standingly_requires_nothing`, `test_required_of_reads_back_what_was_stated`, `test_requiring_a_name_not_yet_granted_is_not_refused`, `test_a_second_required_name_is_added_beside_the_first`, `test_unrequiring_removes_only_the_named_one`, `test_unrequiring_a_name_never_required_is_refused`, `test_unrequiring_the_last_one_leaves_none`, `test_null_means_nothing_is_standingly_required`, `test_an_array_is_the_exact_ordered_set`, `test_not_json_fails_closed_rather_than_answering_nothing`, `test_a_json_object_is_not_the_closed_shape`, `test_a_blank_entry_fails_closed`, `test_a_non_string_entry_fails_closed`, `test_a_repeated_name_fails_closed` |
| ✅ | R-RSK-2 | `ask --require-skill <name>` is repeatable and names skills required for exactly one turn's own assignment; for a delegation, that assignment is durably recorded apart from the target agent's own standing configuration | `test_repeating_the_flag_requires_every_name`, `test_require_skill_is_recorded_as_this_delegations_own_assignment`, `test_no_require_skill_flag_records_nothing`, `test_a_blank_required_skill_refuses_before_either_delegation_write` |
| ✅ | R-RSK-3 | Before a provider is launched, the admission gate unions every distinct required name from the agent's standing declaration and the turn's own assignment, and refuses the turn if any named skill is not held or not doctor-ready | `test_the_turn_is_failed_with_the_gates_own_code`, `test_a_name_never_granted_is_missing`, `test_granted_but_unconfigured_still_refuses`, `test_a_standing_requirement_alone_gates_every_turn`, `test_standing_and_assignment_both_must_be_satisfied` |
| ✅ | R-RSK-4 | A refused turn never starts a provider | `test_the_brain_never_started`, `test_no_reply_was_written_into_the_conversation` |
| ✅ | R-RSK-5 | A refusal is a durable, inspectable turn: it carries a fixed rundesk-observed failure code and a message naming exactly what stood in the way, visible the same way any other settled turn is | `test_the_turn_is_still_visible_by_rundesk_turns`, `test_durable_evidence_names_exactly_what_was_missing`, `test_a_refusal_still_leaves_an_inspectable_turn`, `test_summary_names_only_what_is_in_the_way` |
| ✅ | R-RSK-6 | Every checked required name's provenance — standing, assignment, or both — is preserved in the turn's durable evidence, on both a refused and an admitted turn | `test_a_name_required_both_ways_is_recorded_with_both_sources`, `test_the_admitted_turn_still_carries_evidence_of_what_was_checked`, `test_a_standing_only_name_carries_one_source`, `test_an_assignment_only_name_carries_one_source`, `test_a_name_required_both_ways_is_checked_once_with_both_sources`, `test_evidence_carries_every_checked_name_its_sources_and_its_verdict` |
| ✅ | R-RSK-7 | An unrelated granted skill's doctor trouble never blocks a turn — the gate asks only about explicitly required names | `test_an_unrelated_held_and_troubled_skill_is_never_asked_about`, `test_an_unnamed_troubled_grant_never_stops_the_turn` |
| ✅ | R-RSK-8 | When every required name is held and ready, a bounded, non-optional instruction naming the required skills — never their bodies — is added to the composed prompt; no such directive is added when nothing is required | `test_the_directive_reaches_the_composed_prompt`, `test_nothing_required_adds_no_directive`, `test_the_directive_names_every_required_skill_and_not_its_body`, `test_no_required_skills_record_is_written` |
| ✅ | R-RSK-9 | A delegation's assignment-scoped required-skill names survive pickup and an `asked resume`, and the answering-side sweep reads them off the row itself rather than trusting a caller to have supplied them | `test_a_required_and_ungranted_skill_refuses_the_picked_up_turn`, `test_no_required_skill_names_runs_exactly_as_before`, `test_the_rows_own_required_skill_names_reach_answer_this`, `test_no_required_skill_names_reaches_answer_this_as_none`, `test_carrying_work_on_keeps_its_own_required_skill_names` |
| ✅ | R-RSK-10 | Standing and assignment-scoped required-skill storage are additive nullable columns; an agent or delegation row carried forward, or written before this release, reads back as nothing required rather than inventing history | `test_an_agent_carried_forward_gains_the_column_with_no_invented_history`, `test_running_it_twice_keeps_what_an_owner_already_declared`, `test_a_made_agent_has_run_it_and_the_column_is_nullable`, `test_an_agent_carried_forward_gains_it_without_losing_rows`, `test_running_it_twice_preserves_an_assignment_already_recorded`, `test_only_null_or_a_json_array_may_be_stored`, `test_required_skill_names_round_trips`, `test_no_require_skill_keeps_the_compatible_absent_assignment` |
| ✅ | R-RSK-11 | The gate applies identically whichever entry admits a turn, including the path a gateway replacement or lifecycle continuation resumes through — an agent's standing requirement is re-read fresh at every admission rather than propagated as separate state | `test_run_if_refuses_a_standing_requirement_exactly_as_run_does`, `test_run_if_admits_once_the_standing_requirement_is_granted` |
| ✅ | R-RSK-12 | Every required-skill name is validated through the canonical `skills.library.skill_trouble` grammar — for `skills require`/`unrequire` and for `ask --require-skill` alike — before it is durably stored; a name that fails the grammar however it reached the stored column still fails closed at the gate rather than being asked about as though it had already passed | `test_a_newline_shaped_name_is_invalid`, `test_a_heading_shaped_name_is_invalid`, `test_a_control_character_shaped_name_is_invalid`, `test_an_overlong_name_is_invalid`, `test_the_gate_never_asks_grants_about_an_invalid_name`, `test_an_invalid_name_required_only_as_an_assignment_still_fails_closed`, `test_one_invalid_name_does_not_hide_an_otherwise_ready_one`, `test_a_newline_shaped_name_is_refused_before_it_is_stored`, `test_a_heading_shaped_name_is_refused_before_it_is_stored`, `test_a_control_character_shaped_name_is_refused_before_it_is_stored`, `test_an_overlong_name_is_refused_before_it_is_stored`, `test_the_grammar_refusal_matches_library_skill_trouble_exactly`, `test_unrequiring_a_malformed_name_that_is_not_stored_says_it_is_not_a_valid_name`, `test_unrequiring_a_malformed_name_that_is_stored_still_removes_it`, `test_a_newline_shaped_name_is_refused_before_any_turn_is_written`, `test_a_heading_shaped_name_is_refused_before_any_turn_is_written`, `test_a_control_character_shaped_name_is_refused_before_any_turn_is_written`, `test_an_overlong_name_is_refused_before_any_turn_is_written`, `test_a_newline_shaped_required_skill_refuses_before_either_delegation_write`, `test_a_heading_shaped_required_skill_refuses_before_either_delegation_write`, `test_an_overlong_required_skill_refuses_before_either_delegation_write` |
| ✅ | R-RSK-13 | `providers instructions <agent> --turn <turn>` recomposes the exact required-skill directive a past admission added, from that turn's own durable evidence rather than today's configuration, preserving name order and matching fingerprint for both an admitted turn and one the gate refused; the wording never claims a refused turn was sent to, or ran on, a brain | `test_a_past_admitted_turns_required_skill_directive_recomposes_and_matches`, `test_a_gate_refused_turns_directive_recomposes_and_matches_with_truthful_wording`, `test_a_gate_refused_turn_whose_composer_has_since_changed_says_so_without_claiming_it_ran`, `test_provenance_and_name_ordering_reconstructs_exactly`, `test_absent_requirements_reconstruct_with_no_directive_at_all` |
| ✅ | R-RSK-14 | Declaring or withdrawing a standing requirement guards its whole read-decide-write with the same install lock turn admission takes, re-checking the agent exists inside that lock, so two concurrent declarations cannot lose an update and no turn is admitted against a policy change still in progress | `test_require_takes_the_install_lock`, `test_unrequire_takes_the_install_lock`, `test_a_declaration_already_in_flight_holds_off_a_second_one`, `test_no_lost_update_between_two_real_concurrent_declarations` |

## Open questions

- Whether a scheduled turn should be able to carry its own assignment-scoped required-skill
  declaration. Excluded from this phase by design: a scheduled turn has no `ask` invocation to carry
  one on, and only an agent's standing requirement applies to it today.
- Whether required-skill enforcement should ever verify more than "held and doctor-ready" — for
  example, that a provider actually opened a required skill's body during the turn. Deliberately out
  of reach for this phase: the provider protocol this product drives reports only target-free
  activity, so a stronger claim could not be proven without either widening that protocol or
  inferring from unreliable signals, and this contract does not claim what it cannot verify.
- Whether `rundesk skills doctor` should surface an agent's standing required-skill names beside its
  ordinary trouble listing, so an operator sees at a glance which findings are merely informational
  and which would gate a turn.
