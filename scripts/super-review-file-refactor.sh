#!/usr/bin/env bash
# super-review-file-refactor.sh — file a deepening opportunity spotted during review.
#
# Super Review's gate is merge-or-bounce. A shallow module in an otherwise-correct
# diff is a future ticket, not a reason to hold a green PR — so this script files
# the card and gets out of the way. Missing optional column configuration is a
# warning; unavailable required evidence or an unknown write outcome pauses the
# run (79) while preserving any issue already created. No mutation is retried.
#
# A card with real acceptance criteria lands in Ready; one without lands in Backlog.
# A bare note has had no human eyes on it; auto-promoting it to Ready would feed the
# build lane work nobody asked for. It waits for `super-board lint` like any other
# unrefined ticket.
#
# Usage:
#   super-review-file-refactor.sh --config <config.json> \
#     --title "<one-line shape problem>" \
#     --body-file <path.md> \
#     --fingerprint "<module>|<shape-problem>" \
#     [--files "src/a.ts,src/b.ts"] [--strength strong|worth-exploring|speculative] \
#     [--area <area>] [--pr <number>] [--column <name>]
#
# Stdout: the issue number (new, or the existing one on a fingerprint hit). When another
# machine works on that one, it gets no comment and stderr says so (exit 0).
set -euo pipefail

CONFIG=""; TITLE=""; BODY_FILE=""; FINGERPRINT=""
FILES=""; STRENGTH="worth-exploring"; AREA=""; PR=""; COLUMN=""

while [ $# -gt 0 ]; do
  case "$1" in
    --config)      CONFIG="$2"; shift 2 ;;
    --title)       TITLE="$2"; shift 2 ;;
    --body-file)   BODY_FILE="$2"; shift 2 ;;
    --fingerprint) FINGERPRINT="$2"; shift 2 ;;
    --files)       FILES="$2"; shift 2 ;;
    --strength)    STRENGTH="$2"; shift 2 ;;
    --area)        AREA="$2"; shift 2 ;;
    --pr)          PR="$2"; shift 2 ;;
    --column)      COLUMN="$2"; shift 2 ;;
    *) echo "unknown arg: $1" >&2; exit 64 ;;
  esac
done

[ -n "$CONFIG" ] && [ -e "$CONFIG" ] || { echo "config not found: ${CONFIG:-<unset>}" >&2; exit 66; }
[ -n "$TITLE" ]       || { echo "--title is required" >&2; exit 64; }
[ -n "$FINGERPRINT" ] || { echo "--fingerprint is required (dedupe key)" >&2; exit 64; }
[ -n "$BODY_FILE" ] && [ -r "$BODY_FILE" ] || { echo "--body-file missing or unreadable: ${BODY_FILE:-<unset>}" >&2; exit 66; }

# Enum-check loudly. A typo here becomes a label nobody filters on, and the card
# quietly never surfaces in an architecture sweep.
case "$STRENGTH" in
  strong|worth-exploring|speculative) ;;
  *) echo "--strength must be strong|worth-exploring|speculative (got: $STRENGTH)" >&2; exit 64 ;;
esac

# Ticket format: writing-standard.md § 3. The Reviewer writes Problem, Context and
# Fix; Acceptance Criteria, Risk and Blocked by are appended below when absent.
MISSING=""
for s in "Problem" "Context" "Fix"; do
  grep -qiE "^#{1,3}[[:space:]]+${s}[[:space:]]*$" "$BODY_FILE" || MISSING="${MISSING}${MISSING:+, }${s}"
done
[ -z "$MISSING" ] || { echo "body is missing required section(s): ${MISSING} (writing-standard.md § 3)" >&2; exit 66; }

OWNER=$(jq -r '.project.owner' "$CONFIG")
NUMBER=$(jq -r '.project.number' "$CONFIG")
REMOTE=$(jq -r '.repo.remote // empty' "$CONFIG")
forge() { python3 "$(dirname "${BASH_SOURCE[0]}")/super-board-forge.py" "$@" --config "$CONFIG"; }
forge run check || exit $?

# The write needs a repo name when the CWD is a worktree of a different remote; the
# reviewer always runs from one, so resolve it rather than trusting the CWD.
LIVE=(); [ -n "$REMOTE" ] || LIVE=(--live)
REPO_NAME=$(forge repo get ${LIVE[@]+"${LIVE[@]}"} --fields nameWithOwner | jq -r .nameWithOwner) || exit $?
REPO_FLAG=(); [ -z "$REMOTE" ] || REPO_FLAG=(--repo "$REPO_NAME")

