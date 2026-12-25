---
id: SAW
name: A due run held off by another command
last_verified: 2026-12-24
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

A ✅ names test methods in `tests/test_schedules_firing.py` observed to pass on 2026-12-24 on
`/usr/bin/python3` (3.9.6) and on `python3` (3.14). A ❌ is not a claim that the behavior is absent —
it is a claim that nothing here proves it.

|  | ID | Requirement | Evidence |
|:--:|---|---|---|
| ✅ | R-SAW-1 | A repeating run due while another command holds the install claims nothing, says once that it is waiting, and starts for its own minute once the lock is free, exactly once | `test_a_repeating_run_held_off_by_another_command_starts_once_it_is_free` |
| ✅ | R-SAW-2 | A one-time run held off the same way starts once the lock is free, exactly once, and is used up afterwards | `test_a_one_time_run_held_off_by_another_command_starts_once_it_is_free` |
| ✅ | R-SAW-3 | A run due again while it waits starts once, not once per minute it was due | `test_a_run_due_again_while_it_waits_starts_once_and_not_twice` |
| ✅ | R-SAW-4 | A run still held off fifteen minutes after its minute is written down as failed for that minute, and the log and its report destination each say once `did not start` with the lock's reason; it never starts afterwards | `test_a_run_the_install_never_frees_is_written_down_as_failed_and_says_why`, `test_a_one_time_run_the_install_never_frees_is_written_down_as_failed` |
| ✅ | R-SAW-5 | A gateway that stops while a run waits writes that run down as failed, saying the gateway stopped | `test_a_gateway_stopping_while_a_run_waits_writes_it_down_as_failed` |
| ✅ | R-SAW-6 | That a run is waiting is said once per occurrence: the next occurrence held off again says so again, and the reason given up with is the first wait's | `test_the_next_occurrence_held_off_again_says_again_that_it_is_waiting`, `test_a_run_the_install_never_frees_is_written_down_as_failed_and_says_why` |

## Open questions

- **A waiting run is held in the gateway's memory.** A gateway that is killed outright, rather than
  stopped, loses it without a line: the next gateway asks only whether a schedule is due now. Keeping
  it on disk was left out to keep the change small.
- **The fifteen minutes is fixed.** No owner asked for another value, and nothing lets one be set.
