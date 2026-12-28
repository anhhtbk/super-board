# GitLab behaviour

How super-board works on self-managed GitLab CE, Free tier. The shared interface is in [contract.md](contract.md); the order of work is in [plan.md](plan.md).

**Minimum versions:** GitLab 19.7.0, `glab` 1.139.0 (the first with `glab api --jq`, per its release notes).

**How to read the claims.** Everything stated about GitLab, `glab` or git was tried on a CE 19.7.0 instance with `glab` 1.141.0 and git 2.54.0 on macOS, unless it says *docs only* or *not tried*.

**Guiding rule.** Where the Free tier cannot match GitHub: merging and approval stop with a clear error. Everything else uses the nearest equivalent, and the difference is documented.

## 1. Calling GitLab

**Per call, never saved.** The adapter sets these on each `glab` call:

| Variable | Value |
|---|---|
| `GITLAB_HOST`, `GLAB_API_PROTOCOL` | From `gitlab.url`. `GITLAB_HOST=http://…` alone does not change the protocol |
| `GITLAB_SUBFOLDER` | The subpath, when `gitlab.url` has one |
| `GLAB_CA_CERT` | See "Internal CA" below |
| `GITLAB_TOKEN` | From the bot's token file, when `bot_identity` is set |
| `GLAB_NO_PROMPT=1`, `NO_COLOR=1` | So a script never hangs or reads colour codes |

**Internal CA.** Run `git config --type=path --get-urlmatch http.sslCAInfo <gitlab.url>` and pass the result as `GLAB_CA_CERT`. If git names no CA, pass nothing and let both tools use the system store. Never set `GLAB_SKIP_TLS_VERIFY`. The CA path is not in the board config, because it differs between machines. `board inspect` reports a certificate error separately from a lost connection, with the command for the user to run: `git config --global http.<url>.sslCAInfo <file>`. This applies even when `origin` is SSH.

**Field mapping.** `iid` → `number`, `description` → `body`, `web_url` → `url`, `sha` → `headRefOid`, `source_branch` → `headRefName`, `target_branch` → `baseRefName`, `opened|closed|merged` → `OPEN|CLOSED|MERGED`. Labels are plain strings. `merge_commit_sha` is an empty string before the merge. File list and line counts come from GraphQL `diffStats` and `diffStatsSummary`.

**Traps**

- `glab api --hostname` takes no port; use the variables above.
- Address the project by its encoded full path or `:fullpath`, never `:namespace/:repo`, which breaks on nested groups.
- `glab mr create` fails when `origin` is SSH on another port, even with `-R`. Create merge requests with `glab api -X POST projects/<encoded path>/merge_requests`. No adapter call may depend on the repo's remotes.
- `glab issue board view` hangs without a terminal.
- `glab mr note create` makes a resolvable note by default. Ordinary comments must not be resolvable, or they block merges in projects that require resolved threads.
- `glab api --paginate` prints one array per page, one after the other. A page holds at most 100 items.
- GraphQL `--paginate` follows the **first** `pageInfo` in the response and stops early without an error. Put the outer `pageInfo` before `nodes` and do not nest another one. It needs `$endCursor: String`.
- In GraphQL, `iid` is a string.
- GraphQL complexity is capped at 250 for a normal user or bot, 300 for an admin. Test every query as the bot. Going over returns HTTP 200 with `errors`.

**False success: read back after writing.** Each row needs an offline test.

| Case | What happens |
|---|---|
| `issue update -a +user` on an assigned issue | Prints "✓ assigned", exit 0, nothing changes |
| `issue update -a -user` for someone not assigned | Prints "✓ unassigned", exit 0 |
| Adding a label that does not exist | GitLab creates it, without a word |
| Merging with `squash=true` under `squash_option: never` | HTTP 200, but every loose commit lands |
| GraphQL `--paginate` with a nested `pageInfo` first | One page, exit 0 |

**A renamed project.** On the old path, REST reads still return 200, REST writes return 405, and GraphQL returns `project: null`. `board inspect` compares `gitlab.project` with `path_with_namespace` and prints the new path.

## 2. Board and columns

The issue's label is the only source of truth for its column ([ADR 0002](../adr/0002-gitlab-columns-are-labels.md)). One project has one board.

**Labels:** `status::backlog`, `status::ready`, `status::building`, `status::qa`, `status::review`, `status::blocked`, and `status::done`. Fixed, lowercase, not configurable. Any other `status::*` label is ignored. The adapter leaves column labels out of `labels`, so `qa`, `bug` and `feature` keep only their routing meaning.

**Reading a column.** Each row needs an offline test.

