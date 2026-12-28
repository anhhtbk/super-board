# Shared GitLab board: evidence

What was tested for the board that several machines share, and what was not. How to use it:
[shared-board.md](../shared-board.md).

## Live acceptance

**It has not been run.** No test of the shared board has talked to a real GitLab. The test exists and is
started by hand, on a disposable GitLab CE: [how](../../tests/live/README.md).

| `tests/live/test_gitlab_shared.py` | Result |
|---|---|
| Both bots make, renew and delete a lock | Not run |
| 20 races for one card, one winner in each | Not run |
| Two cards at once, each machine writes only to its own | Not run |
| The other machine goes on with the same change | Not run |
| One merge at a time into a branch | Not run |
| A person recovers the card of a dead machine | Not run |
| A lock starts no pipeline | Not run |

The first six were run once with 6 races against the offline stand-ins, to find mistakes in the test
itself. That says nothing about GitLab. The pipeline test has never run anywhere.

## Offline

Real `git` against temporary repositories, some over HTTP, and `tests/fixtures/fake_glab.py` in the place
of GitLab. Two machines are two clones on one computer, each with its own HOME, bot and identity.

| Test | What it shows | Suite | Rounds |
|---|---|---|---|
| T01 | Of two machines that create one lock at the same moment, one wins | `test_lock_core.py` Contention | 100 |
| T02 | Two machines with the same list work on two cards | `test_wave_claim.py` Take | 1 |
| T03 | Two machines claim one card at once: one gets it, the other writes nothing | `test_ownership.py` Taking | 5, both held at the push until both are there; the clones have different slugs |
| T04 | A card that changed since the plan is left alone | `test_wave_claim.py` Take, `test_ownership.py` Taking | 1 |
| T05 | A release waits for a write or a renewal that is under way | `test_lock_core.py` Holding | 1 |
| T06 | A lost answer is looked up, never guessed | `test_lock_core.py` LostAnswers, `test_lock_supervisor.py` | 1 |
| T07 | A refusal or an expired login is no lost race | `test_lock_core.py` Refusals, `test_lock_supervisor.py` | 1 |
| T08 | Once its supervisor is killed a worker may write nothing more; a stale lock stays taken | `test_lock_supervisor.py`, `test_lock_core.py` | 1 |
| T09 | Of two people who recover one lock, one does | `test_lock_core.py` Recovery, `test_lock_recover.py` TwoOperators | 5 |
| T10 | Stopping one machine leaves the other at work; a stale plan moves no card | `test_wave_claim.py` Stop, `test_ownership.py` AnotherCard | 1 |
| T11 | The next machine goes on at the same branch, change and commit | `test_wave_claim.py` Continue, `test_ownership.py` Handover | 1 |
| T12 | One merge at a time into a branch | `test_merge_lock.py` Race | 50 of the lock, 15 of two whole gates |
| T13 | A merge without an answer keeps both locks and is not sent twice, with the gate and with the command alone | `test_merge_lock.py` Unknown | 1 |
| T14 | With it off, nothing changes | `test_ownership.py` Alone, `test_shared_setup.py`, `test-install.sh`, `test-setup.sh`, `test-shared-backends.sh` | 1 |
| T15 | Lock names, and what may not be one | `test_lock_core.py` Names | 1 |
| T16 | A card stopped on one machine is finished on the other, through the wave script and the real merge gate. A stranded card that went on meanwhile is not put back | `test_wave_two_machines.py` | 1 |

T09's 5 rounds are those of `test_lock_recover.py`. Also covered:

| What | Suite |
|---|---|
| Backends that cannot hold a claim exit 78 before they claim | `test-shared-backends.sh` |
| The wave script passes each card its own claim | `test-wave-shared.sh` |
| The hook against raw pushes, also after the claim is lost, until its session has ended | `test_guard_shared.py` |
| An assign or unassign without an answer keeps the lock | `test_ownership.py` Taking, Ending |
| `max_workers` counts two clones of one machine together; 3 rounds of both asking at once | `test_wave_claim.py` Take |
| Setup, preflight and status | `test_shared_setup.py` |
| The live test refuses to start by accident | `test_live_shared_refusals.py` |

## Not covered

- A lane agent that goes on after its lock is lost. Its forge writes are refused, which is tested; the agent
  itself is told to stop and not killed, because it lives inside the person's Claude session. In T16 the
  agents are functions of the test.
- Repositories in SHA-256 format: not supported.
- Two real computers, with their own clocks and networks.
- How GitLab itself behaves under load, with its own hooks, push rules and mirrors.
- The CI and Jenkins samples in `shared-board.md`: from the documentation, not tried.
- Linux against a real GitLab, and Windows.

## Tests

On `398ffea`, macOS:

- `bash tests/run-safety.sh` · exit 0, 90 suites. Four of them (`test_visual_*.py`) skipped themselves: no Chrome on that machine
- `python3 tests/live/test_gitlab_shared.py` · not run
