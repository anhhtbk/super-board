# GitLab: what only this forge does

Read this when the board is on GitLab and you need a detail that `super-board-forge.py` does
not settle for you. Everything you do goes through its verbs; `help --lane <lane>` lists yours.
A "PR" in the skills is a merge request here. Tried on GitLab CE 19.7 (the Free features).
Setting up a board: [onboard-gitlab.md](../onboard-gitlab.md). A **shared board** is one with
`distributed.enabled: true`, run by several machines; without it nothing about locks applies.

## Differences

| On GitHub | On GitLab | What to do |
|---|---|---|
| The column is a project field | A `status::*` label on the issue | Do not rename these labels |
| Each board has its own order | One drag order for every board in the project | |
| An issue can be closed as "not planned" | Closed with the label `dropped` | Remove the label to allow the card again |
| A squash merge gives one commit | `merge` gives two, `ff` one | `ff` needs a rebase when the branch is behind |
| The quota can be read ahead | Only a refusal (429) says a limit was hit | Allowlist the bot, or use fewer workers |
| Reviews have a body | No such thing; `reviews: null` | |
| Anyone who can read the repo sees images | A Guest on a private project reads the issue but gets 404 for its images | Give the Planner role, which can also read the code |
| | The Approve button does not count | Reply `done` |

## Limits and untried

| Item | Status |
|---|---|
| Lines that start with `/` in a text for GitLab | GitLab would run them as quick actions; the module puts a space in front |
| A file name with both a space and a non-ASCII letter | GitLab gives no line list for any file of that change, so notes on a line can fail. A note on the whole file works |
| A change larger than GitLab shows in full | Its diff is cut short: a person merges |
| A merged change with more than 100 comments | `/super-collect prs` reads 100 of them and marks it `partial` |
| GitLab installed under a subpath | Only tried through a proxy that imitates one, including images while logged in |
| A CA in the system trust store | Not tried; `http.<url>.sslCAInfo` was |
| Client certificates (mTLS) | Not tried |
| HTTP throttles turned on by an admin | Docs only |
| Linux and Windows against a real GitLab | Not tried |
| Images after GitLab cleans up the repo, and in email | Not tried |
| Projects with 10,000 issues | Not tried |
| Push option `merge_request.auto_merge` | Docs only; the push hook refuses it |
| An admin changed the token prefix | `guard-key-literals.py` then catches only `token = "…"` |

## Rate limits

GitLab CE has no hourly quota, so `run guard` only checks for a halt and `run quota` prints
nothing: leave the `gh-quota-on-exit:` line out. What blocks is a limit per minute, per action and
user: 30 searches, 300 new issues, 300 comments.

On a refusal the module waits as long as GitLab asks (up to 90 s) and sends the call once more.
Refused again, it halts the run with exit 79 and names the limit. Do not retry. A person asks an
admin to put the bot on the allowlist of that limit, or lowers `max_workers`, and then resumes.

## Signing in

The person signs in with `glab auth login`, a token of scope `api`; `board inspect --access` prints
the exact command. The bot has its own token in `~/.config/super-board/`. An agent never signs in, and never reads or
prints a token.

| It says | The person runs |
|---|---|
| The bot's token ends within 30 days | `super-board-forge.py auth renew`, with the board stopped |
| It expired, was revoked, or is not on this machine | `super-board-forge.py auth bot` |
| Shared board: this machine has no identity yet | `super-board-forge.py auth bot --as <bot>`, with a bot no other machine uses |

## The bot

Without a bot, super-board works as the person: a `done` from an agent then looks like one from
them, no card is claimed, and only one run may work on the board. The bot is a service account of
the one project, with the Developer role. It needs Maintainer only when the target branch lets
nobody else merge. A shared board needs one bot per machine.

`change push` pushes as the bot. A plain `git push` pushes as the person, so never use it in a lane.

## Cards and claims

- An issue without a `status::*` label is not on the board. A closed one with such a label is Done.
- A closed card never moves out of Done; `card move` exits 64.
- An issue has one assignee, and that is the claim. `issue claim` exits 11 when anyone is there. In
  a race both sides can lose; the card waits for the next wave.
- The board leaves a card with an assignee alone. To hand it over, unassign it.
- A board runs in one place at a time, unless it is shared. Two machines with the same bot cannot be told apart.

## A shared board

- The claim is a lock branch, `sb-lock/v1/issue-<n>`; the assignee only shows it. `lock list` says who holds what.
- A write for a card needs that card's claim config, and checks the lock first. Exit 11: another machine
  has it. Exit 79 with `"state": "LOST"` or `"UNKNOWN"`: this card stops, the others go on.
- NEVER delete, take or move a lock, also not a stale one. A person runs `lock recover`.
- A lane started by hand and `/ui-refine-loop` hold no claim: their writes are refused.
- Creating an issue takes no lock, so two machines can file the same bug.

For the orchestrator: [run-workflow.md → Shared board](../run-workflow.md#shared-board). For people, with setup,
recovery and limits: `docs/shared-board.md` in the super-board repository.

## Merging

- The gate squashes, pins the reviewed commit, and never rebases or changes a project setting.
- On a shared board it also locks the target branch. Exit 4: that branch is busy or moved. The card stays in
  Review for the next wave.
- Gate exit 10: GitLab does not merge it: a draft, open threads, or a pipeline the project requires.
  Exit 5: a conflict, or a rebase is needed. Exit 9: the bot may not merge into the branch, or the
  project never squashes.
- A pipeline counts only when the project requires one. The gate waits up to 30 minutes for it,
  then exits 10. Auto DevOps on a project with no runner leaves every pipeline pending, so there each card ends in Blocked.
- When the project wants every thread resolved, the gate resolves super-board's own author notes
  that nobody answered. Any other open thread stops the merge.
- GitLab closes linked issues only on a merge into the default branch. `card move <n> Done` closes
  the card for any branch.

## Approval

A person who may merge into the target branch replies `done`, alone or in the thread of the
request. Another thread, a bot, or an edited comment does not count, and an edit of the request
voids it too. A new commit needs a new `done`.

## Notes and review comments

- `change note` without `--line` is a note on the file; with `--line` it is on that line, and
  `--side old` is a deleted one.
- Each note opens a thread of its own. It never approves anything.
- `--edit` changes the text only.
