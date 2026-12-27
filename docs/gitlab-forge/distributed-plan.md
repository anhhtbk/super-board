# Distributed GitLab locks: implementation plan

Spec: `SPEC-gitlab-distributed-locks.md` (28/12/2026). Base: `gitlab/main` at `71a4a1af9246c3e9cea59015a8cda75d1142b1da`.
Integration branch: `gitlab/d1-distributed-locks`. Nothing here is pushed or merged by an agent.

## Decisions

| # | Decision | Why |
|---|---|---|
| 1 | The lock protocol lives in one new module, `scripts/super-board-forge-lock.py`, loaded like `super-board-forge-git.py`. Verbs are added to `super-board-forge.py` under the noun `lock` | One module, stdlib only; every caller already goes through the forge CLI |
| 2 | Git runs through the bot login that exists (`Adapter.git_login`). argv only, one refspec, exact `--force-with-lease=<ref>:<oid>` | Reuses the authentication and the "origin is this project" check |
| 3 | Each claim has one detached supervisor process. It alone renews. A local `flock` covers renew, assert plus mutation, and release | A mutation can never overlap a renew or a release on the same machine |
| 4 | The supervisor watches the process that owns the run. When that is gone it stops renewing, leaves the ref, and exits | No orphan heartbeat; the lock turns STALE and is never taken automatically |
| 5 | Claim context travels as a per-claim config file: a copy of the board config plus the claim identity, in local state outside Git. A lane gets that path as its `--config` | Every script and prompt already forwards `--config`; no environment variable or prompt rule is trusted |
| 6 | `call()` in `super-board-forge.py` enforces ownership: when distributed is on, a mutating verb without a valid claim for the issue it touches is refused before anything is sent | Enforcement in code, not in prompts. A verb table says read or write; a new verb without an entry fails a test |
| 7 | An MR belongs to the issue in its branch name (`issue-<N>-...`), checked against the durable link on GitLab | Titles are never used |
| 8 | `worker_id`, the display name and this machine's bot live in `~/.config/super-board/`, next to the token | The board config is committed and shared; the bot is per machine |
| 9 | Supported backend: the Claude workflow. `claude-p` and Codex stop before any claim | Section 7 of the spec allows it; they cannot give the guarantee of decision 6 yet |
| 10 | The merge lock replaces the local `merge.lock` directory only when distributed is on | The old gate stays byte-for-byte the same path when off |
| 11 | Off or absent means no lock ref is read or written and no output changes, except the fix in decision 21 | Backward compatibility, T14 |
| 12 | A write to a card the caller did not claim takes that card's own lock first: one try, never a wait, released right after the write is verified. BUSY means skip the write and report it. Covers issues filed by QA and Review, `/super-collect`, sweep, stranded, reconcile | Section 5, point 7 of the spec. One try cannot deadlock, so holding the own card's lock meanwhile is safe |
| 13 | `issue create` needs a valid claim or a verified local worker, not a lock: the issue has no IID yet. Everything after it (card add, card move) follows decision 12 | The only write with no key to lock. Two machines can still file the same bug twice: a written limit |
| 14 | A lock's LOST or UNKNOWN stops that card, not the wave. It writes no run halt file; lanes and the workflow read `state` in the JSON to tell it from a halted run, which also exits 79 | One lost card must not stop the others |
| 15 | Stranded is decided by the lock, not by local PIDs: a Building card with a live, STALE or unreadable lock is left alone and reported. Only a card with no lock may be moved, under decision 12 | Machine B must never reset machine A's card, T10 |
| 16 | `distributed.bots` lists the bot usernames of all machines. An author note of a listed bot counts as ours for the resolved-threads check; an unlisted author never does. Reports of another bot are answered with a new note, not edited | `own_note` knows only the current bot, so B could not finish A's MR. Approval rules do not change |
| 17 | A claim's config file lives in local state outside `configs/`. With distributed on, a script that finds no claim config stops; it never falls back to the board config | Files in `configs/` are read as boards |
| 18 | Takeover of `merge.lock` by age is unreachable with distributed on | Decision 4 |
| 19 | Accepted branch names: `issue-<N>-...` and `loop/issue-<N>`. `ui-refine-loop` (`refine/<slug>`) and lanes started by hand without a claim are refused with distributed on | They have no issue lock. A written limit |
| 20 | Fetch, prune and cleanup code excludes `sb-lock/*` | A default `git fetch` copies lock refs into every clone |
| 21 | The live planner query dropped assignees, so its assignee filter never worked live. Fixed for every mode in D0, at the user's request; the one intended change to old behaviour | The filter is documented and tested through `--items`; only the live path missed it |