| Issue | Column labels | Result |
|---|---|---|
| Open | none | Not on the board (exit 3) |
| Open | one of the six open columns | That column |
| Open | `status::done` | Backlog, with a warning |
| Closed | any, even a stale `status::review` | Done |
| Closed | none | Not on the board (exit 3) |
| Open | two or more | The label added last, then the rows above |

"Added last" means the highest ID in `resource_label_events`, not `created_at`, which was seen out of order.

**Moving**

- One `PUT` adds the new label and removes the other column labels. Never put the new label in the remove list: GitLab would remove it too.
- Read back after writing. If several column labels are left, keep the one added last and remove the rest. In 19 of 20 races, two labels were left. Reads work out the column but never write.
- `card add` puts the first column's label on an issue that is not on the board.
- `card move N Done` adds `status::done` and closes the issue in the same request.
- Moving a closed card anywhere but Done is refused and never reopens it, so a slow agent cannot bring back a merged card. Exit 64, "card is Done", nothing written, no halt.
- A missing column label exits 3. Only `board setup` creates column labels.

**Other labels.** `issue label` and `issue create` check that each label exists and exit 3 if not. `label ensure` refuses `status::*`.

**Dropped cards.** GitLab has no close reason. The label `dropped`, added in the request that closes the issue, reads as `stateReason: NOT_PLANNED`. It counts only while the issue is closed; without it the reason is `null`.

**The issue board** has six lists, Backlog to Blocked; GitLab's own Closed list is Done. It is only a view: editing or deleting it does not affect a run. Merge requests with column labels are ignored.

**Order** within a column is `relative_position`, the drag order, which all boards in the project share. GraphQL `issues(or: {labelNames: […]}, sort: RELATIVE_POSITION_ASC)` returns open and closed issues in one query (tried with four cards; paging not tried).

## 3. Claims

Free allows one assignee, and a plain assignment silently replaces the current one. So `issue claim` does this:

1. Read. Any assignee, even this bot, means lost.
2. Assign with GraphQL `issueSetAssignees` in mode `APPEND`. Never use `PUT assignee_ids`.
3. Ignore the response and read again. It is won only if the list is exactly `[me]`. If someone else is there too, remove yourself: lost.

Lost is exit 11. Both sides losing is normal; the card waits for the next wave. If step 2 is unclear (HTTP 500, lost connection), it is lost **and the assignee is left alone**, because it may be the winner's claim; the startup sweep handles leftovers. In 80 races between two accounts, both never won.

- Claim first, then move the card.
- **Only a bot claims.** On a personal account `bot_identity` stays empty: no claim, no sweep, and only one orchestrator may run.
- **A board runs in one place at a time.** Two machines on one bot cannot be told apart, and the startup sweep removes the other machine's claims. The exception is a board with `distributed.enabled: true`, where every machine has its own bot and a lock per card: [ADR 0004](../adr/0004-gitlab-shared-board-lock-is-a-git-ref.md), [how to use it](../shared-board.md).
- The board does not touch a card that has an assignee. To hand it to the board, unassign it. `run` prints how many cards it skipped for this.
- If a person assigns a card to themselves while an agent works on it, the current wave finishes, possibly including the merge. `super-board stop` stops it at once. `change merge` does not check who is assigned. On a shared board it does check the locks: it needs the claim of the issue and the merge lock of the target branch, and sends nothing without both (66, or 79 when one is lost).
- `issue release` uses `REMOVE` with the bot's own name, so it is safe to repeat. It runs at the end of a wave for every card, closed ones included; in `super-board stop`, with `--best-effort`; and in the startup sweep. A run that halts with 79 keeps its claims.

## 4. Merging

**The merge.** The gate sends the reviewed `sha`, squash and source-branch removal, with auto-merge off. It never calls the rebase API and never edits project settings.

- `merge_method: merge` is recommended and gives two commits: the squash and the merge commit.
- `ff` is accepted. A branch that is behind exits 5, is rebased in Build, and its new SHA is reviewed again.

**When GitLab will not merge.** Checked twice: at the start, and right before migrations. Each row needs an offline test. The gate prints `forge-refused: <reason> — <what>` with exit 10.

| Cause | Gate exit |
|---|---|
| Conflict, or a rebase is needed | 5 |
| Draft, unresolved threads, or a required pipeline that is red, missing or timed out | 10 |
| No right to merge, or `squash_option: never` | 9 |
| Unknown state, or unclear whether it merged | 79 |

