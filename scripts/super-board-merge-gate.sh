#!/usr/bin/env bash
# super-board-merge-gate.sh — take the merge mutex, prove the branch still works
# against the base as it is RIGHT NOW, then merge. Release either way.
#
# WHY THIS EXISTS, MEASURED
#
# GitHub's `mergeable: MERGEABLE` / `mergeStateStatus: CLEAN` answers one
# question: does the text conflict? It says nothing about whether the branch
# still compiles against the base it is about to land on. On 2026-08-20 that gap
# was hit twice in one session on the same repo:
#
#   PR #89 read MERGEABLE/CLEAN and failed `tsc` against current `staging`,
#   because a PR that merged after #89 was tested had added a member to a shared
#   interface. Eleven test files that git merged without a single conflict marker
#   no longer typechecked. Merging on GitHub's word would have turned the base
#   branch red.
#
# Nothing textual conflicted. Nothing was wrong with either branch. The two facts
# were simply established at different times, and only one of them was rechecked.
#
# WHY THE CHECK IS INSIDE THE LOCK, NOT BEFORE IT
#
# A check that runs before the mutex proves the branch was good against a base
# that another lane may replace while this one waits its turn — which is exactly
# the stale-approval shape above, reintroduced one level down. Inside the lock,
# nothing can move the base between the proof and the merge.
#
# The cost is one verification run serialised per merge. The alternative, paid
# once, is a red base branch and every lane after it bouncing on someone else's
# failure.
#
# WHY A DIRECTORY LOCK RATHER THAN THE ORCHESTRATOR'S PROMISE CHAIN
#
# The previous mutex lived in the wave workflow as a JS promise chain, which
# serialised the WHOLE Review lane — reading the diff, rerunning the suite and
# the truth-check all queued behind one card, not just the merge. It also could
# not be seen by the `claude-p` backend or by a second orchestrator on another
# machine. `mkdir` is atomic on every POSIX filesystem, so the lock is visible to
# anything that can see the repo.
#
# ON A BOARD THAT SEVERAL MACHINES SHARE (GitLab, distributed.enabled: true)
#
# A directory is only seen by one machine, so there the mutex is a lock of the
# target branch in the remote (`claim merge`), taken while the claim of the card
# is held; --config is that claim's config. Age never frees it: --stale-after has
# no effect. It is given back after every known outcome, and kept when nobody can
# tell whether the change was merged. A dry run takes no lock.
#
# CONFIG
#
#   verify_commands: ["cd server && npm run typecheck", "cd server && npm test"]
#
# Missing, empty, or whitespace-only commands halt with exit 9 before locking or
# reading GitHub. Configure the owning project's checks; this gate invents none.
#
# Usage:
#   super-board-merge-gate.sh --config <config.json> --pr <number>
#                             [--expect-head <sha>] [--subject <title>] [--body-file <md>]
#                             [--lock-timeout 1800] [--stale-after 5400] [--dry-run]
#
# `--expect-head` is the PR head commit the Reviewer actually reviewed and
# tested (its `headRefOid` when review passed). The gate pins everything to one
# commit: it verifies that commit, and merges only that commit, so a
# push that lands after review — or during verification — cannot ride in on
# evidence gathered for a different commit. Without the flag the gate pins the
# head it reads on entry and warns.
#
# `--subject` / `--body-file` set the squash commit message (writing-standard.md
# § 1): subject = the PR title (`🐛 [fix] receipts: …`), body = the commit bullets
# plus `Closes #N`. Without them GitHub writes its own message.
#
# `--lock-timeout` is how long THIS caller waits for its turn. `--stale-after` is
# how old a lock must be before it is presumed abandoned. They are deliberately
# two numbers: collapsing them means a caller that waits 20 minutes will reap a
# lock legitimately held for 20 minutes by a slow verification run — which is
# exactly the merge it was waiting politely for.
#
# Exit codes, all meaningful to the caller:
#   0  merged
#   2  verification failed — branch needs a rebase pass, NOT a Blocked card
#   3  PR is closed without a merge; no merge attempted
#   4  could not take the lock within the timeout. On a shared board also: the
#      base moved while this gate verified. The card stays in Review
#   5  the base could not be merged in (real conflict) — needs a rebase pass
#   6  the PR head is not the commit that was reviewed — review evidence is void,
#      the card goes back to Review (not Blocked, not a rebase pass)
#   7  merge policy says a human merges this one (money / auth / destructive
#      schema, a diff over auto_max_lines — default 400, "big PR — please
#      review" — or merge_policy.default "human"). Stdout lists each
#      `human-gate: <category> — <evidence>`. Nothing ran, nothing merged; the
#      card → Blocked with the 🙋 template: the human reviews and merges it, or
#      comments "done" after its pinned request to approve — the next wave re-runs
#      the gate, which then skips the policy check and merges.
#   9  verification-readiness: repair config.verify_commands and restart; preserve
#      card/worktree/approval state. Never bounce to Build or retry a rebase.
#      On GitLab also: the login may not merge into the base, or the project
#      forbids squashing. The line it prints says which.
#   10 GitLab only: GitLab does not merge this change, and waiting will not help —
#      on a shared board another target than the board's base or no right to lock,
#      a draft, an open thread, a required pipeline that is red, missing or still
#      running after 30 minutes. Stdout has `forge-refused: <reason> — <what>`; the
#      card → Blocked with that line, and the board goes on.
#   64, 66  called wrongly; unusable config or login
#   79 required GitHub evidence unavailable: local run halt; preserve card and
#      approval state, stop dispatch, and explicitly restart after diagnosis.
#      With a `state` (LOST, UNKNOWN) in the JSON on stdout, only this card stops.
#   8  🙋 needs you — the PR has migrations for a database the robot may not
#      touch (merge_policy → migrations.allowed_envs), an allowed migrate command
#      failed, or a human-only step is declared (`needs-you:` line in the PR body,
#      or migrations.human_steps). Stdout lists the exact commands as
#      `needs-you: <command>` lines. Card → Blocked with the 🙋 template; once the
#      current request has verified trusted-human approval, the gate re-runs and
#      merges.
#
# MERGE POLICY AND MIGRATIONS (config, all optional — defaults shown in
# references/config-schema.json)
#
#   merge_policy: { default: "auto"|"human", auto_max_lines: 400, size_exclude,
#                   always_human: { <category>: {labels, paths, keywords} } }
#   migrations:   { globs, allowed_envs, target_env, commands: {<env>: cmd},
#                   human_steps }
#
# Detection reads the PR's labels, changed paths and the diff's ADDED lines
# (keywords, case-insensitive). The policy is checked before verification — a
# card a human will merge does not need the gate's build proof spent on it —
# and migrations run after verification, inside the lock, right before the
# merge. `--dry-run` reports both and runs neither.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
forge() { python3 "$HERE/super-board-forge.py" "$@" --config "$CONFIG" ${REPO:+--repo "$REPO"}; }

