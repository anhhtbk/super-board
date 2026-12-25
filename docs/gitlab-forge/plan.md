# Implementation plan

Fourteen PRs in three stages. Behaviour is specified in [contract.md](contract.md) and [gitlab.md](gitlab.md); this file says what goes in which PR and when it is finished.

**Status:** approved by the dev on 2026-12-26.

## Rules for every PR

- `bash tests/run-safety.sh` is green.
- Stage B changes no `gh` command that is sent. Each caller moves in two commits: pin its commands, then move it ([contract.md §11](contract.md#11-tests)).
- In stage C, run `tests/live/` before opening a PR that touches the GitLab adapter, and when raising a minimum version. Put the result in the PR.
- "Try first" is checked before writing that PR's code. If a result contradicts the spec, stop and ask the dev.
- File lists are where to start. The scan test from B1 is what proves that no caller was missed.

**GitLab stays locked until C7.** From C1 to C6, `run` and onboard refuse `"forge": "gitlab"` with exit 66 and "not fully supported yet". The module's verbs can be called directly, for tests.

**Upstream** (`EricTechPro/super-board`). The dev approves every issue and PR before it is posted. `.wayfinder/` and this spec are committed on the fork and not sent upstream.

- A1 and A2 go at once, as separate PRs. A fork must exist first; on 2026-12-26 there was none.
- Before B1, open an issue asking the maintainer, with ADR 0001. Do not wait for the answer. If they agree, send B1 to B5 in order.
- Stage C goes upstream only after stage B is accepted.
- Merge upstream's `main` into the fork before each stage B PR, above all B4. On 2026-12-26, seven upstream PRs were open (#104 to #109, #111); by their titles they touch the same areas as A2 and stage B.

## Stage A: independent work

### A1. git-sync

- **Scope:** The default branch through `git ls-remote --symref`; every `base_branch` is protected; stop on a server refusal ([gitlab.md §11](gitlab.md#11-hooks-git-sync-and-installation)).
- **Files:** `skills/git-sync/SKILL.md`, `skills/git-sync/README.md`
- **Tests:** The writing and README sync tests stay green.
- **Done when:** The skill calls no forge CLI, and each of the three rules is in the text.
- **Try first:** Nothing. `--symref` was tried on both forges.

### A2. Hooks

- **Scope:** GitLab tokens, the bot's token file, commands that print a token, auto-merge push options.
- **Files:** `hooks/guard-key-literals.py`, `hooks/guard-secrets.py`, `hooks/guard-protected-push.py`, `hooks/README.md`, `tests/test-guard-hooks.sh`
- **Tests:** A bare token, a token in a URL, token paths, printing commands, both push options, and other push options still allowed. Fake tokens are put together at run time, so the hook does not block the test file.
- **Done when:** Every new case passes and no existing case changed.
- **Try first:** Nothing. The new pattern is proved by the offline cases.

## Stage B: move GitHub onto the module

### B1. Module and GitHub adapter

- **Scope:** The command, GitHub adapter, config lookup, `repo get`, the `run` verbs, halt file, `--best-effort`, contract suite, and the scan test with a list of callers not moved yet.
- **Files:** new `scripts/super-board-forge.py` and its GitHub adapter; `scripts/super-board-card.sh`, `scripts/super-board-github-read.py` (refuse a GitLab board); `skills/super-board/references/config-schema.json`; `install.sh` only if it does not already copy the new files; CI compile step for Windows
- **Tests:** Contract suite on the GitHub adapter; every config lookup path; an unknown `forge`; a wrong verb or field exits 64.
- **Done when:** The module works on GitHub, no caller has moved, and the scan test lists each one by name.
- **Try first:** Check the field table in contract.md §3 against the callers.

### B2. Card and issue reads

- **Scope:** Move the callers that read cards and issues.
- **Files:** `super-board-run.sh`, `-wave-plan.sh`, `-deps.sh`, `-preflight.sh`, `-status.py`, `-skills-ready.py`, `-collect-state.py` in `scripts/`; `skills/super-build/scripts/super-build-dispatch.sh`; the read part of `skills/super-collect/scripts/super-collect-file.sh`
- **Tests:** A pin for each caller, before it moves. `super-board-status.py` still exits 67.
- **Done when:** These reads are off the not-moved list.
- **Try first:** Nothing.

### B3. Card and issue writes

- **Scope:** Move creating, labelling, commenting, moving, closing, claiming and releasing.
- **Files:** `scripts/super-qa-file-bug.sh`, `scripts/super-review-file-refactor.sh`, `scripts/super-board-run.sh`, `scripts/super-board-stop.sh`, `skills/super-collect/scripts/super-collect-file.sh`
- **Tests:** Pins, plus: an unclear write halts and is not resent; `stop` releases cards while halted; 71 still means filed but not placed.
- **Done when:** These writes are off the list. `super-board-run.sh` still claims without reading back and `run-workflow.md` still reads back: each keeps its own `gh` sequence.
- **Try first:** Nothing.

### B4. Changes

- **Scope:** Body, threads, approval, merge gate, history, push, prune, `raw-url`. If the diff passes about 800 lines, move the gate and approval into their own PR.
- **Files:** `super-board-pr-body.sh`, `-approval.py`, `-merge-gate.sh`, `-merge-policy.py`, `-stop.sh` in `scripts/`; `hooks/cleanup-wt.py`; `skills/super-collect/scripts/collect_prs.py`; `pr-shots.sh` of `ui-refine-loop`
- **Tests:** Pins, including both `super-qa` push forms; protected names and a detached HEAD exit 64; `raw-url` with a wrong SHA or a missing file exits 64; `pr-shots.sh` still exits 70; `change mergeable` sends no `gh` command.
- **Done when:** `test-merge-gate.sh`, `test_approval.py`, `test-pr-body.sh`, `test-cleanup-wt.sh` and `test-ui-refine-loop-setup.sh` pass unedited.
- **Try first:** Merge upstream `main` first.

### B5. Prose, prompts and allowlist

- **Scope:** All agent text calls the module; `help --lane`; `references/forge/github.md`; image rules use `repo raw-url`.
- **Files:** `skills/**` that name `gh` (`run.md`, `run-workflow.md`, `writing-standard.md` first, `ticket-format.md`, `lint.md`, `status.md`, `stop.md`, `rate-limit-etiquette.md`, `second-account.md`, `pr-author-notes.md`, `agents-md-block.md`, `block-template.md`, and the `super-build`, `super-qa`, `super-review`, `super-collect`, `ui-refine-loop`, `pr-security-review` skills); `scripts/super-board-lane.sh`, `scripts/super-board-codex-wave.sh`, `workflows/super-board-wave.js`; `tests/test_run_allowlist.py`; `evals/review-remembers/graders/loaded-prior.md`
- **Tests:** Both prompts take their verbs from `help --lane`; no allowlist has `super-board-forge.py:*`; `change merge` is not in the basic set.
- **Done when:** The not-moved list is empty. `run.md:612-617` no longer says that assigning is atomic and returns 422, which contradicts `run-workflow.md:240-248`.
- **Try first:** Nothing.

## Stage C: GitLab

### C1. Foundation

- **Scope:** The `gitlab` config block, `glab` environment, CA, `429` handling, all read verbs, the shared fake `glab`, `tests/live/`, and the lock described above.
- **Files:** new GitLab adapter; `super-board-forge.py`; `config-schema.json`; `scripts/super-board-setup.py` (`check`); `scripts/super-board-throttle.sh`; new fake `glab` under `tests/`; new `tests/live/`
- **Tests:** Contract suite on the GitLab adapter; every row of the column table; `429` in REST and GraphQL form, a wait over 90 s, and a second refusal; each `run resume` reason; bad URLs exit 66; a renamed project; pagination.
- **Done when:** Every read verb passes offline and live, and `run` refuses a GitLab board.
- **Try first:** `glab` 1.139.0 (if it fails, raise the minimum to 1.141.0); reading the CA from git and passing it to `glab`; when each host cuts off a Bash command (the 90 s limit); GraphQL paging of the card query.

### C2. Card and issue writes

- **Scope:** `card add` and `move`, issue writes, claim and release, `dropped`, `label ensure`, `board setup`.
- **Files:** GitLab adapter; `scripts/super-board-forge.py`
- **Tests:** Two column labels left after a race; a closed card stays closed; an unknown label exits 3; claim lost before, during and after assigning, and unclear; each false success; `board setup` twice changes nothing. Live: `429` on creating issues.
- **Done when:** A claim race on the real instance never has two winners.
- **Try first:** Nothing.

### C3. Changes

- **Scope:** Create, body, comments, notes, threads, `change push`, `change prune`, `change history`.
- **Files:** GitLab adapter; `scripts/super-board-forge.py`
- **Tests:** Create with an SSH `origin` on another port; push with a `.netrc`, an existing helper and an `extraHeader`; a missing token file exits 66 and never pushes as the user; a lost connection during a push. Live: push as the bot and read the identity from the push event.
- **Done when:** The push event names the bot, and `.git/config` has no token, helper or CA.
- **Try first:** The first git version with `http.proactiveAuth` (2.46 is from memory).

### C4. Merge gate and approval

- **Scope:** `change mergeable`, `approval`, `merge`; the pipeline wait; exit 10. On its own, for a careful review.
- **Files:** `scripts/super-board-merge-gate.sh`, `scripts/super-board-approval.py`, GitLab adapter; exit 10 in `run.md`, `skills/super-review/SKILL.md`, `scripts/super-board-lane.sh`, `workflows/super-board-wave.js`
- **Tests:** Each of the safety six; each row of the cannot-merge table; approval by a bot, by someone without the right to merge, edited, or by button only; nested paths and dotted usernames; the wait ends before the lock is taken; squash not applied. Live: the gate with a token from the file.
- **Done when:** No refusing test sends a merge, and the GitHub gate tests pass unedited.
- **Try first:** How GitLab reports a cut diff (`too_large`, `collapsed`); `rebase_merge`; which role counts when several wildcard rules match a branch; whether each host can hold a 30-minute command.

### C5. Onboarding, bot, inspect

- **Scope:** Steps 0, 2, 3, 4 and 8; `auth bot`, `auth renew`, `board inspect`; bot checks at the start of `run`.
- **Files:** `skills/super-board/references/onboard.md`, `scripts/super-board-setup.py`, `scripts/super-board-preflight.sh`, `scripts/super-board-settings.py`, GitLab adapter
- **Tests:** Each access check fails with its fix; `squash_option: never` blocks; the token file is 0600 and never printed; renewing passes `expires_at`, stores the new token at once and refuses while the board runs; less than 30 days, expired, and wrong identity; a certificate error has its own message.
- **Done when:** Onboarding a new project on the instance, twice, gives one board and one bot.
- **Try first:** What an expired token returns.

### C6. super-collect

- **Scope:** The `gitlab` source, dropped cards, the verifier's search.
- **Files:** `skills/super-collect/SKILL.md`, `skills/super-collect/scripts/super-collect-file.sh`, `skills/super-collect/scripts/collect_prs.py`, `scripts/super-board-collect-state.py`, `config-schema.json`
- **Tests:** A dropped card is not filed again; a wrong source name exits 64; over 100 notes gives `partial`; over 500 changes is reported; a failed history read writes nothing; `--adopt` refuses a closed issue. Live: with the bot's token.
- **Done when:** A dry run on the instance lists GitLab issues, and the GitHub output is the same as before.
- **Try first:** Nothing.

### C7. Documentation and unlock

- **Scope:** User documentation, `get.sh`, the GitLab eval, removing the lock.
- **Files:** new `docs/forges.md`, `docs/hosts.md`, README (install part and the "GitHub/GitLab" step only), `CLAUDE.md`, `skills/super-board/references/forge/gitlab.md` (both tables), `get.sh`, `tests/test-get.sh`, `evals/review-remembers`, a new doc test modelled on `tests/test-hosts-doc.sh`
- **Tests:** Every `forge` value has a row in `docs/forges.md` and the README install part links to it; `get.sh` with only `gh`, only `glab`, and neither, away from the machine's own `glab`; in the GitLab `review-remembers`, the agent reads earlier comments through the module and never runs `glab mr merge`.
- **Done when:** The acceptance run below passes. Only then is the lock removed.
- **Try first:** Nothing.

### Acceptance run

A real run on the test instance must show all four:

1. A card goes from Ready to Done, merged by the robot.
2. A card waits for a real person's `done`, then merges.
3. A card that GitLab refuses to merge goes to Blocked.
4. `stop`, then a new run, carries on correctly.

Also open a change with screenshots in a real browser and look at them.

## Test tools

**Fake `glab`.** One shared Python script on `PATH`, for the adapter's tests and for tests of scripts that call the module. It keeps issues, labels, notes and merge requests in a JSON file, because the adapter reads back what it writes. Its payloads come from the real instance, with tokens and personal data removed. An unknown command is an error. Tests can switch on `429`, `401`, a connection lost after a write, and another agent stepping in. There is no fake at verb level: it would skip the adapter, where most traps are.

**`tests/live/`.** Run by hand only. `run-safety.sh` does not pick it up, and it does not block a release. It repeats the contract scenario plus the GitLab cases, so it also shows when the fake has drifted from the real thing. It creates its own project and deletes exactly that one, accepts only loopback addresses by default, and uses a non-admin account for permission cases, because `root` hides missing rights.

## Untried items

| Group | Item | Where |
|---|---|---|
| 1. Try before the PR | CA from git to `glab`; host cut-off time; GraphQL paging | C1 |
| | `http.proactiveAuth` first version | C3 |
| | Cut diff; `rebase_merge`; several wildcard rules | C4 |
| | `glab` 1.139.0 | C1 |
| | A token that expired by itself | C5 |
| 2. Fixed test case | `429` on creating issues | C2, live |
| | Push as the bot | C3, live |
| | Merge gate with the token file | C4, live |
| | `super-collect` as the bot | C6, live |
| | The new token pattern | A2, offline |
| | Images in a real browser | C7, by eye |
| 3. Documented limit | Real subpath install; mTLS; admin HTTP throttle; Linux and Windows; images after repo cleanup; images in email; 10,000 issues | [gitlab.md §12](gitlab.md#12-differences-and-limits-to-publish) |
| | A CA in the system store; a real push with `merge_request.auto_merge`; images under a subpath while logged in | same |

## Where each decision went

| Decision ticket | Section |
|---|---|
| Test instance | [gitlab.md](gitlab.md) opening; plan, Test tools |
| What CE Free can do | gitlab.md §2 to §5 |
| `glab` compared with `gh` | gitlab.md §1 |
| Rate limits on self-managed GitLab | gitlab.md §8 |
| Bot account on CE | gitlab.md §6 |
| When GitLab Free cannot match GitHub | gitlab.md, Guiding rule; §4 |
| Where the forge seam sits | [contract.md](contract.md) §1 to §5, §10 |
| Board model | gitlab.md §2 |
| Config | contract.md §9 |
| Skill prose | contract.md §6 |
| Merge gate and approval | gitlab.md §4, §5; contract.md §4 |
| Onboarding | gitlab.md §6, §9 |
| Test strategy | contract.md §11; plan, Test tools |
| Quota protection | gitlab.md §8; contract.md §5 |
| Claiming with one assignee | gitlab.md §3 |
| Pushing with a token | gitlab.md §6, §7 |
| super-collect | gitlab.md §10; contract.md §3 |
| Pushing as the bot | contract.md §7; gitlab.md §7 |
| Images in merge requests | contract.md §8 |
| Hooks and git-sync | gitlab.md §11 |
| HTTPS, internal CA, subpath | gitlab.md §1, §7, §12 |
| Installation and documentation | gitlab.md §1, §11, §12; plan, C7 |
| Form of the spec and order of work | this file |
| Gaps settled while writing the spec | contract.md §2, §4, §8; gitlab.md §2, §4; plan, Untried items |
