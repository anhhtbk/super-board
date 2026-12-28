# Live tests

These talk to a real GitLab. `tests/run-safety.sh` does not run them: run them by hand before
opening a PR that touches the GitLab adapter, and put the result in the PR.

```bash
python3 tests/live/test_gitlab.py                 # http://localhost:8929
SB_LIVE_GITLAB_URL=https://gitlab.test:8443 SB_LIVE_REMOTE=1 python3 tests/live/test_gitlab.py
```

- `glab` must be logged in to that server as an account that may create a project in
  the group `SB_LIVE_GROUP` (default `sandbox/team`; use a subgroup, so nested paths are covered). The tests use that
  login only to set things up; the verbs under test run with the token of a bot the tests create.
- Everything happens in one new project, `sb-live-<random>`, which is deleted at the end. Nothing
  else on the server is written to; the bot that onboarding makes is deleted with it. A run that was killed leaves its project behind: delete it by hand.
- A server that is not on this machine is refused unless `SB_LIVE_REMOTE=1` is set.

## A board several machines share

```bash
SB_LIVE_SHARED=1 SB_LIVE_GITLAB_URL=http://localhost:8929 SB_LIVE_GROUP=sandbox/team python3 tests/live/test_gitlab_shared.py
```

For a disposable GitLab CE only. Run it before a PR that touches the locks, the claims or the merge gate
of a shared board.

- Nothing has a default. Without all three variables it exits 64, says what is missing, and calls nothing.
  `gitlab.com` is always refused, and a server elsewhere needs `SB_LIVE_REMOTE=1`.
- The `glab` login must be a person's, with the Maintainer role in the group: the recovery test works as that person.
- It makes one `sb-live-<random>` project with two bots, and two clones with a HOME each. Each clone gives back
  only the locks it took itself; the project is deleted at the end.
- It races for 20 cards, and waits about two minutes for a lock to turn stale.