- HTTP answers from the merge call: 401 means no right to merge, 405 not ready, 409 the SHA does not match. `detailed_merge_status` gives the reason but is updated a little later.
- That status ignores the caller's rights; read `user.can_merge` for those.
- The status names only the first failing check. When that is our own author notes, `mergeabilityChecks` (GraphQL) shows what stands behind them, before anything is resolved.

**Pipelines** follow the project's settings; super-board adds no rule. If a pipeline is required and running, wait up to 30 minutes, **before** taking the merge lock. The wait holds nothing and has sent nothing, so on a host that ends long commands (Claude Code: 10 minutes in the foreground) the gate runs in the background or is started again. That is a new GitLab-only step ahead of the lock. In a project that does not require pipelines, a change with a failed one merges.

**Safety six.** If any of these is not certain, the gate stops. Each needs at least one offline test that refuses and proves no merge was sent. Items 2 and 6 show only after sending, so their tests prove that super-board halts and does not resend.

1. The merged SHA is the reviewed SHA.
2. The squash really happened. If `squash_commit_sha` is `null` after the merge, exit 79 and do not resend.
3. The approver is a real person with enough rights.
4. The request and the `done` are unedited and match the SHA and scope.
5. Every comment, label, file and diff was read. If GitLab cut the diff short, a person merges (exit 7).
6. It is known for certain whether the change merged.

**Author notes** stay open. Only if the project requires resolved threads, the gate resolves them right before merging, and only notes super-board wrote that nobody answered: every comment in the thread is by this login and carries the author-note marker. It touches no other thread; an open one refuses the merge.

**Linked issues.** Use `closes_issues`. That list is empty when the target is not the default branch, and for a few seconds after opening, so `Closes #N` in the body always counts too. `card move N Done` closes the issue.

**A person merges into a non-default target.** GitLab does not close the issue, so nothing moves the card. Between waves, the orchestrator's reconcile step runs `card move N Done` for each card in Review whose change is merged.

## 5. Approval

Only a `done` comment counts, after a request that names the exact SHA and scope ([ADR 0003](../adr/0003-gitlab-approval-is-a-comment.md)). The Approve button never counts. If someone pressed it and there is no `done`, the gate says so.

- **Approver:** a role that can merge into the target branch, read from its protected-branch rule, and at least Developer. Of several matching rules the most open one wins, and who may push may merge, as in GitLab. Rules that name a person, a group or a deploy key are ignored. Read the role from `members/all/<user_id>` (30 Developer, 40 Maintainer, 50 Owner).
- **Requester:** at least Developer.
- **Never a bot.** Check `bot` with `GET /users/:id`; a note's author does not carry that field.
- `super-board-approval.py` must accept nested project paths and usernames with dots. Today it assumes `owner/name` and logins without dots.
- A Maintainer can edit someone else's note; the author name stays and `updated_at` changes. So any edit voids the approval. A reply or an emoji changes `updated_at` too, so an edit is told by `lastEditedBy` (GraphQL).
- The `done` stands alone or answers the request itself. In another thread it answers another question.

## 6. The bot

**Why.** When super-board shares an account with a person, a `done` from an agent looks exactly like one from that person. Onboard recommends a bot.

**What.** A project service account: available on Free (*docs only*: since 18.11, up to 100 per instance). A Maintainer can create it, its username is fixed, and it outlives its tokens. A project access token's bot is not used, because its username changes with each new token.

| Topic | Rule |
|---|---|
| Username | `<project>-super-board`; ask for another if taken (HTTP 400) |
| Role | Developer. Maintainer only when the robot may merge and the target branch requires it; say so before granting it. Never loosen a protected branch |
| No Maintainer role | A bot cannot be created; stay on the user's account |
| Token | Scope `api` (enough for the API and for pushing), 365 days, one file per project under `~/.config/super-board/`, mode 0600, never printed. It is plain text on disk; the user's `glab` login stays untouched |
| Machines | Each has its own token for the same bot, to move the board between them. On a shared board each has its own bot |
| Wrong identity | `run` compares `GET /user` with `bot_identity`, only when that is set. A mismatch exits 66 and points to onboard |
| Less than 30 days left | `run` and onboard warn and print the renewal command. Nothing renews by itself |
| Expired | `run` does not start. Onboard issues a new token for the same bot |

**`auth renew`** refuses while the board runs. It must pass `expires_at` (the default is one week) and write the new token to disk at once. It must never send the old token again: reusing one revokes the new one too. Other tokens of the same bot are not affected. When the answer is lost, it deletes the old token file and points to `auth bot`.

## 7. Pushing as the bot

`change push` and `change prune` pass the login on the command with `git -c` and save nothing, so the user's own `git push` stays theirs. Each call:

