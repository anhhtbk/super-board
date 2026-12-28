#!/usr/bin/env bash
# super-qa-file-bug.sh — file one Super QA finding as a GitHub issue on the
# Super Ultimate QA project board.
#
# The QA loop runs unattended, so this is the carved exception to "ask before
# `gh issue create`" — every issue it files carries the `source:qa` label so a
# human can triage the whole stream with `gh issue list -l source:qa`.
#
# The division of labour: the agent writes evidence, this script writes
# machinery. It prepends `## Board summary`, appends the hidden `super-qa-meta`
# block, derives a fingerprint when none is given, and refuses bodies that would
# leave a future headless session re-discovering the bug from scratch: the body
# needs Problem · Context (lettered steps under Where) · Evidence (the folded
# 12-row table) · Fix · Acceptance Criteria (a checklist) · Risk — the ticket
# format in skills/super-board/references/writing-standard.md § 3.
#
# Usage:
#   super-qa-file-bug.sh --title "<one-line>" --body-file <path.md> \
#     [--kind bug|feature|ux|tests|docs|tech-debt] \
#     [--priority high|medium|low] \
#     [--category functional|visual|network|console|i18n|a11y|data|testability] \
#     [--area <area>] [--route <route>] [--spec <path>] [--iter <n>] \
#     [--fingerprint "<slug>|<tc>|<signature>"] \
#     [--suggested-skill super-build|super-qa|ui-refine-loop|super-review] \
#     [--check-body]      # run the body checks only, then exit (no gh calls)
#       (ui-refine-loop only labels a UI ticket; a human can run /ui-refine-loop —
#        the board never triggers it)
#
# Project resolution (per super-qa/SKILL.md → "Project resolution"):
#   owner  $SUPER_QA_PROJECT_OWNER, else the current repo's owner
#   title  $SUPER_QA_PROJECT_TITLE, else "Super Ultimate QA"
# Never falls back to the repo's primary project — column semantics differ.
#
# Column: "Bug", override with $SUPER_QA_TARGET_OPTION_NAME.
# Config: $SUPER_QA_CONFIG names one, else the project's active board.
# Body checks bypass: SUPER_QA_ALLOW_WEAK_BODY=1 (not during autonomous runs).
#
# Stdout: the issue number — new, or the existing one on a fingerprint hit. When another
# machine works on that one, it gets no comment and stderr says so (exit 0).
# Exits:  0 ok · 64 bad args · 66 unreadable/weak body · 70 GH API failure
#         71 issue filed but board promote failed (number still on stdout)
set -uo pipefail

TITLE=""; BODY_FILE=""; KIND="bug"; PRIORITY="medium"; CATEGORY=""
AREA=""; ROUTE=""; SPEC=""; ITER=""; FINGERPRINT=""; SUGGESTED_SKILL=""; CHECK_ONLY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --title)           TITLE="$2"; shift 2 ;;
    --body-file)       BODY_FILE="$2"; shift 2 ;;
    --kind)            KIND="$2"; shift 2 ;;
    --priority)        PRIORITY="$2"; shift 2 ;;
    --category)        CATEGORY="$2"; shift 2 ;;
    --area)            AREA="$2"; shift 2 ;;
    --route)           ROUTE="$2"; shift 2 ;;
    --spec)            SPEC="$2"; shift 2 ;;
    --iter)            ITER="$2"; shift 2 ;;
    --fingerprint)     FINGERPRINT="$2"; shift 2 ;;
    --suggested-skill) SUGGESTED_SKILL="$2"; shift 2 ;;
    --check-body)      CHECK_ONLY=1; shift ;;
    *) echo "unknown arg: $1" >&2; exit 64 ;;
  esac
done

die() { echo "$1" >&2; exit "$2"; }

[ -n "$TITLE" ] || die "--title is required" 64
[ -n "$BODY_FILE" ] && [ -r "$BODY_FILE" ] || die "--body-file missing or unreadable: ${BODY_FILE:-<unset>}" 66

# Enum-check every controlled vocabulary. A typo becomes a label nobody filters
# on, and the finding silently drops out of triage.
case "$KIND" in bug|feature|ux|tests|docs|tech-debt) ;;
  *) die "--kind must be bug|feature|ux|tests|docs|tech-debt (got: $KIND)" 64 ;; esac
case "$PRIORITY" in high|medium|low) ;;
  *) die "--priority must be high|medium|low (got: $PRIORITY)" 64 ;; esac
if [ -n "$CATEGORY" ]; then
  case "$CATEGORY" in functional|visual|network|console|i18n|a11y|data|testability) ;;
    *) die "--category must be one of functional|visual|network|console|i18n|a11y|data|testability (got: $CATEGORY)" 64 ;; esac