CONFIG=""; PR=""; LOCK_TIMEOUT=1800; STALE_AFTER=""; DRY=0; EXPECT_HEAD=""; SUBJECT=""; MSG_FILE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --config)        CONFIG="$2"; shift 2 ;;
    --pr)            PR="$2"; shift 2 ;;
    --expect-head)   EXPECT_HEAD="$2"; shift 2 ;;
    --subject)       SUBJECT="$2"; shift 2 ;;
    --body-file)     MSG_FILE="$2"; shift 2 ;;
    --lock-timeout)  LOCK_TIMEOUT="$2"; shift 2 ;;
    --stale-after)   STALE_AFTER="$2"; shift 2 ;;
    --dry-run)       DRY=1; shift ;;
    *) echo "unknown arg: $1" >&2; exit 64 ;;
  esac
done
[ -n "$CONFIG" ] && [ -e "$CONFIG" ] || { echo "config not found: ${CONFIG:-<unset>}" >&2; exit 66; }
[ -n "$PR" ] || { echo "--pr <number> is required" >&2; exit 64; }
[ -z "$MSG_FILE" ] || [ -r "$MSG_FILE" ] || { echo "--body-file not readable: $MSG_FILE" >&2; exit 66; }
# A lock is presumed abandoned only well past the point a caller stops waiting,
# so a slow-but-alive merge is never stolen from. The floor matters as much as
# the multiple: an impatient caller (say --lock-timeout 6 in a test) would
# otherwise outlive 3x its own wait and reap a lock that was never abandoned.
# Nothing this gate does legitimately exceeds half an hour, so half an hour is
# the earliest anything may be presumed dead.
STALE_FLOOR=1800
if [ -z "$STALE_AFTER" ]; then
  STALE_AFTER=$(( LOCK_TIMEOUT * 3 ))
  [ "$STALE_AFTER" -lt "$STALE_FLOOR" ] && STALE_AFTER="$STALE_FLOOR"
