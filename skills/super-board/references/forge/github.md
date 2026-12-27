# GitHub: what only this forge does

Read this when the board is on GitHub and you need a detail that `super-board-forge.py` does
not settle for you. Everything you do goes through its verbs; `help --lane <lane>` lists yours.
Adding the robot's own account: [second-account.md](../second-account.md).

## The hourly budget

GitHub gives one login 5,000 GraphQL points an hour (15,000 for a GitHub App) and, separately,
5,000 REST calls. Every worker, the dispatcher and the person share the login's budget. The #381
worker storm (2026-05-21) drained it because nothing told workers to watch it.

GraphQL is charged in points, not requests: a query costs the nodes it *could* return, so one
nested connection multiplies. Measured 2026-10-04 with `rateLimit(dryRun:true){cost}` on gh 2.101
and a 131-card board, when a 3-card wave spent ~2,850 of 5,000 points (~950 a card) and the board
stalled for an hour:

| Verb | GraphQL points |
|---|---|
| `card move` | 1 (3 the first time an issue is seen) |
| `card status` · `card list` | 1 · ~1 per 100 cards |
| `issue get` · `change get` · `change list` · `change threads` · `change resolve` | 1 (threads: 1 per page) |
| `issue label` · `issue edit` · `issue release` · `change ready` · a comment with `--body` | ~2 (lookup + mutation) |
| `issue claim` | ~3 (it reads the assignees back) |
| `issue comments` · `change note` · a comment with `--body-file` or `--edit` | 0, they use REST |
| `card list --item-list` | 101 per 100 cards, **~203** on that board |

- Cards are cheap because the module caches the project, the Status field, its option ids and each
  issue's item id, shared across worktrees. `gh project item-list`, `field-list` (101 points, it
  fetches 100 items it never prints) and `view` belong to onboarding.
- When GraphQL is dry, comments still go through with `--body-file`. Moving a card, labels and
  releasing a claim wait for the reset.
- `gh api rate_limit` misreports the GraphQL budget; `run guard` reads GraphQL's own number. A
  call that fails on the limit outranks any reading: right after a reset the REST number has shown
  4999 while calls still failed.
- A 403, or a body with `secondary rate limit`: do not retry at once. Sleep 60 s, then
  `run guard 500` before you go on.

### The cap for one worker

A worker may make 150 calls. `super-board-gh-guard.sh` counts them for a script that sources it:

```bash
source .claude/bin/super-board-gh-guard.sh
sb_gh_budget_init 150      # calls this worker may make
sb_gh_budget_spend         # non-zero when they are used up
```

Used up: write a halt comment ("worker-budget exhausted, releasing claim") and exit. The orphan
scan and the reaper recover the lock, and the dispatcher tries again once the quota is back.

## Signing in

The login needs the scopes `repo`, `project`, `read:project` and `read:org`. When one is missing,
the person runs `gh auth refresh -s project,read:project,repo`. A lane agent never signs in.

## Claims

A claim is an assignee on the issue. An issue takes up to 10 assignees and adding one never fails
because another is there, so adding alone is not a lock. `issue claim` reads the list back, and on
anyone else's name it takes its own off again and exits 11. The planner leaves a card with an
assignee alone, a person or the bot, in every column.

## Pull requests

- GitHub does not merge a draft: auto-merge on a draft queues forever and never fires.
- Merged means `state` is `MERGED` and `mergeCommit` has a commit.
- GitHub's `mergeable: CLEAN` covers text conflicts only, so `change mergeable` answers null and
  the gate's own check in a scratch worktree decides.
- A comment's url ends in `#issuecomment-<id>`; `--edit` takes the id or the whole url.

## Notes and review comments

`change note` posts through the
[review-comment API](https://docs.github.com/en/rest/pulls/comments#create-a-review-comment-for-a-pull-request).

- Without `--line` it is a file comment (`subject_type: file`). With `--line` it is an inline
  comment; `--side old` is a deleted line (`LEFT`), `--side new` an added one (`RIGHT`).
- It posts one comment at a time and never submits a review, so it cannot approve, request
  changes, or send off a pending review that holds someone else's draft comments.
- `--edit` changes the text only. It cannot move a comment to another line or commit.
- An outdated comment has `outdated: true` and no `line` in `change threads`.

## CI that never started

Only for a board with `auto_merge_on_ci_budget_block: true`. This shows whether the checks of a
commit failed, or never started because the Actions budget ran out:

```bash
gh api repos/{owner}/{repo}/commits/<sha>/check-runs
```

It is the one call without a verb. Such a board also needs the permission rule
`Bash(gh api repos/{owner}/{repo}/commits/:*)`.