1. clears existing credential helpers, then adds one that reads the token file;
2. sets `http.proactiveAuth=basic`, so `.netrc` cannot win;
3. empties `http.<url>.extraHeader`, which would otherwise win too;
4. rewrites an SSH `origin` to HTTP(S) with `insteadOf`, for this command only;
5. passes `http.<url>.sslCAInfo` when git has a CA for the URL.

- A missing or bad token file exits 66. It never falls back to the user: `glab auth git-credential` without `GITLAB_TOKEN` silently pushes as the user, so do not use it.
- If git is too old for `proactiveAuth`, exit 66 only when `.netrc` names the GitLab host, and say how to fix it.
- Without a bot, push as usual, SSH included.
- If the instance has git over HTTP turned off, the bot cannot push; `board inspect` reports it. No SSH key is added for the bot.
- Onboard grants `change push`, not `Bash(git push:*)`. If the user already granted that, leave it and warn. `/git-sync` may then ask before pushing.

Error texts: "HTTP Basic: Access denied" is a bad token (66). "You are not allowed to upload code" (403) and "You are not allowed to push code to protected branches" are refusals (69).

## 8. Rate limits

By default CE has no hourly quota and nothing to read ahead of time. What blocks is a per-minute limit per action and user: search 30, creating issues 300, creating notes 300. So super-board only reacts to a refusal.

**Recognising it**

- REST: status 429, or `rate limited by <name>` in `glab`'s stderr. Exit code 1 alone is not enough.
- GraphQL: HTTP **200** with `extensions.error_type: "rate_limited"`. The name is in `limit`, the wait in `retry_after_seconds`. Do not match the message text.

**Reacting,** for reads and writes:

1. Wait `Retry-After` (60 s if missing) plus a few random seconds, then resend **once**. This is outside the three read tries. `--best-effort` does not wait.
2. If it is refused again, or the wait is over 90 s, write the halt file with the limit's name and retry time, and exit 79.
3. The message names the limit and two fixes: ask an admin to add the bot to the allowlist, or lower `max_workers`.

An overnight run therefore waits for a person. `RateLimit-*` headers are ignored. `super-board-throttle.sh` returns `hit: false` on GitLab, and `max_workers` is never lowered automatically. The 90 s limit assumes a host cuts off a Bash command after about two minutes; C1 checks that.

## 9. Onboarding

Still eight steps; step 2 is titled "GitLab". The GitHub flow does not change.

**Step 0, which forge.** A config: read `forge`. `origin` on github.com: GitHub, no question. Otherwise ask where the project lives, best guess first; for GitLab, confirm `url` and the project path.

**Step 2, access.** Stop at the first failure and show the fix:

1. `glab` 1.139.0 or newer.
2. `url` answers, GitLab 19.7.0 or newer.
3. Logged in. If not, the user runs `! glab auth login …`; the agent never touches the token.
4. The token has scope `api`.
5. The project exists, its path matches, and the role is at least Developer.

No project yet: create a private one, use an existing one, or do it later. Ask for the namespace, personal by default; never create a group. Ask here whether to use a bot.

**Step 3, board.** Run `board setup` without asking. It makes the column labels, `dropped`, the routing labels `feature`, `bug` and `qa`, the labels a lane puts on a card (`needs-you`, `loop:in-build`, `loop:in-qa`, `loop:in-review`), and the board. It creates only what is missing and changes or deletes nothing of the user's. Look for the board `super-board` before creating it, because GitLab allows two with the same name; a duplicate label returns 409. Existing open issues are not added; print how many there are and point to the issue source in step 7.

**Step 4, merge settings,** after the target branch is chosen:

- `squash_option: never` blocks onboarding; link to the settings page, do not change it.
- If the identity that will run the board cannot merge into the target: raise its role, pick another branch, or set `merge_policy.default: human`. If a bot is planned, work out the role it needs and check that the user may grant it.
- `merge_method` other than `merge`: advice only.

**Step 8.** After "Write everything", create the bot with the user's login: `auth bot` creates the service account, adds it to the project and writes the token to its file. Running it again reuses the bot. Without a bot, leave `bot_identity` empty.

Print the summary of differences once, here, never on each run.

**`board inspect`** runs at onboard, in the self-check and at the start of every `run`. It checks the project path, labels, role and merge right, merge settings, token expiry, current identity, git over HTTP, and certificates.

## 10. super-collect

**History.** `change history` uses `mergedAfter` and `notes(filter: ONLY_COMMENTS)`. Do not use `discussions(first:)`: it cannot leave out system notes, which can fill the first page.

