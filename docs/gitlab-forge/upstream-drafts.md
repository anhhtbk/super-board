# Upstream drafts

Texts for `EricTechPro/super-board`. **Nothing here is posted.** The dev approves each one first ([plan.md](plan.md), Upstream). This file stays on the fork.

Order: the two PRs of stage A at once, the issue at once, then B1 to B5 only if the maintainer agrees. Fill in `<…>` when posting. On 2026-12-26 upstream `main` was still `d0b7d5a`, and both stage A branches merge into it without a conflict.

---

## Issue: one forge module

**Title:** `♻️ [refactor] forge: put every gh call behind one module`

```markdown
## Problem
super-board only runs on GitHub, because scripts, skills and hooks call `gh` directly. I want to use it on a self-managed GitLab without a second copy of the kit, and without breaking GitHub.

## Context
- **Where:** the `gh` calls in `scripts/`, `hooks/`, `workflows/` and `skills/`
- **Who:** anyone whose code is not on github.com

This works on my fork: five changes that move GitHub behind the module, then GitLab on top. Before I send anything I would like to know if you want it here.

## Fix
One script, `super-board-forge.py`, with verbs for what the board needs (`card move`, `change merge`) and one adapter per forge. The data keeps GitHub's field names (`number`, `headRefOid`, `state: OPEN`), so readers and fixtures stay as they are.

Other ways I looked at:
- **Two sets of scripts, picked by config:** wave planning, the merge gate and dedupe have nothing to do with the forge, and two copies would drift.
- **Translating `gh` arguments to `glab`:** it means emulating `--json`, `--jq` and GraphQL.
- **A new neutral schema:** cleaner names, but every reader and fixture changes with it.

It would come as five PRs, in order: the module; card and issue reads; card and issue writes; PRs and the merge gate; skill text and prompts. GitLab would follow only after those are in.

## Acceptance Criteria
- [ ] Each script sends the same `gh` commands as before; a test records them before the script moves
- [ ] The existing merge gate, approval, PR body and cleanup tests pass unedited
- [ ] A test fails when a script calls `gh` outside the adapter
- [ ] A config without a `forge` key works as today

## Risk
🟡 **Medium** · it touches most scripts. The recorded commands are what shows that GitHub behaves the same.

## Blocked by
- None.
```

---

## PR A1: `gitlab/a1-git-sync`

**Title:** `♻️ [refactor] git-sync: work with any git server`

```markdown
<!-- sb:status -->
> [!NOTE]
> ⏳ In review · head `303fcc6`
<!-- /sb:status -->

<!-- sb:problem -->
## Problem
- **Where:** `/git-sync`, step 5 (push)
- **Who:** anyone whose repo is not on GitHub, or whose board uses a base branch other than the default
- **What happened:** the skill asks `gh` for the default branch, so it cannot tell which branch to protect elsewhere. A board's `base_branch` was not protected at all.
<!-- /sb:problem -->

<!-- sb:solution -->
## Solution
- The default branch comes from `git ls-remote --symref <remote> HEAD`. If that fails, the current branch counts as protected and the skill asks
- The `base_branch` of every super-board config is protected too
- When the server refuses a push for a reason other than non-fast-forward, the skill stops and shows the message instead of pulling again
<!-- /sb:solution -->

<!-- sb:ac -->
## Acceptance criteria
- [x] The skill calls no forge CLI\
  ↳ `grep -rnwE 'gh|glab' skills/git-sync` finds no command
- [x] Offline suite green\
  ↳ `bash tests/run-safety.sh` · exit 0, 64 suites
<!-- /sb:ac -->

<!-- sb:risk -->
## Risk
🟢 **Low** · text of one skill, no script.
- **Door:** two-way · revert the PR
- **Blast radius:** `/git-sync` · it asks before a push in more cases than before
<!-- /sb:risk -->

🤖 Generated with [Claude Code](https://claude.com/claude-code)
```

---

## PR A2: `gitlab/a2-hooks`

**Title:** `🔒 [security] hooks: guard GitLab tokens and auto-merge pushes`

```markdown
<!-- sb:status -->
> [!NOTE]
> ⏳ In review · head `fec2d76`
<!-- /sb:status -->

<!-- sb:problem -->
## Problem
- **Where:** `guard-key-literals.py`, `guard-secrets.py`, `guard-protected-push.py`
- **Who:** anyone with a GitLab remote or `glab` on the machine
- **What happened:** the guards know GitHub's tokens but not GitLab's. An agent could write a `glpat-…` into a file or print one with `glab`. A GitLab push option can also merge a branch without the merge gate.
<!-- /sb:problem -->

<!-- sb:solution -->
## Solution
- GitLab tokens are blocked in files, bare or inside a URL
- Reading `glab`'s login file or `~/.config/super-board/` is blocked, and so are `glab auth status -t` and `glab config get token`
- The opt-in push guard refuses `merge_request.auto_merge` and `merge_request.merge_when_pipeline_succeeds` on every branch. Other push options pass
<!-- /sb:solution -->

<!-- sb:ac -->
## Acceptance criteria
- [x] Every new case is covered, and no existing case changed\
  ↳ `tests/test-guard-hooks.sh` · 30 lines added, none removed
- [x] Offline suite green\
  ↳ `bash tests/run-safety.sh` · exit 0, 64 suites
<!-- /sb:ac -->

<!-- sb:risk -->
## Risk
🟢 **Low** · the guards only refuse more; nothing that was refused is allowed now.
- **Door:** two-way · revert the PR
- **Blast radius:** projects with the hooks on · a command that prints a GitLab token now fails
<!-- /sb:risk -->

🤖 Generated with [Claude Code](https://claude.com/claude-code)
```