Error classes and exit codes: BUSY 11 (the existing "claim lost") · LOST, UNKNOWN 79 (stop writing, keep everything) ·
DENIED 69 · INVALID 66. The JSON on stdout carries the class in `state`, so nobody has to parse text.

## Tickets

### D0 · Planner assignee filter
Blocked by: none.
The live query of `super-board-wave-plan.sh` passes assignees on, on GitHub and GitLab.
- [ ] A test on the live path (no `--items`) fails before the fix and passes after, for both forges

### D1 · Lock core
Blocked by: none.
CAS create/read/renew/delete/replace, ref and payload validation, target digest, worker identity, config validation,
atomic journal, supervisor, assert, release, lost-ACK reconciliation, JSON log, `lock list` and `lock inspect`, probe.
- [ ] T01 (100 rounds), T05, T06, T07, T08, T15 pass, and the CAS half of T09
- [ ] Real bare remote, two clones, real processes, barrier synchronisation, no sleeps as evidence
- [ ] No caller can name a ref; no path in the module can touch a ref outside `refs/heads/sb-lock/v1/`

### D2 · Run loop
Blocked by: D0, D1. Built in two steps. D2a: ownership in the forge CLI (claim, yield, checkpoint, enforcement, decisions 6, 7, 12
to 14, 16, 17, 19, 20). D2b, after it: planner, wave claim, workflow, stop, sweep, stranded, resume, backend refusal (T02, T04, T10,
T11, T16 and decisions 9, 15).
Every outgoing write is asserted where it is sent, not only once per verb. The owner process of a claim is the Claude session, found
among the ancestors of the claiming command; when it cannot be found, nothing is claimed.
Ownership enforcement in `call()`, wave claim (fills the slots, skips BUSY, re-reads after acquire, assigns last),
checkpoint, yield, resume, sweep under the card's own lock, planner snapshot, workflow, local-only stop, backend refusal.
- [ ] T02, T03, T04, T10, T11, T16 pass
- [ ] Every mutating verb is refused without a valid claim, proven by a table-driven test over VERBS
- [ ] Decisions 12 to 17, 19 and 21 each have a test, including a live-path planner test that does not use `--items`
- [ ] Preflight gets a claim config per card, not one for the batch

### D3 · Merge gate
Blocked by: D2.
Merge lock by target inside the issue lock, both asserted before the merge, kept when the outcome is unknown,
human approval by default, automatic migrations off.
- [ ] T12, T13 pass; every existing gate test passes unchanged

### D4 · Install, status, recovery, hooks
Blocked by: D2.
Schema, setup and onboard validation, installer, status owner display, `lock recover` (dry run by default),
hook that refuses raw `git push` / `glab` writes while a claim is live, cleanup hook.
- [ ] T09 end to end and T14 pass
- [ ] Preflight refuses a shared bot, a missing hook, a mirror, a wrong remote, an unsupported backend

### D5 · Docs and live test
Blocked by: D3, D4.
`docs/forges.md`, `references/forge/gitlab.md`, `onboard-gitlab.md`, `run-workflow.md`, ADR 0004, opt-in live test, evidence page.
- [ ] The single-machine rules are corrected; limits, recovery, rollout and rollback are written down
- [ ] The live test exists, refuses to run without explicit opt-in, and its status says plainly that it has not run