fi

CONFIG_JSON=$(cat "$CONFIG")
printf '%s\n' "$CONFIG_JSON" | python3 "$HERE/super-board-verification-ready.py" --config -
BASE=$(echo "$CONFIG_JSON" | jq -r '.base_branch // "main"')
FORGE=$(echo "$CONFIG_JSON" | jq -r '.forge // "github"')
if [ "$FORGE" = gitlab ]; then
  REPO=$(echo "$CONFIG_JSON" | jq -r '.gitlab.project // ""')
else
  REPO=$(echo "$CONFIG_JSON" | jq -r '.repo.remote // ""' | sed -E 's#^https?://github\.com/##; s#\.git$##')
fi
REPO_PATH=$(echo "$CONFIG_JSON" | jq -r '.repo.path // "."')
export SB_REPO_PATH="$REPO_PATH"
# Read with a while-loop rather than `mapfile`: macOS ships bash 3.2 and every
# other script in this repo runs there, so this one does too.
VERIFY=()
while IFS= read -r line; do
  if [[ "$line" =~ [^[:space:]] ]]; then VERIFY+=("$line"); fi
done < <(echo "$CONFIG_JSON" | jq -r '.verify_commands[] | select(test("\\S"))')

# Defend the shell boundary too: extraction must leave a command to execute.
if [ "${#VERIFY[@]}" -eq 0 ]; then
  echo "verification-readiness: verify_commands yielded no usable shell commands; repair the project config and restart the board." >&2
  exit 9
fi
forge run check
# Several machines share this board: the mutex is the lock of the target branch on GitLab.
SHARED=$(echo "$CONFIG_JSON" | jq -r '(.forge == "gitlab") and ((try .distributed.enabled catch false) == true)')

LOCK_DIR="${REPO_PATH}/.claude/super-board/inflight/merge.lock"
mkdir -p "$(dirname "$LOCK_DIR")"

say() { echo "[merge-gate #${PR}] $*" >&2; }

# ---- would the forge merge it? ---------------------------------------------
# GitLab refuses a merge for reasons git knows nothing about, and says which.
# GitHub is not asked: its answer covers text conflicts, which the check below finds.
refused() { # <reason> → the exit code of the table above
  local what
  case "$1" in
    conflict|need_rebase)
      say "GitLab says: $1. This is a rebase pass for the Builder lane, not a Blocked card"; exit 5 ;;
    no_permission)
      echo "verification-readiness: this login may not merge into ${BASE}. Allow its role in the protected-branch rule of ${BASE}, then restart the board. Nothing was merged." >&2; exit 9 ;;
    squash_never)
      echo "verification-readiness: the GitLab project forbids squashing. Set 'Squash commits when merging' to Allow or higher, then restart the board. Nothing was merged." >&2; exit 9 ;;
    draft) what="it is still a draft" ;;
    threads) what="a review thread is open, and the project wants every one resolved" ;;
    pipeline) what="the project requires a green pipeline; this one failed, was canceled or skipped, or there is none" ;;
    pipeline_running) what="the project requires a green pipeline, and it is still running" ;;
    target) what="it does not go into ${BASE}, the branch this board merges into" ;;
    lock_denied) what="the remote refused the merge lock of ${BASE}; the bot must be able to push sb-lock/** branches" ;;
    *) what="GitLab does not merge it" ;;
  esac
  echo "forge-refused: $1 — $what"
  say "GitLab does not merge this change ($1) — card → Blocked with the line above"
  exit 10
}
PIPELINE_WAIT=1800
# Returns when nothing stands in the way, or when the guards below say it better.
# A pipeline is waited for only without the lock: nothing is held and nothing is
# written then, so a wait that is cut off can simply be started again.
ask_forge() { # <seconds to wait for a running pipeline>
  local now reason waited=0
  NOT_OPEN=false
  [ "$FORGE" = gitlab ] || return 0
  while :; do
    now=$(forge change mergeable "$PR") || exit $?
    reason=$(echo "$now" | jq -r '.reason // empty')
    [ -n "$reason" ] || return 0
    [ "$reason" != not_open ] || { NOT_OPEN=true; return 0; }
    case "$(echo "$now" | jq -r '.headRefOid')" in "$EXPECT_HEAD"*) : ;; *) return 0 ;; esac
    [ "$reason" = pipeline_running ] && [ "$waited" -lt "$1" ] || refused "$reason"
    [ $(( waited % 300 )) -ne 0 ] || say "waiting for the pipeline (${waited}s of at most $1s; no lock is held)"
    sleep 30; waited=$(( waited + 30 ))
  done
}
[ "$DRY" -eq 0 ] || PIPELINE_WAIT=0
ask_forge "$PIPELINE_WAIT"

