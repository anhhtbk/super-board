# Forges

A forge is where the board, the issues and the pull requests live. super-board talks to it only
through `scripts/super-board-forge.py` (installed as `.claude/bin/super-board-forge.py`).

| `forge` value | Tested version | CLI | Sign-in | Board | Robot account |
|---|---|---|---|---|---|
| `github` | github.com | `gh` | `gh auth login`, then `gh auth refresh -s project,read:project,repo` | A GitHub Project | Optional: [a second account](../skills/super-board/references/second-account.md) |
| `gitlab` | GitLab CE 19.7.0, self-managed | `glab` 1.139.0+ | `glab auth login` with a token of scope `api` | An issue board with `status::*` labels | Recommended; onboard creates it |

What works differently on each, and what was not tried:
[GitHub](../skills/super-board/references/forge/github.md) ·
[GitLab](../skills/super-board/references/forge/gitlab.md).

## How the forge is picked

The `forge` key of the board's config decides. A config without it is on GitHub. Any other value
stops with exit 66. Onboard suggests a forge from `git remote` and saves the answer; a run never
guesses it from the remote.

A GitLab config names its project in place of the `project` and `repo.remote` keys:

```json
{ "forge": "gitlab", "gitlab": { "url": "https://gitlab.example.com", "project": "group/team/app" } }
```

A board runs in one place at a time. On GitLab it can also be shared by several machines, each with its
own bot: [One board, several machines](shared-board.md).

The installer itself is downloaded from GitHub, whichever forge the board is on.

## Tests

`bash tests/run-safety.sh` needs no network: `tests/fixtures/fake_glab.py` answers as GitLab did.
`python3 tests/live/test_gitlab.py` runs against a real GitLab; `tests/live/gitlab_case.py` says
what it needs. Run it before you open a PR that touches the GitLab adapter. A PR that touches the locks
of a shared board also needs `tests/live/test_gitlab_shared.py`; [how](../tests/live/README.md).