| Field | Source on GitLab |
|---|---|
| `comments` | Notes that are not resolvable |
| `threads` | Resolvable notes grouped by discussion; `path: null` for a general thread |
| `reviews` | `null`: GitLab has no review with a body |
| `superReview` | The marker `<!-- super-review:report -->` in a note |

The defaults stay at 14 days and 200 changes. Read at most 100 notes per change; beyond that, `partial: true`. It runs with `--best-effort`: on failure this source is `unavailable` and the others go on.

**Duplicates.** Read every issue with `issue history` and compare fingerprints locally. No `search`, no cap. A failed or incomplete read exits 79 before anything is written. Accepted cost: about 100 requests for 10,000 issues.

**Dropped cards are not filed again.** If no open issue matches and the latest closed match is `NOT_PLANNED`, a dry run prints `dropped|#N|…`; `--yes` writes nothing, prints the issue number and exits 0. To allow it again, remove the label `dropped`. The script looks only at `stateReason`, so GitHub (always `null`) behaves as today. The QA and Review lanes' own duplicate checks do not change.

**"Already fixed?"** `change list --state merged --search` reads the last 500 merged changes and filters title and description locally. If there were more, it says so, and the verifier may not conclude "nobody fixed this" from that result alone.

**Issues outside the board.** The source is called `gitlab`: in `collect.sources`, `--source gitlab`, fingerprint `gitlab|<n>`, label `collect:gitlab`. A name that does not match the board's forge exits 64. The cap of 300 stays and is reported when reached. `--adopt` refuses closed issues.

## 11. Hooks, git-sync and installation

**`guard-key-literals.py`** also blocks `glpat gloas gldt glrt glrtr glcbt gljsrt glptt glft glimt glagent glwt glsoat glffct glhcat`, each followed by `-` and at least 20 of `[A-Za-z0-9._-]`. The prefixes for project, deploy, trigger and runner tokens were tried; the others are *docs only*.

**`guard-secrets.py`** also blocks any path under `~/.config/super-board/`, `glab-cli/config.yml`, `glab auth status` with `-t` or `--show-token`, and `glab config get token`. The module reads the token inside its own process, so it is not affected.

**`guard-protected-push.py`** (still opt-in) refuses the push options `merge_request.auto_merge` and `merge_request.merge_when_pipeline_succeeds` on every branch, because they go around the merge gate. Other push options are allowed.

**`git-sync`**, one text for all forges:

- Find the default branch with `git ls-remote --symref <the branch's remote> HEAD`. If that fails, treat the branch as protected and ask.
- The `base_branch` of every file in `.claude/super-board/configs/` is protected too, on both forges.
- If the server refuses a push for any reason but non-fast-forward, stop and show its message. Do not pull again.

**`cleanup-wt.py`** says "PR merged" instead of "PR merged on GitHub". "gh unavailable" becomes "forge unavailable" on GitLab only, because `tests/test-cleanup-wt.sh:93` pins the old text.

**`get.sh`** passes with `gh` or `glab`, shows the one it found, shows `✗ gh/glab` with neither, and never stops for it. With only `gh`, the line is the same as today. `install.sh` does not change.

## 12. Differences and limits to publish

`skills/super-board/references/forge/gitlab.md` is the only place that lists these. Other documents link to it. It starts with at least:

**Differences**

| On GitHub | On GitLab | What to do |
|---|---|---|
| The column is a project field | A `status::*` label | Do not rename these labels |
| Each board has its own order | One drag order for every board in the project | |
| An issue can be closed as "not planned" | Label `dropped` | Remove it to allow the card again |
| Squash gives one commit | `merge` gives two, `ff` one | `ff` needs a rebase when behind |
| Quota can be read ahead | Only `429` | Allowlist, or fewer workers |
| Reviews have a body | No such thing; `reviews: null` | |
| Anyone who can read the repo sees images | A Guest on a private project reads the issue but gets 404 for its images | Give the Planner role, which can also read the code |
| | The Approve button does not count | Reply `done` |

**Limits and untried**

| Item | Status |
|---|---|
| GitLab installed under a subpath | Only tried through a proxy that imitates one, including images while logged in |
| A CA in the system trust store | Not tried; `http.<url>.sslCAInfo` was |
| Client certificates (mTLS) | Not tried |
| HTTP throttles turned on by an admin | *Docs only* |
| Linux and Windows against a real GitLab | Not tried |
| Images after GitLab cleans up the repo, and in email | Not tried |
| Projects with 10,000 issues | Not tried |
| Push option `merge_request.auto_merge` | *Docs only*; the hook refuses it |
| An admin changed the token prefix | `guard-key-literals.py` then catches only `token = "…"` |
