# Forge contract

The interface every super-board script, skill and hook uses to reach a forge (GitHub or self-managed GitLab). It covers both forges. GitLab-only behaviour is in [gitlab.md](gitlab.md); the order of work is in [plan.md](plan.md). Why the module exists: [ADR 0001](../adr/0001-forge-module-with-github-shaped-schema.md). Words: [CONTEXT.md](../../CONTEXT.md).

## 1. The module

- Command: `.claude/bin/super-board-forge.py` (`scripts/` in this repo). Python, standard library only. Shell calls it as a command; Python can import it.
- One adapter file per forge sits beside it.
- Verbs name a job super-board needs. There is no raw API verb. Add a verb only when a real caller needs it.
- The verb comes right after the command name, before any flag, so a permission rule can match it: `super-board-forge.py change get 12 --config …`.
- On GitHub, the `gh` commands sent stay exactly as they are today. Existing tests stay green with their expectations unedited, except the two listed in [§11](#11-tests).
- `super-board-card.sh` and `super-board-github-read.py` stay as the inside of the GitHub adapter and are not rewritten. On a GitLab board they refuse and name the forge verb to use instead.

## 2. Verbs

| Verb | Job |
|---|---|
| `card list` | Every card with its column, in board order. `--item-list` picks the `gh project item-list` read on GitHub and does nothing on GitLab. With `--best-effort` GitHub reads at most 2,000 cards and leaves `url`, `id` and `assignees` null |
| `card status N` | The column of one card; 3 when it is not on the board |
| `card add N` | Put an issue on the board in the first column. Returns `{"id"}`, null on GitLab. On a shared board also `status`, the column it is in |
| `card move N <column>…` | Move a card already on the board. With `--id <card id>` it takes several columns and uses the first the board has, 3 when it has none; `--ids` passes the `ids` of `board inspect --columns`, plus `project` from `board inspect --id`, so they are not read again. On a shared board `--from <column>` says where the caller saw the card ([below](#shared-boards)) |
| `issue get N` | One issue |
| `issue list` | Issues by `--state` and `--label`. With `comments` it returns every open issue and its last 8 comments, for the dependency graph |
| `issue history` | Every issue, open and closed, with its body, for duplicate checks. No cap |
| `issue comments N` | All comments of an issue. On GitLab a comment inside a thread also has `reply_to`, the id of the first one |
| `issue create` | Create an issue |
| `issue edit N` | Replace the title or the body, for `super-board lint` |
| `issue comment N` | Post a comment; `--edit <id>` edits one in place |
| `issue label N` | Add and remove labels, never column labels |
| `issue claim N` | Take a card for this bot; 11 when lost. `--no-read-back` skips the check that nobody else is assigned (`super-board-run.sh`). Without a bot, claim and release do nothing |
| `issue release N` | Remove this bot's own claim, nobody else's |
| `issue close N` | Close an issue; `--dropped` marks it as intentionally not done |
| `change get N` | One change |
| `change list` | Changes by state; `--search <words>` for merged ones; `--head-prefix <p>` for the numbers of the open ones on branches that start with `p` |
| `change diff N` | The full diff, checked for completeness. `--meta <file>` passes the output of `change get` with the file list and counts, so they are not read again. On GitLab a diff that stays shorter than its file list is 69 with `{"reason": "diff_cut"}`, so one large change does not halt the board |
| `change create` | Open a change |
| `change ready N` | Take a change out of draft |
| `change body N` | Read or write the body; `super-board-pr-body.sh` calls it to rewrite one block |
| `change comment N` | Post a comment; `--edit <id>` edits one in place |
| `change note N` | Create or edit a note on a file (`--path`, `--sha`) or on its lines (`--line`, `--start-line`, `--side new\|old`), for author notes |
| `change threads N` | Author notes and review threads: place, ids, authors, whether resolved |
| `change resolve N <thread>` | Resolve one thread |
| `change approval N` | `{"headRefOid", "state", "issues"}` read in one piece: the start of the evidence the approval check needs. The rest is `issue comments` and `user permission` |
| `change mergeable N` | `{"mergeable", "reason"}`: whether the forge would accept a merge, and why not; on GitLab also `headRefOid`. Both are `null` on GitHub, which is not asked |
| `change merge N` | Squash-merge, pinned to a SHA. Called only by the merge gate |
| `change history --since <date> --max <n>` | Merged changes with their discussion, for `super-collect` |
| `change push` | Push the checked-out branch ([§7](#7-push-and-prune)) |
| `change prune <branch>` | Delete a remote branch |
| `run check` | Is there a halt file? |
| `run halt` | Write the halt file |
| `run resume` | Clear it after the checks for its reason |
| `run guard` | Check before a burst of calls. GitHub: what `sb_gh_guard_check` does today. GitLab: halt-file check only, no network |
| `run quota` | The `gh-quota-on-exit` line on GitHub; nothing on GitLab. Workers copy the output as is |
| `label ensure` | Create a routing label if missing |
| `repo get` | The repo this board uses |
| `repo raw-url --sha <sha> <path>…` | Image URLs pinned to a commit ([§8](#8-raw-image-urls)) |
| `user permission <user>` | A user's role on the repo |
| `auth status` | `{"login"}`: who the CLI works as; 66 when it is not logged in |
| `auth bot` | GitLab: create the bot, or issue it a new token. `--maintainer` gives that role instead of Developer; a role is never lowered. `--as <bot>`, on a shared board: which of `distributed.bots` this machine is; it also writes the machine's identity |
| `auth renew` | GitLab: renew the bot token |
| `board inspect` | Read-only check of everything that needs the network. Returns `login`, `role`, `expires_at`, `merge_role` (the least role that may merge into `base_branch`), `can_create_bot`, `problems` (each with `check`, `problem`, `fix`), `warnings` and `advice`; any problem exits 66 and still prints this. `--access` stops after the login, the project and the role. GitHub has only the three options below: without one it exits 64. `--columns` returns only `{"columns": [names], "ids": {"field", "options": {name: id}}}`; `ids` is null on GitLab. `--id` returns `{"id"}` of the board, null on GitLab. `--title <t>` returns `{"project": {"owner", "number"}}` of the board with that title, 3 when there is none, `{"project": null}` on GitLab |
| `board setup` | Create what the board is missing; safe to run again |
| `help --lane <lane>` | What a lane agent must know ([§6](#6-prose-prompts-and-permissions)) |

### Shared boards

Only on a GitLab board with `distributed.enabled: true`; [how to use it](../shared-board.md). Without it nothing here applies.

| Verb | Job |
|---|---|
| `lock list` | Every lock of the project: `[{"name", "state", "oid", "claim", "stale", "handle", "reason"}]` |
| `lock inspect` | One of them, by `--issue N` or `--target <branch>`; `ABSENT` when there is none |
| `lock probe` | Can the bot create, renew and delete a lock here? Only says what it would do without `--apply` |
| `lock recover` | For a Maintainer: give back the lock of a machine that died. Needs `--expected-oid` and `--reason`; changes something only with `--apply --old-worker-stopped <worker id>` |
| `claim take N` | Lock one issue for this session and assign the bot: `--run`, `--stage`, `--column`, `--head`. Prints `{"iid", "config", "claim_id", "run_id", "stage", "column", "change", "checkpoint"}`; `config` is the `--config` of every later call for this card |
| `claim stage <stage>` | Which lane works now |
| `claim checkpoint` | A note on the issue with what another machine needs to go on |
| `claim merge N --head <sha> --owner <pid>` | Lock the target branch, for the merge gate only |
| `claim merge-end` | Give that lock back. 79 while nobody knows whether the change was merged |
| `claim yield --column <c>` | Checkpoint, move, unassign, unlock |
| `claim release` | Unassign and unlock |

- Every write needs `--config`, and is sent only while the lock it belongs to is still ours.
- A write to a card the caller has not claimed takes that card's lock for this one write. `card move` then needs `--from`, or it is 66; `issue comment`, `issue label` and `issue close` take it when the caller has it. The column is read under the lock: when the card has left it, that is 11 with `{"state": "CHANGED"}`, and nothing is sent.
- The JSON of a refusal has a `state`: `BUSY` and `CHANGED` exit 11, `INVALID` 66, `DENIED` 69, `LOST` and `UNKNOWN` 79. A 79 with a `state` ends the work on that card, one without it halts the run.
- An assign, an unassign or a merge whose answer was lost, and which GitLab does not show, is `UNKNOWN`: the lock stays until a person has looked.

`super-qa` finding a board by its title stays inside the GitHub adapter. On GitLab it reads the board from the config.

## 3. Data

**Shape.** Output is JSON with GitHub-style field names, limited to the fields super-board uses today. The module documents that set. Data a forge does not have is `null`, never left out and never guessed. `get` and `list` take `--fields a,b`; a name outside the set exits 64.

| Object | Fields |
|---|---|
| Issue | `number title body url state stateReason labels comments assignees closed` |
| Change | `number ref title body url state labels comments headRefName headRefOid baseRefName mergeCommit files additions deletions changedFiles` |
| Repo | `nameWithOwner owner defaultBranchRef` |
| Card | the issue's `number title url labels assignees`, plus `type` (`Issue` or `PullRequest`), `status` (the column) and `id` (the card's own id; opaque). `assignees` is a list of `{login}`, empty when nobody is there; the wave planner leaves out a card that has one. GitLab returns `id: null` |

- States are `OPEN`, `CLOSED` and, for changes, `MERGED`.
- `stateReason` is `COMPLETED`, `NOT_PLANNED`, `REOPENED` or `null`.
- `ref` is how a person writes the change: `#12` on GitHub, `!12` on GitLab. Agents copy it as is, because `#12` on GitLab is an issue. `Closes #N` and `Refs #N` name issues and do not change.
- A repo name is one opaque string. No caller splits it into owner and name; on GitLab it can have several levels.
- Before B1 is written, check this table against the callers and add any field it misses. The callers decide the set, not this table.

**`change history`.** `collect_prs.py` calls it and keeps its own output unchanged: `source, repo, since, truncated, superReviewReports, prs[{number, title, url, mergedAt, author{login, bot}, comments[], reviews[], threads[{path, resolved, comments[]}]}]`. A change read only in part has `partial: true`, and the `prs` source is then `truncated`.

**`issue history`.** On GitHub it returns `stateReason: null`, because today's `gh` command does not read that field and must not change.

## 4. Exit codes

### The module

| Code | Meaning | What the caller does |
|---|---|---|
| 0 | Done | |
| 3 | Not found: issue, change, column, label, or a card not on the board | Handle it for that card |
| 11 | `issue claim` lost; on a shared board also a card that another machine holds, or that has changed | Normal. Leave the card for the next wave; no halt file |
| 64 | Called wrongly, or refused locally before anything was sent | Fix the call; the run goes on |
| 66 | Config: bad `forge`, conflicting configs, missing or bad token, wrong identity | Stop and fix the config |
| 69 | The forge returned an error or clearly refused | Handle it for that card; do not resend a write |
| 79 | Halted | Stop calling the forge. Keep claims, worktree, card and approval |

`change merge` returns 69 with JSON `{"reason": "head_moved" | "not_ready" | "no_permission"}` when GitLab clearly refuses, with `cause` naming what GitLab said (`draft`, `conflict`, …), and 79 when the outcome is unclear.

### The merge gate (`super-board-merge-gate.sh`)

| Code | Meaning | Route |
|---|---|---|
| 0 | Merged | Done |
| 2 | Verify failed | Rebase pass |
| 3 | The change was closed without a merge | Blocked |
| 4 | Lock timeout | Stay in Review |
| 5 | Conflict, or a rebase is needed | Rebase pass, then review the new SHA |
| 6 | Head moved | Fresh review |
| 7 | A person must merge | Human gate |
| 8 | Approval needed | Human gate |
| 9 | Readiness or configuration | Halt, leave the card where it is |
| **10** | **New, GitLab only: GitLab refuses the merge for a reason on this change** | **Blocked with the reason; the board goes on** |
| 64, 66, 79 | As above | As above |

Code 3 means different things in the two tables. Both stay, and each document says which command it means. Everything that reads gate codes must handle 10: `run.md`, `skills/super-review/SKILL.md`, `super-board-lane.sh`, `workflows/super-board-wave.js`.

Scripts with their own pinned codes keep them and map from the module: `super-board-status.py` keeps 67 for a failed forge read; `super-qa-file-bug.sh` and `super-review-file-refactor.sh` keep 71 (filed but not placed); `pr-shots.sh` keeps 70 for a remote that is not GitHub.

## 5. Errors, retries and the halt file

**Reads.** At most three tries, each checked for completeness (all pages, all files, counts that agree). After the third failure: write the halt file, exit 79. A permanent error, such as bad credentials or an invalid query, halts on the first try.

**Writes.** Check the halt file first. Never resend when the outcome is unclear; write the halt file and exit 79. Exceptions:

| Case | Rule |
|---|---|
| GitLab answered `429` | Nothing was written, so wait and resend once ([gitlab.md §8](gitlab.md#8-rate-limits)) |
| `change push` lost the connection | Compare the remote SHA, then resend at most once ([§7](#7-push-and-prune)) |
| `issue claim` is unclear | Counts as lost: exit 11, no halt, and the assignee is **not** removed |

**`--best-effort`**, for reads and writes: one try, neither checks nor writes the halt file, never waits, returns the error code. `super-board-status.py`, `super-board-stop.sh` (it must release cards while the board is halted), `cleanup-wt.py` and the `super-collect` history read need it. `change merge` and `change approval` reject it with 64.

**Halt file.** The name stays `github-halt.json` on both forges, in the main checkout's `.claude/super-board/`, shared by every worktree. After a `429` it also holds the limit's name and the time a retry is allowed. Only a person clears it, through `run resume`; the orchestrator never waits and resumes by itself.

| Halt reason | `run resume` on GitLab |
|---|---|
| `429` | Refuse before the retry time and print it. After it, rerun the failed read; if a write failed, call `GET /user` instead. No manual check needed |
| Any other failed read | Rerun that read |
| A write with an unclear outcome | A person compares by hand first, as on GitHub |

On GitHub, resume works as it does today.

## 6. Prose, prompts and permissions

- Shared prose and prompts call only `super-board-forge.py`; they never name `gh` or `glab`. There is one version for all forges.
- Agent prose keeps the word "PR". `writing-standard.md` gets one line: PR means change, which GitLab calls a merge request. Existing names (`super-board-pr-body.sh`, `prUrl`, config keys) stay. There is one PR body template.
- Forge-specific text (GraphQL prices, auth scopes, second account, review comment API) goes in `skills/super-board/references/forge/github.md` and `forge/gitlab.md`. An agent reads only the file of its forge.
- `help --lane <lane> --config <cfg>` prints the forge, how to name a change, which reference file to read, the lane's verbs, and what 64, 3 and 79 mean. It is the only source for this in both `super-board-wave.js` and `super-board-lane.sh`; the "Read shapes" table and `--kind` leave the prompts. The stop rules (79, 9, never resend a write) stay written in the prompts.
- Allowlist: one rule per verb, never `super-board-forge.py:*`, which would give every worker the right to merge. `change merge` is not in the basic set; it is granted separately, like `Bash(gh pr merge:*)` today. `auth bot` and `auth renew` are never in it. A new GitHub board needs no `gh …` rules for workers. Rules a user already has are not removed.
- The AGENTS.md block says: "NEVER merge directly (`gh pr merge`, `glab mr merge`, web button): merge gate only".
- Lane prompts keep the exact string "Never run bare gh pr merge", which `tests/test-codex-lane.sh` pins, and add `glab mr merge` right after it.
- `pr-security-review` replaces `Bash(gh pr view:*)` in `allowed-tools` with the rule for `super-board-forge.py change get`.
- The sub-agent cap reads "50 forge calls" on both forges. The 150-call worker cap stays GitHub-only.

## 7. Push and prune

| Work | Verb or command | Identity |
|---|---|---|
| Lanes and `ui-refine-loop` push a branch | `change push` | The bot when `bot_identity` is set, else the user's own git login |
| `cleanup-wt.py` deletes a remote branch | `change prune` | Same. On any error, keep the branch and go on |
| `git-sync`; creating the staging branch at onboard | plain `git push` | The user |
| Lane `fetch` and `ls-remote` | plain git | The user. `run` checks once with `ls-remote` at start and does not start if it fails |
| Commit author | `user.name`, `user.email` | Unchanged |

- `change push` pushes only the branch checked out in the given worktree, to the same name. No force flag.
- Exit 64 on a detached HEAD, and for `main`, `master`, the default branch, or the `base_branch` of any config. `change prune` refuses the same branches. The module checks this itself, because `guard-protected-push.py` reads only `git push` commands.
- Bad token: 66. No right, protected branch or non-fast-forward: 69, no resend; the lane writes the reason and moves the card to Blocked.
- Lost connection: read the branch's SHA on the remote. Same SHA means success. Otherwise resend once; if it is still unclear, 79.
- On GitHub both verbs send today's exact `git push` commands. `super-qa` uses two forms, `git push -u origin HEAD` and bare `git push`; pin each one before moving it.

## 8. Raw image URLs

`repo raw-url --sha <sha> <path>…` prints one URL per path. It works offline from the config and local git. `super-qa`, `ui-refine-loop` and bug tickets use it. Images are committed files, never uploads.

| Forge | URL |
|---|---|
| GitHub | `https://github.com/<owner>/<repo>/raw/<sha>/<path>`, the string used today |
| GitLab | `<gitlab.url>/<gitlab.project>/-/raw/<sha>/<path>` |

- The SHA must be a real commit that contains the file, else 64. A short SHA is expanded; special characters in the path are encoded.
- It does not check that the commit was pushed, because `pr-shots.sh` prints its table before the push. Prose keeps the rule: push, then post.
- Without a board config: works as today when `origin` is github.com; any other remote exits 66 and points to onboard. It never guesses GitLab.
- `pr-shots.sh` drops its own remote parsing and URL building. `tests/test-ui-refine-loop-setup.sh` stays unedited; it pins exit 70 for a non-GitHub remote, so the script turns the module's 66 into 70.
- Change the rule in `writing-standard.md` first, then `run.md`, `ticket-format.md` and the `super-qa` and `ui-refine-loop` skills. Filled-in examples (`acme/app`) stay.

## 9. Config

```json
{
  "forge": "gitlab",
  "gitlab": { "url": "https://gitlab.example.com", "project": "group/team/app" }
}
```

- `forge` is `github` or `gitlab`. Missing means `github`, forever. Anything else exits 66. It is never worked out from the remote at run time; onboard may guess it to make a suggestion.
- A GitLab board has no `project` block and does not use `repo.remote`. `repo.path` stays.
- `gitlab.project` is the full path. No numeric ID, and never a token.
- `gitlab.url` is `http(s)://host[:port][/subpath]`. A trailing slash is dropped. A user, token, query or fragment in it exits 66. HTTP to a host that is not loopback warns that the token travels in clear text.

**Finding the config** when the caller passes none:

1. `--config`.
2. `.claude/super-board/active`, if present. It is gitignored, so card worktrees do not have it.
3. The files in `configs/`, if they all name the same forge and repo.

Configs that disagree exit 66 and ask for `--config`. When they name the same forge, `--repo` answers the question too, and `run` verbs need no answer: the halt file belongs to the checkout. No config at all behaves like GitHub today. `cleanup-wt.py` treats an error here like a missing `gh`: it skips the change check and keeps the remote branch.

**One project, one config.** Two configs with the same `gitlab.url` and `gitlab.project` would share one board: `check` reports it and `run` refuses.

**Old configs.** `migrate-config` does not add `forge`. Moving a board from GitHub to GitLab means onboarding again.

**`check` works offline**: `forge` is valid, the `gitlab` block has the right shape, `glab` is installed, no duplicate project, and a warning when `origin` seems to point elsewhere (only a warning, because an SSH remote can have another host and port). What needs the network belongs to `board inspect`. `fix` writes nothing to GitLab.

**One remote parser**, behind `repo get`. GitHub: `repo.remote`, else `origin`. GitLab: `gitlab.project`.

## 10. Who may call a forge CLI

A test scans scripts, `skills/**`, `workflows/`, hooks and the prompts inside scripts. It fails on `gh`, `glab` or `git push` outside the adapters. The test itself lists the exceptions:

| Exception | Why |
|---|---|
| `get.sh`, the release workflow | Not part of a board |
| `super-board-gh-guard.sh`, `super-board-throttle.sh` | Inside of the GitHub path. Permanent |
| The old-board migration in `super-board-setup.py` | GitHub only |
| `references/forge/*.md` and the forge-specific parts of onboard | They describe one forge |
| Listed sentences that forbid a command | They must name it |
| `git push` in `git-sync` and in staging-branch creation | They act as the user |

`cleanup-wt.py` uses the module when it is there, and otherwise skips the change check.

## 11. Tests

**Contract suite.** One scenario runs against both adapters and covers only what they share: field names and types, `null` for missing data, codes 3, 64, 66, 69 and 79, the halt file, `--best-effort`. Forge-specific behaviour is tested per adapter.

**Proof that GitHub did not change.** Green tests are not enough: `tests/test-card.sh`, for example, only counts calls and greps a few arguments. Each caller moves in two commits:

1. Add a test that pins its full list of `gh` commands and arguments. It passes on the old code.
2. Move the caller to the module. The test still passes, unedited.

These pins stay for good. Only two existing expectations may change: `tests/test_run_allowlist.py` (the new allowlist) and the grader `evals/review-remembers/graders/loaded-prior.md`, which will read the fake `gh` log instead of matching the command the agent typed.

**Windows.** CI only adds a compile step for the module and its adapters, because `super-board-status.py` uses them.