fi
if [ -n "$SUGGESTED_SKILL" ]; then
  case "$SUGGESTED_SKILL" in super-build|super-qa|ui-refine-loop|super-review) ;;
    *) die "--suggested-skill must be super-build|super-qa|ui-refine-loop|super-review (got: $SUGGESTED_SKILL; ui-refine-loop = UI ticket, a human can run /ui-refine-loop)" 64 ;; esac
fi

BODY_RAW=$(cat "$BODY_FILE")

# --- body guardrails --------------------------------------------------------
# A ticket that a future headless session cannot act on is worse than no ticket:
# it looks like tracked work while carrying none of the context. Reject early.
# Sections and the Evidence table: writing-standard.md § 3.
EVIDENCE_ROWS="error + stack|request / trace id|sentry|posthog replay|logs|screenshots|har / api sample|env + release|first / last seen|users affected|steps|expected / actual"

# section <name>: the body of one `## <name>` section, up to the next heading.
section() {
  echo "$BODY_RAW" | awk -v want="$1" '
    BEGIN { want = tolower(want) }
    /^#+[[:space:]]+/ { h = tolower($0); sub(/^#+[[:space:]]+/, "", h); sub(/[[:space:]]+$/, "", h); on = (h == want); next }
    on { print }'
}

if [ "${SUPER_QA_ALLOW_WEAK_BODY:-0}" != "1" ]; then
  MISSING=""
  for s in "Problem" "Context" "Evidence" "Fix" "Acceptance Criteria" "Risk"; do
    echo "$BODY_RAW" | grep -qiE "^#{1,3}[[:space:]]+${s}[[:space:]]*$" || MISSING="${MISSING}${MISSING:+, }${s}"
  done
  [ -z "$MISSING" ] || die "body is missing required section(s): ${MISSING} (writing-standard.md § 3)" 66

  section "Acceptance Criteria" | grep -qE '^[[:space:]]*- \[[ xX]\] ' \
    || die "Acceptance Criteria needs a checklist: one '- [ ] <checkable outcome>' per line" 66
  CONTEXT=$(section "Context")
  echo "$CONTEXT" | grep -qiE 'where:' \
    || die "Context needs a '- **Where:** <page>, \`<route>\`' line" 66
  echo "$CONTEXT" | grep -qE '^[[:space:]]+- [a-z]\. ' \
    || die "Context needs lettered steps under Where, one per line ('  - a. Sign in')" 66
  echo "$CONTEXT" | grep -qE '→' \
    && die "Context steps go one per line, never chained with arrows" 66

  # The Evidence table: all 12 rows, an empty one says "n/a — why".
  EV=$(section "Evidence" | tr '[:upper:]' '[:lower:]' | sed -E 's/[[:space:]]*\|[[:space:]]*/|/g')
  echo "$EV" | grep -q '<details>' || die "Evidence must be a folded table (<details><summary>…</summary> + table)" 66
  MISSROWS=""
  OLDIFS=$IFS; IFS='|'
  for row in $EVIDENCE_ROWS; do
    echo "$EV" | grep -qF "|${row}|" || MISSROWS="${MISSROWS}${MISSROWS:+, }${row}"
  done
  IFS=$OLDIFS
  [ -z "$MISSROWS" ] || die "Evidence table is missing row(s): ${MISSROWS} — write 'n/a — <why>' for one you could not capture" 66

  # Placeholder sweep, outside fenced code (a HAR snippet legitimately contains
  # angle brackets; an unfilled `<one sentence: what is wrong>` does not).
  PROSE=$(echo "$BODY_RAW" | awk '/^```/{f=!f; next} !f' | sed 's/`[^`]*`//g')
  LEFTOVER=""
  echo "$PROSE" | grep -qE '(^|[^[:alnum:]])(TBD|TODO:)' && LEFTOVER="TBD/TODO:"
  # Template placeholders read like prose in angle brackets; real inline HTML is
  # a short known tag. Anything else with a space or a colon inside is a leftover.
  echo "$PROSE" | grep -qE '<[a-zA-Z][^>]*[[:space:]:][^>]*>' && LEFTOVER="${LEFTOVER}${LEFTOVER:+ and }<placeholder>"
  [ -z "$LEFTOVER" ] || die "body still contains unfilled placeholders (${LEFTOVER}) — fill them or set SUPER_QA_ALLOW_WEAK_BODY=1" 66
fi
[ "$CHECK_ONLY" -eq 0 ] || exit 0

