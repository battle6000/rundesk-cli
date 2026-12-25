---
id: SAW
name: A due run held off by another command
last_verified: 2026-12-25
---

## What this is

A firing is admitted under the install's work-admission lock, which another command — an update, a
gateway restart — may hold for longer than a firing waits. A run that comes due then is kept due and
asked for again on each beat for a bounded time, starts once the lock is free and runs once, or is
written down as a failed run that names the reason.

## Why it exists

- A scheduled run that cannot start is the owner's business. One that was dropped without a line
  looks exactly like a schedule that never came due.
- A minute is due only once, so a run not started in its own minute is lost unless something keeps
  it.
- A run that started twice for one minute is worse than one that did not start, and the wait must
  not become a way to run twice.
- A lock that is never released must end in an answer, not in a run waiting for ever.

## Requirements

A ✅ names test methods in `tests/test_schedules_firing.py` observed to pass on 2026-12-25 on
`/usr/bin/python3` (3.9.6) and on Python 3.14.7. A ❌ is not a claim that the behavior is absent —
it is a claim that nothing here proves it.

|  | ID | Requirement | Evidence |
|:--:|---|---|---|
| ✅ | R-SAW-1 | A repeating run due while another command holds the install claims nothing, says once that it is waiting, and starts for its own minute once the lock is free, exactly once | `test_a_repeating_run_held_off_by_another_command_starts_once_it_is_free` |
| ✅ | R-SAW-2 | A one-time run held off the same way starts once the lock is free, exactly once, and is used up afterwards | `test_a_one_time_run_held_off_by_another_command_starts_once_it_is_free` |
| ✅ | R-SAW-3 | A run due again while it waits joins that wait: once free it starts once, claiming the latest minute it answers for, and not once per minute it was due | `test_a_run_due_again_while_it_waits_starts_once_and_not_twice` |
| ✅ | R-SAW-4 | A run still held off fifteen minutes after the minute its wait began is written down as failed for that minute, and the log and its report destination each say once `did not start` with the lock's reason; it never starts afterwards. This holds for a schedule due again on every beat: a new due minute never lengthens the wait, and a later minute after the failure runs on its own | `test_a_run_the_install_never_frees_is_written_down_as_failed_and_says_why`, `test_a_one_time_run_the_install_never_frees_is_written_down_as_failed`, `test_an_every_minute_run_held_past_the_bound_fails_once_and_a_later_minute_runs` |
| ✅ | R-SAW-5 | A gateway that stops while a run waits writes that run down as failed, saying the gateway stopped | `test_a_gateway_stopping_while_a_run_waits_writes_it_down_as_failed` |
| ✅ | R-SAW-6 | That a run is waiting is said once per occurrence: the next occurrence held off again says so again, and the reason given up with is the first wait's | `test_the_next_occurrence_held_off_again_says_again_that_it_is_waiting`, `test_a_run_the_install_never_frees_is_written_down_as_failed_and_says_why` |
| ✅ | R-SAW-7 | A held run whose `--until` passes before it can start is not started, repeating or one-time, and is written down as failed saying its `--until` passed, once in the log and once to its report destination | `test_a_repeating_run_whose_until_passed_while_it_waited_is_not_started`, `test_a_one_time_run_whose_until_passed_while_it_waited_is_not_started` |
| ✅ | R-SAW-8 | Two schedules held off together are settled each by its own wait: one past its bound fails and never starts, the other starts once for its own minute when the lock is free | `test_two_runs_held_together_are_settled_each_by_its_own_bound` |

## Open questions

- **A waiting run is held in the gateway's memory.** A gateway killed outright, or a machine losing
  power, leaves the `is waiting` line in the log and no outcome in the schedule's record — not
  `failed`, not a claim. The next gateway asks only whether a schedule is due now, so a one-time run
  whose moment has passed is not retried. Keeping the wait on disk was left out to keep the change
  small.
- **The first ask still waits in the beat.** A run's first ask, in its due minute, waits up to ten
  seconds as before; several schedules first held off in one beat each spend that. Only the asks
  after it are without waiting. No budget across schedules is set.
- **The bound is counted on the wall clock**, from the minute the wait began, the same clock that
  decides what is due. A clock stepped back lengthens the real wait by that much.
- **The fifteen minutes is fixed.** No owner asked for another value, and nothing lets one be set.