# ---- the mutex -------------------------------------------------------------
# mkdir is atomic: it succeeds for exactly one caller and fails for the rest.
# The pid/date inside is for a human reading a stuck lock, never for logic.
acquire() {
  local waited=0
  while ! mkdir "$LOCK_DIR" 2>/dev/null; do
    # A lock older than the timeout belongs to a process that died holding it.
    # Reaping it is safe because the only thing it guards is a merge, and a dead
    # merge has already either landed or not.
    if [ -f "$LOCK_DIR/at" ]; then
      local age=$(( $(date +%s) - $(cat "$LOCK_DIR/at" 2>/dev/null || echo 0) ))
      if [ "$age" -gt "$STALE_AFTER" ]; then
        say "reaping a lock abandoned ${age}s ago (stale-after ${STALE_AFTER}s) by pid $(cat "$LOCK_DIR/pid" 2>/dev/null || echo '?')"
        rm -rf "$LOCK_DIR"; continue
      fi
    fi
    [ "$waited" -ge "$LOCK_TIMEOUT" ] && return 1
    sleep 5; waited=$(( waited + 5 ))
  done
  date +%s > "$LOCK_DIR/at"; echo "$$" > "$LOCK_DIR/pid"; echo "$PR" > "$LOCK_DIR/pr"
  return 0
}
release() { rm -rf "$LOCK_DIR"; }

# On a shared board the lock is never taken over, whatever its age: only a person
# can know that the other machine has stopped. MERGING is true while a merge may
# be under way; the lock then stays, so that nobody merges on top of a guess.
HELD=false; MERGING=false
acquire_shared() {
  local head answer state rc waited=0
  head=$(forge change get "$PR" --fields headRefOid) || exit $?
  head=$(echo "$head" | jq -r .headRefOid)
  case "$head" in "$EXPECT_HEAD"*) : ;; *) return 0 ;; esac  # the head guard below says so
  while :; do
    rc=0; answer=$(forge claim merge "$PR" --head "$head" --owner $$) || rc=$?
    [ "$rc" -ne 0 ] || { HELD=true; return 0; }
    state=$(echo "$answer" | jq -r '.state // empty')
    if [ "$rc" -eq 11 ]; then
      if [ "$waited" -ge "$LOCK_TIMEOUT" ] || [ "$(echo "$answer" | jq -r '.stale // false')" = true ]; then
        echo "$answer"
        say "another merge into ${BASE} holds the lock (waited ${waited}s). Nothing was merged; the card stays in Review$(
          echo "$answer" | jq -r 'if .stale then ". The lock is stale: worker \(.claim.worker_id), claim \(.claim.claim_id) stopped renewing it" else "" end')"
        exit 4
      fi
      [ $(( waited % 300 )) -ne 0 ] || say "waiting for the merge lock of ${BASE} (${waited}s of at most ${LOCK_TIMEOUT}s)"
      sleep 30; waited=$(( waited + 30 )); continue
    fi
    if [ "$rc" -eq 69 ]; then
      [ "$(echo "$answer" | jq -r '.reason // empty')" != head_moved ] || return 0
      [ "$state" = DENIED ] && refused lock_denied
      refused "$(echo "$answer" | jq -r '.cause // .reason // "refused"')"
    fi
    # Nobody knows whether the lock arrived. No merge was sent under it, so it can go.
    [ "$state" != UNKNOWN ] || [[ "$(echo "$answer" | jq -r '.name // empty')" != merge-* ]] || { HELD=true; release; }
    echo "$answer"; exit "$rc"
  done
}
if [ "$SHARED" = true ]; then
  release() {
    [ "$HELD" = true ] || return 0
    if [ "$MERGING" = true ]; then
      say "the merge lock of ${BASE} is kept: nobody knows whether PR #${PR} was merged. A person has to look"
      return 0
    fi
    HELD=false
    forge claim merge-end >/dev/null || say "the merge lock of ${BASE} is not given back; see the line above"
  }
  [ "$DRY" -eq 1 ] || acquire_shared