# --- fingerprint ------------------------------------------------------------
# Deterministic by construction: the same finding on a later iteration must
# derive the same key, so iteration number is deliberately NOT an input.
if [ -z "$FINGERPRINT" ]; then
  FINGERPRINT="${KIND}|${ROUTE:-noroute}|${CATEGORY:-uncategorized}|$(echo "$TITLE" \
    | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/-/g; s/^-|-$//g')"
fi

forge() { python3 "$(dirname "${BASH_SOURCE[0]}")/super-board-forge.py" "$@" ${SUPER_QA_CONFIG:+--config "$SUPER_QA_CONFIG"}; }
forge run check || exit $?

# --- project resolution -----------------------------------------------------
OWNER="${SUPER_QA_PROJECT_OWNER:-}"
if [ -z "$OWNER" ]; then
  OWNER=$(forge repo get --live --fields owner | jq -r .owner.login) || exit $?
fi
PROJECT_TITLE="${SUPER_QA_PROJECT_TITLE:-Super Ultimate QA}"
TARGET_COLUMN="${SUPER_QA_TARGET_OPTION_NAME:-Bug}"

# Do NOT silently fall back to the repo's primary project — its columns mean
# different things, and QA cards would enter a lane that never expects them.
QA_BOARD=$(forge board inspect --title "$PROJECT_TITLE" --owner "$OWNER") || {
  RC=$?
  [ "$RC" -eq 3 ] || exit "$RC"
  die "no project titled '${PROJECT_TITLE}' under ${OWNER} — create one, or set SUPER_QA_PROJECT_TITLE" 70
}

# --- dedupe -----------------------------------------------------------------
REPO_NAME="${SUPER_QA_REPO:-}"
if [ -z "$REPO_NAME" ]; then
  REPO_NAME=$(forge repo get --live --fields nameWithOwner | jq -r .nameWithOwner) || exit $?
fi
ISSUES_JSON=$(forge issue history --repo "$REPO_NAME" --fields number,state,body) || exit $?
EXISTING=$(printf '%s' "$ISSUES_JSON" | jq -r --arg fingerprint "$FINGERPRINT" '[.[] | select(.state == "OPEN" and any(.body | splits("\\s+"); . == $fingerprint)) | .number] | first // empty')


if [ -n "$EXISTING" ]; then
  forge issue comment "$EXISTING" --repo "$REPO_NAME" --body "Seen again${ITER:+ on iteration ${ITER}}.

${BODY_RAW}" >/dev/null || {
    RC=$?
    [ "$RC" -eq 11 ] || exit "$RC"
    echo "warn: #${EXISTING} is worked on by someone else, so it got no comment" >&2
  }
  echo "$EXISTING"
  exit 0
fi

# --- compose ----------------------------------------------------------------
# Title: `<emoji> [<kind>] <scope>: <title>` (writing-standard.md § 3).
case "$KIND" in
  bug) BADGE="🐛 [bug]" ;; ux) BADGE="💄 [ui]" ;; feature) BADGE="✨ [feat]" ;;
  tests) BADGE="🧪 [test]" ;; docs) BADGE="📝 [docs]" ;; tech-debt) BADGE="♻️ [refactor]" ;;
esac
SCOPE="${AREA:-$(echo "${ROUTE:-}" | sed -E 's#^/+##; s#/+$##; s#[^A-Za-z0-9._-]+#-#g' | tr '[:upper:]' '[:lower:]')}"
SCOPE="${SCOPE:-app}"
FULL_TITLE="${BADGE} ${SCOPE}: ${TITLE}"

BODY_TMP=$(mktemp); BOARD_TMP=$(mktemp)
trap 'rm -f "$BODY_TMP" "$BOARD_TMP"' EXIT
{
  # Board summary sits first so the project card is readable without opening it.
  echo "## Board summary"
  echo "**${PRIORITY}** ${KIND}${CATEGORY:+ (${CATEGORY})}${ROUTE:+ on \`${ROUTE}\`}${AREA:+ — area \`${AREA}\`} · owner \`${SUGGESTED_SKILL:-unassigned}\`"
  echo
  echo "$BODY_RAW"

  # The wave planner reads `## Blocked by` to decide whether a card may start.
  # A MISSING section is not the same as `- None.`: the planner cannot tell "free"
  # from "nobody wrote it down", so it fail-safes and the card never gets picked
  # up. Bugs filed mid-wave on 2026-08-21 all arrived without one and sat in the
  # holding column until a human added the line by hand.
  #
  # `- None.` is the honest default here: a QA finding is reproducible against
  # code that already exists, which is what makes it actionable now.
  if ! echo "$BODY_RAW" | grep -qiE '^#{1,3}[[:space:]]+Blocked by[[:space:]]*$'; then
    echo
    echo "## Blocked by"
    echo
    echo "- None."
    echo
    echo "> Added by the filer. A QA finding reproduces against code that already ships, so"
    echo "> nothing gates it. Stated rather than left silent — a missing section reads as"
    echo "> unreadable to the wave planner, not as None."
  fi

  echo
  echo "<!-- super-qa-meta"
  echo "route: ${ROUTE:-none}"
  echo "spec: ${SPEC:-none}"
  echo "iteration: ${ITER:-none}"
  echo "area: ${AREA:-none}"
  echo "category: ${CATEGORY:-none}"
  echo "priority: ${PRIORITY}"
  echo "type: ${KIND}"
  echo "fingerprint: ${FINGERPRINT}"
  echo "-->"
} > "$BODY_TMP"

