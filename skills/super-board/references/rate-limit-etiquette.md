# Worker rate-limit etiquette

The dispatcher's rate guard only protects the dispatcher's own ticks. Workers (Builder / Tester / Reviewer) run as independent sessions and **share one login and its limits** with each other and with the person.

This file is the worker-side contract. Every worker MUST follow it. What the limits are, and what each verb costs, is in the notes of your board's forge: `forge/github.md` → "The hourly budget", or `forge/gitlab.md` → "Rate limits". `help --lane <lane>` names the file to read.

## Rules

- **Every call goes through `.claude/bin/super-board-forge.py`.** Its verbs pick the cheapest way to ask and cache what does not change. Never call the forge's own CLI beside it.
- **One read per decision.** Read a thing when a step needs it; a `sleep` loop around a read spends the budget every turn.
- **Prefer local git.** `git blame`, `git log` and `git diff` cost nothing.

## 1. Check before any burst

```bash
.claude/bin/super-board-forge.py run guard 200
```

Call it at worker start and before:

- Reading or resolving PR review threads (Builder rebuild, Tester rebuild, Reviewer).
- Spawning adversarial sub-agents.
- Final self-check verification on exit.

It does nothing when the quota is healthy, and may sleep until the reset when it is not.

## 2. Trust the move's exit code

The Worker self-check item "Card column move re-read and verified" previously re-read the whole board on every worker exit, for very little signal. **Rule:**

- Trust the exit code of `card move` (it already re-reads stale ids and retries once).
- Exit 79 → halted: stop, and leave the card and the claim as they are.
- Any other non-zero exit → read the card once with `card status`. Not in the column you asked for → write the halt comment and exit. Do not re-query the whole board.

## 3. Adversarial mode — sub-agent call cap

When `truth_gate` triggers adversarial mode, each sub-agent (Code-grounder, Historian) MUST stay within 50 forge calls. The Reviewer passes this budget to each sub-agent via prompt:

> Adversarial sub-agent budget: ≤50 forge calls total. Prefer `git blame` (local). If you need more than 50 calls to reach a confidence score, return `confidence: "insufficient_data"` and let the Reviewer flag the card as 🛡 truth-check inconclusive — do NOT burn through quota.

## 4. Log remaining quota in your exit handoff comment

Every worker's PR handoff comment MUST include the line that `run quota` prints, copied as is
(GitLab has no quota, so it prints none and the comment has no such line):

```
gh-quota-on-exit: graphql=<n>/5000 rest=<n>/5000
```

This gives the run manifest visibility into which lane is the heaviest consumer over time.

---

Pointer: dispatcher-side guard lives in `super-board-run.sh::gh_rate_guard`. The two together are defense in depth — dispatcher pauses before the next tick, worker pauses before its next burst.