else
  acquire || { say "could not take the merge lock within ${LOCK_TIMEOUT}s"; exit 4; }
fi
trap release EXIT

say "lock taken; verifying against ${BASE} as it is now"

# ---- the freshness check ---------------------------------------------------
# Done in a throwaway worktree so the branch under test is never mutated: the
# gate proves a merge, it does not perform one locally and it never pushes.
SCRATCH=$(mktemp -d)
cleanup() { git -C "$REPO_PATH" worktree remove --force "$SCRATCH" 2>/dev/null || true; rm -rf "$SCRATCH" "${META:-}" "${DIFF:-}"; release; }
trap cleanup EXIT

# ---- the head guard --------------------------------------------------------
# Review evidence belongs to one commit. If the branch moved after the Reviewer
# passed it, the tests it reran and the diff it read describe something else.
HEAD=$(forge change get "$PR" --fields headRefName,headRefOid) || exit $?
read -r HEAD_REF HEAD_SHA <<<"$(echo "$HEAD" | jq -r '.headRefName + " " + .headRefOid')"
[ -n "${HEAD_SHA:-}" ] || { say "could not read the PR head"; exit 1; }
STATE=$(forge change get "$PR" --fields state,mergeCommit,headRefOid) || exit $?
if [ "$(echo "$STATE" | jq -r .state)" = MERGED ]; then
  say "already merged; no verification, migration, or merge is repeated"
  exit 0
fi
[ "$(echo "$STATE" | jq -r .state)" = OPEN ] || { say "PR is closed; refusing merge"; exit 3; }
if [ -n "$EXPECT_HEAD" ]; then
  case "$HEAD_SHA" in
    "$EXPECT_HEAD"*) : ;;
    *) say "head moved: reviewed ${EXPECT_HEAD}, PR head is now ${HEAD_SHA}"
       say "the review evidence is void — send the card back to Review"
       exit 6 ;;
  esac
else
  say "WARNING: no --expect-head; pinning the head read now (${HEAD_SHA}), not the reviewed one"
fi

# ---- merge policy + migration plan ----------------------------------------
# One read of the PR's labels, paths, size and body plus its diff, classified by
# super-board-merge-policy.py (beside this script). Unreadable → human: a policy
# the gate cannot evaluate must not default to "merge".
read_metadata() { forge change get "$PR" --fields labels,files,additions,deletions,changedFiles,body > "$META"; }
# Outside $SCRATCH: `git worktree add` below needs that directory empty.
META=$(mktemp); DIFF=$(mktemp)
read_metadata
RC=0
forge change diff "$PR" --meta "$META" > "$DIFF" || RC=$?
if [ "$RC" -eq 69 ] && [ "$(jq -r '.reason // empty' "$DIFF" 2>/dev/null)" = diff_cut ]; then
  echo "human-gate: diff — GitLab did not give the whole diff, so nothing could check what it changes"
  say "a human reviews and merges this one; a done cannot approve what nobody could read"; exit 7
fi
[ "$RC" -eq 0 ] || exit "$RC"
PLAN=$(python3 "$HERE/super-board-merge-policy.py" --config "$CONFIG" --meta "$META" --diff "$DIFF") || {
  echo "human-gate: policy — could not classify the PR (unreadable metadata)"
  say "merge policy could not be evaluated — a human merges this one"; exit 7; }