# --- dedupe -----------------------------------------------------------------
# The fingerprint is stamped into the body as an HTML comment so it survives
# edits to the prose and stays invisible on the rendered issue.
STAMP="<!-- super-review-fingerprint: ${FINGERPRINT} -->"
ISSUES_JSON=$(forge issue history --repo "$REPO_NAME" --fields number,state,body) || exit $?
EXISTING=$(printf '%s' "$ISSUES_JSON" | jq -r --arg fingerprint "$FINGERPRINT" '[.[] | select(.state == "OPEN" and any(.body | splits("\\s+"); . == $fingerprint)) | .number] | first // empty')


if [ -n "$EXISTING" ]; then
  # Same shape problem, seen again on a later PR. Add the sighting, don't stack cards.
  forge issue comment "$EXISTING" ${REPO_FLAG[@]+"${REPO_FLAG[@]}"} \
    --body "Seen again during review${PR:+ of #${PR}}.

$(cat "$BODY_FILE")" >/dev/null || {
    RC=$?
    [ "$RC" -eq 11 ] || exit "$RC"
    echo "warn: #${EXISTING} is worked on by someone else, so it got no comment" >&2
  }
  echo "$EXISTING"
  exit 0
fi

# Where the card lands, and it is decided by the card, not by a default.
#
# A card with real acceptance criteria is buildable, so it goes to `Ready` and the
# next wave takes it. A card without them is a note, and `Ready` feeds the Builder
# lane directly — so it goes to the holding column and waits for `super-board
# lint` like any other unrefined ticket.
#
# This used to be an unconditional `Backlog`, which was wrong twice over: it fed
# nothing to the loop even when the card was ready, and on a board with no
# `Backlog` column it produced cards with no Status at all.
if [ -z "$COLUMN" ]; then
  if grep -qiE '^## +Acceptance criteria *$' "$BODY_FILE"; then COLUMN="Ready"; else COLUMN="Backlog"; fi
fi

# --- create -----------------------------------------------------------------
BODY_TMP=$(mktemp)
trap 'rm -f "$BODY_TMP"' EXIT
{
  cat "$BODY_FILE"

  # Every card the loop can pick up needs these two sections, and a card filed
  # mid-wave by an agent is the one most likely to arrive without them. Six were
  # filed that way on 2026-08-21 and every one had to be completed by hand before
  # it could move: a missing `## Blocked by` is not the same as `- None.`, so the
  # wave planner correctly refuses to guess and the card sits in Todo forever.
  #
  # Appended only when absent, so a caller that wrote its own keeps it.
  if ! grep -qiE '^## +Acceptance criteria *$' "$BODY_FILE"; then
    echo
    echo "## Acceptance Criteria"
    echo
    echo "- [ ] _Not written by the Reviewer that filed this. Run \`super-board lint\` on this card"
    echo "      before it is built — a card graded against criteria nobody wrote is graded against"
    echo "      nothing._"
  fi
  if ! grep -qiE '^## +Risk *$' "$BODY_FILE"; then
    echo
    echo "## Risk"
    echo
    echo "🟡 **Medium** · not assessed by the Reviewer that filed this; lint sets it."
  fi
  if ! grep -qiE '^## +Blocked by *$' "$BODY_FILE"; then
    echo
    echo "## Blocked by"
    echo
    echo "- None."
    echo
    echo "> Filed mid-review with nothing blocking it. Stated explicitly rather than left silent:"
    echo "> the wave planner treats a missing section as unreadable, not as None."
  fi

  echo
  echo "---"
  echo
  if [ -n "$FILES" ]; then
    echo "**Files:** $(echo "$FILES" | tr ',' '\n' | sed 's/^/`/; s/$/`/' | paste -sd ', ' -)"
  fi
  if [ -n "$PR" ]; then echo "**Spotted reviewing:** #${PR}"; fi
  echo "**Recommendation strength:** ${STRENGTH}"
  echo
  echo "_Filed by Super Review. Not a merge blocker — the PR that surfaced this merged._"
  echo "_Run \`improve-codebase-architecture\` against this card to design the fix._"
  echo
  echo "$STAMP"
} > "$BODY_TMP"

LABELS=("refactor" "source:review" "strength:${STRENGTH}")
if [ -n "$AREA" ]; then LABELS+=("area:${AREA}"); fi

# Labels may not exist yet on a fresh repo. Create them best-effort; creating an
# issue fails on an unknown label, which would lose the finding entirely.
for l in "${LABELS[@]}"; do
  forge run check || exit $?
  forge label ensure "$l" ${REPO_FLAG[@]+"${REPO_FLAG[@]}"} --color BFD4F2 --best-effort >/dev/null 2>&1 || true
