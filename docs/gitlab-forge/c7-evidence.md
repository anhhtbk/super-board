# C7: evidence for the pull request

For the PR of `gitlab/c7-unlock` on the fork. Run on 2026-12-26 against GitLab CE 19.7.0 in Docker, with `glab` 1.139.0.

## Acceptance run

Project `sandbox/team/acceptance`, one bot (`acceptance-super-board`), real Claude Code lanes.

| Point of the plan | Result |
|---|---|
| 1. Ready to Done, merged by the robot | ✅ #1, !2 merged by the bot as `1b3d533` |
| 2. Waits for a person's `done`, then merges | ✅ #2, !1 merged as `0e9c785`. The first `done` went stale when QA pushed commits, and the gate asked again |
| 3. A refused card goes to Blocked | ✅ #5, !5. A required pipeline never ran (no runner). The gate waited 30 minutes without the lock, then exit 10 |
| 4. `stop`, then a new run | ✅ #4 was stopped while Building. The new run went on from the same branch and merged !4 |
| Screenshots in a real browser | ✅ #3, !3. All 8 images load for a signed-in user, before and after side by side |

The `done` in point 2 was typed by the agent running the test, signed in as `root`. It shows that the gate accepts a person's account, not that a second person was there.

## What the runs found, all fixed

- Workers claimed a card their dispatcher had already claimed, and gave it up.
- Calls left `__pycache__` in the installed folder, so the tree was no longer clean.
- `needs-you` and `loop:in-*` were not created by `board setup`.
- Pre-flight was handed the config's `repo` object as `--repo`, and the 404 halted the run.
- On a busy GitLab a change could not be opened right after its push. The live suite found this one; stopping Sidekiq reproduces it.

## Tests

Both on `9f96c9d`:

- `python3 tests/live/test_gitlab.py` · 19 tests OK in 518 s · of 20 claim races, 14 had one winner and none had two
- `bash tests/run-safety.sh` · exit 0, 76 suites