# The label is display-only. A request posted before `done` pins the exact head
# and policy/commands. Re-read trusted approval evidence; never mint it here.
APPROVED=false
approval_check() {
  APPROVAL=$(python3 "$HERE/super-board-approval.py" --config "$CONFIG" --repo "$REPO" --pr "$PR" \
    --head "$HEAD_SHA" --plan "$PLAN") || APPROVAL='{"approved":false}'
  forge run check || exit $?
  APPROVED=$(echo "$APPROVAL" | jq -r '.approved // false')
  local pressed
  pressed=$(echo "$APPROVAL" | jq -r '.pressed // [] | join(", ")')
  [ -z "$pressed" ] || say "${pressed} pressed Approve. The button does not count here: comment done after the request"
}
approval_request() {
  python3 "$HERE/super-board-approval.py" --request --config "$CONFIG" --repo "$REPO" --pr "$PR" \
    --head "$HEAD_SHA" --plan "$PLAN"
}
HUMAN=$(echo "$PLAN" | jq -r '.human[] | "human-gate: \(.category) — \(.why)"')
if [ -n "$HUMAN" ] || [ "$(echo "$PLAN" | jq '.needs_you | length')" -gt 0 ]; then
  approval_check
fi
if [ -n "$HUMAN" ] && [ "$APPROVED" != true ]; then
  echo "$HUMAN"
  echo "$PLAN" | jq -r '.needs_you[] | "needs-you: " + .'
  approval_request
  say "merge policy: waiting for a trusted human to approve this exact head"; exit 7
fi

git -C "$REPO_PATH" fetch origin "$HEAD_REF" "$BASE" --quiet

git -C "$REPO_PATH" worktree add --detach "$SCRATCH" "$HEAD_SHA" --quiet 2>/dev/null || {
  say "could not create a scratch worktree for ${HEAD_REF}@${HEAD_SHA}"; exit 5; }

if ! git -C "$SCRATCH" merge "origin/${BASE}" --no-edit --quiet 2>/dev/null; then
  CONFLICTS=$(git -C "$SCRATCH" diff --name-only --diff-filter=U | tr '\n' ' ')
  say "the base does not merge in cleanly — conflicts: ${CONFLICTS}"
  say "this is a rebase pass for the Builder lane, not a Blocked card"
  exit 5
fi

for cmd in "${VERIFY[@]}"; do
  say "verify: ${cmd}"
  if ! ( cd "$SCRATCH" && eval "$cmd" ) >"$SCRATCH/.verify.log" 2>&1; then
    say "FAILED: ${cmd}"
    tail -30 "$SCRATCH/.verify.log" >&2
    say "the branch is stale against ${BASE} — send it back to Build for a rebase pass"
    exit 2
  fi
done
say "verified green against ${BASE} (${#VERIFY[@]} command(s))"

forge run check
ask_forge 0
if [ "$NOT_OPEN" = true ]; then
  say "the change was merged or closed by someone else during verification"
  [ "$(forge change get "$PR" --fields state | jq -r .state)" = MERGED ] && exit 0
  exit 3
fi

# ---- migrations (inside the lock, after the build proof) -------------------
# Run the configured migrate command for every allowed env, from the verified
# scratch tree. Collect, never stop early, so a human gets every command at once.
NEEDS=()
while IFS= read -r line; do [ -n "$line" ] && NEEDS+=("$line"); done \
  < <(echo "$PLAN" | jq -r '.needs_you[]')
if [ "$(echo "$PLAN" | jq '.migrations | length')" -gt 0 ]; then
  say "migrations in this PR: $(echo "$PLAN" | jq -r '.migrations | join(" ")')"
  while IFS=$'\t' read -r env cmd; do
    [ -n "$env" ] || continue
    if [ "$DRY" -eq 1 ]; then say "dry run: would migrate ${env}: ${cmd}"; continue; fi
    say "migrate ${env}: ${cmd}"
    forge run check
    if ! ( cd "$SCRATCH" && eval "$cmd" ) >"$SCRATCH/.migrate.log" 2>&1; then
      say "FAILED: migrate ${env}"; tail -20 "$SCRATCH/.migrate.log" >&2
      NEEDS+=("${cmd}   # ${env}: failed in the merge gate — fix, run it, then mark done")
    fi
  done < <(echo "$PLAN" | jq -r '.run[] | [.env, .cmd] | @tsv')