done

LABEL_ARGS=()
for l in "${LABELS[@]}"; do LABEL_ARGS+=(--label "$l"); done

# Title: `♻️ [refactor] <scope>: <title>`; scope = --area, else the fingerprint's module.
# --title is the bare problem. A caller that followed the house format passes
# `<emoji> [<kind>] <scope>: <subject>`; drop that prefix so it is not doubled. Only a
# leading all-non-ASCII word (the emoji) triggers it, so `Map [x] fields: keep order` stays.
TITLE=$(printf '%s' "$TITLE" | LC_ALL=C sed -E 's/^[^ -~]{1,16} \[[a-z-]+\] [^:]{1,40}: //')
SCOPE="${AREA:-${FINGERPRINT%%|*}}"
SCOPE=$(echo "${SCOPE:-code}" | tr '[:upper:]' '[:lower:]' | sed -E 's#[^a-z0-9._/-]+#-#g; s#^-+|-+$##g')
ISSUE=$(forge issue create ${REPO_FLAG[@]+"${REPO_FLAG[@]}"} \
  --title "♻️ [refactor] ${SCOPE:-code}: ${TITLE}" \
  --body-file "$BODY_TMP" \
  "${LABEL_ARGS[@]}") || { RC=$?; echo "fingerprint ${FINGERPRINT}: look for it before filing again" >&2; exit "$RC"; }

ISSUE_N=$(echo "$ISSUE" | jq -r .number)

# --- place on the board -----------------------------------------------------
# The holding column is deliberately NOT in the config's managed `columns` list,
# so the board may name it something else. Add the card either way and only then
# try to set Status. Exit 71 means filed but placement failed; 79 is a paused run.
#
# A CARD WITH NO STATUS IS NOT HARMLESS, which the first version of this comment
# claimed. Observed on a real board on 2026-08-20: the board's holding column was
# called `Todo`, this script asked for `Backlog`, and every card it filed landed
# with no Status at all. On a Kanban view that is not "visible" — it is in a
# No Status group nobody opens, which is strictly worse than the wrong column.
# So: try the requested name, then the known aliases, and only give up after all
# of them miss.
place_card() {
  local added item_id from column rc=0
  local -a candidates
  added=$(forge card add "$ISSUE_N" --url "$(echo "$ISSUE" | jq -r .url)") || return $?
  item_id=$(echo "$added" | jq -r .id) || return $?
  from=$(echo "$added" | jq -r '.status // empty')  # a shared board only: its move has to say where the card was
  # The requested name first, then the conventional aliases for "not started".
  # Ordered by intent: a holding column beats Ready, because a card filed by a
  # reviewer has no acceptance criteria and Ready feeds the build lane directly.
  # The fallback chain runs DOWNWARD in commitment, never upward. A request for
  # the holding column degrades to another holding column; it must never degrade
  # into `Ready`, because `Ready` feeds the Builder lane and the whole reason a
  # card was sent to a holding column is that nobody has written its criteria yet.
  # (Briefly it did degrade upward, and a note-quality card would have been built
  # on a board that happens to have no Backlog column — which is this repo's.)
  if [ "$COLUMN" = "Ready" ]; then
    candidates=("Ready" "Backlog" "Todo" "To do" "Triage" "Inbox")
  else
    candidates=("$COLUMN" "Backlog" "Todo" "To do" "Triage" "Inbox")
  fi
  column=$(forge card move "$ISSUE_N" "${candidates[@]}" --id "$item_id" ${from:+--from "$from"} | jq -r .status) || rc=$?
  if [ "$rc" -eq 3 ]; then
    echo "warn: this board has no '${COLUMN}' column and none of the usual aliases" >&2
    echo "warn: (Backlog, Todo, To do, Triage, Inbox) — #${ISSUE_N} is on the board with NO status," >&2
    echo "warn: which means it will not appear in any column. Add a holding column or pass --column." >&2
    return 0
  fi
  if [ "$rc" -eq 0 ] && [ "$column" != "$COLUMN" ]; then
    echo "note: no '${COLUMN}' column on this board — filed #${ISSUE_N} into '${column}'" >&2
  fi
  return "$rc"
}

if ! place_card; then
  echo "$ISSUE_N"
  forge run check || exit 79
  echo "warn: filed #${ISSUE_N} but could not place it on project ${OWNER}/${NUMBER}; inspect before retrying" >&2
  exit 71
fi

echo "$ISSUE_N"
