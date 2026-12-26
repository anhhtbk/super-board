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