LABELS=("$KIND" "source:qa" "priority:${PRIORITY}")
if [ -n "$AREA" ]; then LABELS+=("area:${AREA}"); fi
if [ -n "$CATEGORY" ]; then LABELS+=("qa:${CATEGORY}"); fi
if [ -n "$SUGGESTED_SKILL" ]; then LABELS+=("skill:${SUGGESTED_SKILL}"); fi

# Creating an issue fails on an unknown label, which would lose the finding
# entirely. Create them best-effort first.
for l in "${LABELS[@]}"; do
  forge run check || exit $?
  forge label ensure "$l" --repo "$REPO_NAME" --color D93F0B --best-effort >/dev/null 2>&1 || true
done
LABEL_ARGS=()
for l in "${LABELS[@]}"; do LABEL_ARGS+=(--label "$l"); done

ISSUE=$(forge issue create --repo "$REPO_NAME" --title "$FULL_TITLE" --body-file "$BODY_TMP" "${LABEL_ARGS[@]}") \
  || { RC=$?; echo "fingerprint ${FINGERPRINT}: look for it before filing again" >&2; exit "$RC"; }
ISSUE_N=$(echo "$ISSUE" | jq -r .number)

# --- promote onto the board -------------------------------------------------
# Past this point the issue exists, so the number goes to stdout no matter what:
# exit 71 tells the caller "filed, needs a manual move" rather than losing it.
#
# The QA board is found by title, so it is not the one the config names. A forge
# without board titles answers null: there the config's own board takes the card.
echo "$QA_BOARD" > "$BOARD_TMP"
BOARD_CONFIG=(--config "$BOARD_TMP")
[ "$(echo "$QA_BOARD" | jq -r .project)" != null ] || BOARD_CONFIG=()
promote() {
  local added item_id from column rc=0
  added=$(forge card add "$ISSUE_N" --url "$(echo "$ISSUE" | jq -r .url)" ${BOARD_CONFIG[@]+"${BOARD_CONFIG[@]}"}) || return $?
  item_id=$(echo "$added" | jq -r .id) || return $?
  from=$(echo "$added" | jq -r '.status // empty')  # a shared board only: its move has to say where the card was
  # The requested name first, then the conventional aliases. A QA bug arrives
  # WITH a repro and evidence, so Ready is an honest fallback for it — unlike a
  # reviewer-filed refactor, which has neither and must wait for lint.
  #
  # Without this, a board whose columns do not include `Bug` lost every finding
  # to exit 71. Observed on a real board on 2026-08-20, whose Status options are
  # Todo/Ready/Building/QA/Review/Done/Blocked — no `Bug` among them.
  column=$(forge card move "$ISSUE_N" "$TARGET_COLUMN" Bug Ready Todo Backlog Triage --id "$item_id" ${from:+--from "$from"} ${BOARD_CONFIG[@]+"${BOARD_CONFIG[@]}"} | jq -r .status) || rc=$?
  if [ "$rc" -eq 3 ]; then
    echo "warn: no '${TARGET_COLUMN}' column and no alias (Bug, Ready, Todo, Backlog, Triage) on the Status field" >&2
  elif [ "$rc" -eq 0 ] && [ "$column" != "$TARGET_COLUMN" ]; then
    echo "note: no '${TARGET_COLUMN}' column on this board — filed the bug into '${column}'" >&2
  fi
  return "$rc"
}

if promote; then
  echo "$ISSUE_N"
else
  forge run check || { echo "$ISSUE_N"; exit 79; }
  echo "warn: #${ISSUE_N} filed but not moved to '${TARGET_COLUMN}' on '${PROJECT_TITLE}' (${OWNER}) — manual move required" >&2
  echo "$ISSUE_N"
  exit 71
fi