fi
if [ "${#NEEDS[@]}" -gt 0 ]; then
  if [ "$APPROVED" = true ] && [ "$(echo "$PLAN" | jq '.needs_you | length')" -eq "${#NEEDS[@]}" ]; then
    say "a trusted human confirmed the current head and human steps"
  else
    for n in "${NEEDS[@]}"; do echo "needs-you: $n"; done
    approval_request
    say "🙋 needs you before this merges — card → Blocked with the commands above"
    exit 8
  fi
fi

# An approval can be superseded while verification/migrations run. Re-read just
# before merging; the merge itself is pinned to the reviewed commit.
if [ "$APPROVED" = true ]; then
  # Code remains pinned; body-declared human steps and config can change without
  # a commit. Reclassify them too instead of reusing the old approval scope.
  read_metadata
  PLAN=$(python3 "$HERE/super-board-merge-policy.py" --config "$CONFIG" --meta "$META" --diff "$DIFF") || {
    say "human approval scope could not be refreshed"; exit 7; }
  approval_check
  if [ "$APPROVED" != true ]; then
    approval_request
    say "human approval changed during verification; keep the card Blocked"
    if [ -n "$HUMAN" ]; then exit 7; else exit 8; fi
  fi
fi

# ---- the merge -------------------------------------------------------------
if [ "$DRY" -eq 1 ]; then
  say "dry run: would squash-merge PR #${PR}"
  exit 0
fi

# The lock keeps out the other gates, not a person at the web button.
if [ "$SHARED" = true ]; then
  TIP=$(git -C "$REPO_PATH" ls-remote origin "refs/heads/${BASE}" | cut -f1) || TIP=""
  if [ -z "$TIP" ] || ! git -C "$SCRATCH" merge-base --is-ancestor "$TIP" HEAD 2>/dev/null; then
    say "${BASE} moved during the verification, or cannot be read: what was verified is not what would be merged"
    say "nothing was merged; the card stays in Review and the next wave verifies it again"
    exit 4
  fi
  forge run check
  MERGING=true
fi

# The forge refuses if anything was pushed after HEAD_SHA, including during the
# verification run above; a lost response is checked there, never merged again.
RC=0
ANSWER=$(forge change merge "$PR" --sha "$HEAD_SHA" ${SUBJECT:+--subject "$SUBJECT"} ${MSG_FILE:+--body-file "$MSG_FILE"}) || RC=$?
if [ "$SHARED" = true ]; then
  case "$RC" in
    0|64|66|69) MERGING=false ;;  # merged, refused, or never sent
    *) # A lock says no before the merge is sent; "sent" is false when nothing at all was.
      if echo "$ANSWER" | jq -e '.state or .sent == false' >/dev/null 2>&1; then MERGING=false; fi
      [ -z "$ANSWER" ] || echo "$ANSWER" ;;
  esac
fi
if [ "$RC" -eq 0 ]; then
  say "merged ${HEAD_SHA}"
  # Post-merge tidy-up: drop worktrees and local branches the merge just made
  # redundant. Optional (only when the cleanup-wt hook is installed), local-only, and it
  # can never fail the merge that already happened.
  if [ -f "$REPO_PATH/.claude/hooks/cleanup-wt.py" ]; then
    ( cd "$REPO_PATH" && python3 .claude/hooks/cleanup-wt.py --post-merge --base "$BASE" </dev/null ) >&2 || true
  fi
  exit 0
fi
if [ "$RC" -eq 69 ] && [ "$(echo "$ANSWER" | jq -r '.reason // empty')" = head_moved ]; then
  say "head moved during the gate: the PR head is no longer the verified ${HEAD_SHA}"
  say "the review evidence is void — send the card back to Review"
  exit 6
fi
if [ "$FORGE" = gitlab ] && [ "$RC" -eq 69 ]; then
  refused "$(echo "$ANSWER" | jq -r '.cause // .reason // "refused"')"
fi
exit "$RC"
