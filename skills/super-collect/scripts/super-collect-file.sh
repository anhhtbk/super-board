#!/usr/bin/env bash
# super-collect-file.sh — file one collected item onto the super-board project,
# into the holding column only. Dry-run unless --yes.
#
# This is a router, not a third filer. Bugs, features and recurring-problem fixes go
# through super-qa-file-bug.sh; refactors through super-review-file-refactor.sh.
# What it adds on top of them:
#   1. a repo-wide fingerprint dedupe (theirs only see their own source label),
#   2. holding-column resolution BEFORE dispatch — both filers fall back toward
#      Ready when the requested column is missing, and super-collect must never
#      put a card in Ready. No holding column → refuse (exit 65).
#   3. `--adopt N` for a user-filed issue that is not on the board yet: place the
#      existing issue instead of filing a copy of it.
#   4. one fingerprint shape per source, so the same problem keys the same way on
#      every run: sentry `err|sentry|<issue-id>`, posthog `posthog|<signal>|<key>`
#      (tracking gaps: `gap|<workflow>`),
#      github `github|<issue#>` (on a GitLab board: gitlab `gitlab|<issue#>`), prs `prs|<boundary>|<cause>`,
#      architecture `arch|<module>|<problem>`.
#
# Usage:
#   super-collect-file.sh --config <cfg.json> --type bug|feature|refactor|fix \
#     --source sentry|posthog|github|gitlab|prs|architecture|custom --title "<one line>" --body-file <md> \
#     --fingerprint "<stable key>" [--priority high|medium|low] [--area <a>] \
#     [--label <l>]... [--yes]          # e.g. --label needs-triage --label ux
#   super-collect-file.sh --config <cfg.json> --adopt <issue#> --type bug|feature|refactor [--yes]
#
# Stdout: dry-run → one `would-file|duplicate|recurrence|dropped|would-adopt` plan line;
#         --yes   → the issue number (new, existing on a dedupe hit, or adopted).
# `dropped` (GitLab): the last card for this problem was closed as "will not be done", so
# nothing is filed. Taking the label `dropped` off that issue allows it again.
# Exits:  0 ok · 64 bad args, or an issue that cannot be adopted · 65 no holding column · 66 unreadable/weak body
#         70 gh failure · 71 filed but not placed (number still on stdout)
#         79 repository paused (existing issue number still on stdout after discovery)
set -uo pipefail

ORIGINAL_ARGS=("$@")
CONFIG=""; TYPE=""; SOURCE=""; TITLE=""; BODY_FILE=""; FP=""
PRIORITY="medium"; AREA=""; ADOPT=""; YES=0; EXTRA_LABELS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --config)      CONFIG="$2"; shift 2 ;;
    --type)        TYPE="$2"; shift 2 ;;
    --source)      SOURCE="$2"; shift 2 ;;
    --title)       TITLE="$2"; shift 2 ;;
    --body-file)   BODY_FILE="$2"; shift 2 ;;
    --fingerprint) FP="$2"; shift 2 ;;
    --priority)    PRIORITY="$2"; shift 2 ;;
    --area)        AREA="$2"; shift 2 ;;
    --adopt)       ADOPT="$2"; shift 2 ;;
    --label)       EXTRA_LABELS+=("$2"); shift 2 ;;
    --yes)         YES=1; shift ;;
    *) echo "unknown arg: $1" >&2; exit 64 ;;
  esac
done

die() { echo "$1" >&2; exit "$2"; }

[ -n "$CONFIG" ] && [ -r "$CONFIG" ] || die "config not found: ${CONFIG:-<unset>}" 66
case "$TYPE" in bug|feature|refactor|fix) ;; *) die "--type must be bug|feature|refactor|fix (got: ${TYPE:-<unset>})" 64 ;; esac
case "$PRIORITY" in high|medium|low) ;; *) die "--priority must be high|medium|low (got: $PRIORITY)" 64 ;; esac
FORGE=$(jq -r '.forge // "github"' "$CONFIG")

if [ -z "$ADOPT" ]; then
  case "$SOURCE" in
    sentry) FP_PREFIX="err|sentry|" ;; posthog) FP_PREFIX="posthog|" ;;
    github|gitlab)
      [ "$SOURCE" = "$FORGE" ] || die "--source ${SOURCE}: this board is on ${FORGE}, so its issues are the source '${FORGE}'" 64
      FP_PREFIX="${SOURCE}|" ;;
    prs) FP_PREFIX="prs|" ;; architecture) FP_PREFIX="arch|" ;;
    custom) FP_PREFIX="custom|" ;;   # onboard's "➕ Add another source": custom|<name>|<key>
    *) die "--source must be sentry|posthog|github|gitlab|prs|architecture|custom (got: ${SOURCE:-<unset>})" 64 ;;
  esac
  [ -n "$TITLE" ] || die "--title is required" 64
  [ -n "$FP" ]    || die "--fingerprint is required (dedupe key)" 64
  case "$FP" in *[[:space:]]*) die "--fingerprint must be one token without whitespace" 64;; esac
  case "$FP" in *'"'*|*'\\'*) die "--fingerprint may not contain quotes or backslashes" 64 ;; esac
  case "$SOURCE|$FP" in "posthog|gap|"?*) FP_PREFIX="gap|" ;; esac
  case "$FP" in "$FP_PREFIX"?*) ;; *) die "--fingerprint for source ${SOURCE} must start with '${FP_PREFIX}' (got: $FP)" 64 ;; esac
  [ -n "$BODY_FILE" ] && [ -r "$BODY_FILE" ] || die "--body-file missing or unreadable: ${BODY_FILE:-<unset>}" 66
else
  case "$ADOPT" in *[!0-9]*|"") die "--adopt takes an issue number (got: $ADOPT)" 64 ;; esac
  [ "$TYPE" != "fix" ] || die "--adopt takes bug|feature|refactor" 64
fi

OWNER=$(jq -r '.project.owner // empty' "$CONFIG")
NUMBER=$(jq -r '.project.number // empty' "$CONFIG")
PTITLE=$(jq -r '.project.title // empty' "$CONFIG")
REMOTE=$(jq -r '.repo.remote // empty' "$CONFIG")
if [ "$FORGE" = gitlab ]; then REMOTE=""   # the config's gitlab block names the project
else [ -n "$OWNER" ] && [ -n "$NUMBER" ] || die "config lacks project.owner / project.number" 66; fi

BIN="${SUPER_BOARD_BIN:-}"
if [ -z "$BIN" ]; then
  # Installed: .claude/skills/super-collect/scripts → .claude/bin. Pack: skills/… → scripts/.
  ROOT3=$(cd "$(dirname "$0")/../../.." 2>/dev/null && pwd)
  for d in ".claude/bin" "$ROOT3/bin" "$ROOT3/scripts"; do
    [ -x "$d/super-qa-file-bug.sh" ] && { BIN="$d"; break; }
  done
fi
[ -n "$BIN" ] || die "cannot find super-qa-file-bug.sh — set SUPER_BOARD_BIN or run install.sh" 70

# Router-owned duplicate/adopt writes share the same halt as the child filers.
# One checkout for all of them: the config's, when it names one.
REPO_PATH=$(jq -r '.repo.path // empty' "$CONFIG")
case "$REPO_PATH" in /*) [ ! -d "$REPO_PATH" ] || export SB_REPO_PATH="${SB_REPO_PATH:-$REPO_PATH}" ;; esac
forge() { python3 "$BIN/super-board-forge.py" "$@" --config "$CONFIG"; }
forge run check || exit $?
LIVE=(); [ -n "$REMOTE" ] || [ "$FORGE" = gitlab ] || LIVE=(--live)
REPO_NAME=$(forge repo get ${LIVE[@]+"${LIVE[@]}"} --fields nameWithOwner | jq -r .nameWithOwner) || exit $?
case "$REPO_NAME" in */*) ;; *) die "cannot resolve owner/name for collector" 70;; esac
REPO_FLAG=(); [ -z "$REMOTE" ] || REPO_FLAG=(--repo "$REPO_NAME")
BOARD_NAME="project ${OWNER}/${NUMBER}"; STATE_REPO="$REPO_NAME"
if [ "$FORGE" = gitlab ]; then
  # The project is the board. Receipts hold issue numbers, so a GitHub repo of the same name keeps its own.
  OWNER="${REPO_NAME%/*}"; PTITLE="$REPO_NAME"; BOARD_NAME="$REPO_NAME"
  STATE_REPO="$(jq -r '.gitlab.url | rtrimstr("/")' "$CONFIG")/$REPO_NAME"
  export SUPER_QA_CONFIG="$CONFIG"
fi
STATE="$BIN/super-board-collect-state.py"
LOCK_KEY=$(printf '%s' "$STATE_REPO" | python3 -c 'import hashlib,sys; print(hashlib.sha256(sys.stdin.read().lower().encode()).hexdigest())')
if [ "${SB_COLLECT_LOCK_HELD:-}" != "$LOCK_KEY" ]; then
  exec python3 "$STATE" --config "$CONFIG" --repo "$STATE_REPO" --lock -- "$0" "${ORIGINAL_ARGS[@]}"
fi
state() { python3 "$STATE" --config "$CONFIG" --repo "$STATE_REPO" --action "$1" --fingerprint "${FP:-adopt|$ADOPT}" --digest "${DIGEST:-}" --issue "${2:-}"; }
SHARED=$(jq -r '.distributed.enabled // false' "$CONFIG")
# With several machines on the board, a lock can refuse a write. Nothing was sent then, so nothing
# is unclear: this one is left for the next time, and the run goes on.
refused() { [ "$SHARED" = true ] && forge run check >/dev/null 2>&1; }
DIGEST=""
if [ -n "$BODY_FILE" ]; then
  DIGEST=$(python3 -c 'import hashlib,sys; print(hashlib.sha256((sys.argv[1]+"\0").encode()+open(sys.argv[2],"rb").read()).hexdigest())' "$SOURCE" "$BODY_FILE") || exit 70
fi

# --- body sections ----------------------------------------------------------
# The ticket format is writing-standard.md § 3. super-qa-file-bug.sh enforces the
# full bug shape (lettered steps, the 12-row Evidence table). Features and
# recurring-problem fixes are not repro-shaped, so they get their own minimum here
# and the QA filer's repro check is bypassed for them. Refactors: the review filer.
need_sections() {
  local missing="" s
  for s in "$@"; do
    grep -qiE "^#{1,3}[[:space:]]+${s}[[:space:]]*$" "$BODY_FILE" || missing="${missing}${missing:+, }${s}"
  done
  [ -z "$missing" ] || die "body is missing required section(s): ${missing} (writing-standard.md § 3)" 66
}
need_checklist() {
  awk '/^#+[[:space:]]+/ { h = tolower($0); on = (h ~ /^#+[[:space:]]+acceptance criteria[[:space:]]*$/); next }
       on && /^[[:space:]]*- \[[ xX]\] / { found = 1 } END { exit !found }' "$BODY_FILE" \
    || die "Acceptance Criteria needs a checklist: one '- [ ] <checkable outcome>' per line" 66
}
if [ -z "$ADOPT" ]; then
  case "$TYPE" in
    bug) "$BIN/super-qa-file-bug.sh" --title "$TITLE" --body-file "$BODY_FILE" --check-body || exit $? ;;
    feature)  need_sections "Problem" "Context" "Fix" "Acceptance Criteria" "Risk"; need_checklist ;;
    fix)      need_sections "Problem" "Context" "Evidence" "Fix" "Acceptance Criteria" "Risk"; need_checklist ;;
    refactor) need_sections "Problem" "Context" "Fix" ;;
  esac
fi

# --- holding column ---------------------------------------------------------
COLUMNS_JSON=$(forge board inspect --columns) || exit $?
HOLD=""
for c in Backlog Todo "To do" Triage Inbox; do
  hit=$(echo "$COLUMNS_JSON" | jq -r --arg c "$c" 'first(.columns[] | select(. == $c)) // empty')
  if [ -n "$hit" ]; then HOLD="$hit"; break; fi
done
[ -n "$HOLD" ] || die "${BOARD_NAME} has no holding column (Backlog, Todo, To do, Triage, Inbox) — refusing: the filers would fall back to Ready" 65

place() { # $1 = issue number, $2 = its url. A failure is exit 71 for this card, not a halt.
  local added item_id from project
  forge run check || return $?
  added=$(forge card add "$1" --url "$2" --best-effort) || return 1
  item_id=$(echo "$added" | jq -r .id) || return 1
  from=$(echo "$added" | jq -r '.status // empty')  # a shared board only: its move has to say where the card was
  forge run check || return $?
  project=$(forge board inspect --id --best-effort | jq -r .id) || return 1
  forge run check || return $?
  forge card move "$1" "$HOLD" --id "$item_id" ${from:+--from "$from"} --ids "$(echo "$COLUMNS_JSON" | jq -c --arg p "$project" '.ids + {project: $p}')" --best-effort >/dev/null
}

tag() { # $1 = issue number, rest = labels; best-effort
  local n="$1"; shift
  for l in "$@"; do
    forge run check || return $?
    forge label ensure "$l" ${REPO_FLAG[@]+"${REPO_FLAG[@]}"} --color 5319E7 --best-effort >/dev/null 2>&1 || true
  done
  for l in "$@"; do
    forge run check || return $?
    forge issue label "$n" ${REPO_FLAG[@]+"${REPO_FLAG[@]}"} --add "$l" --best-effort >/dev/null 2>&1 || echo "warn: could not label #${n} ${l}" >&2
  done
  return 0
}

# --- adopt ------------------------------------------------------------------
if [ -n "$ADOPT" ]; then
  if [ "$FORGE" = gitlab ]; then
    # A closed issue is Done on a GitLab board, whatever column it is given.
    ISSUE=$(forge issue get "$ADOPT" --fields url,state) || exit $?
    [ "$(printf '%s' "$ISSUE" | jq -r .state)" = OPEN ] || die "#${ADOPT} is closed; reopen it before adopting it" 64
    URL=$(printf '%s' "$ISSUE" | jq -r .url)
  fi
  if [ "$YES" -ne 1 ]; then echo "would-adopt|#${ADOPT}|${TYPE}|${HOLD}"; exit 0; fi
  if [ "$FORGE" != gitlab ]; then
    URL=$(forge issue get "$ADOPT" ${REPO_FLAG[@]+"${REPO_FLAG[@]}"} --fields url | jq -r .url) || exit $?
  fi
  BOARD=$(forge card list --item-list) || exit $?
  # A matching issue number without its repository URL cannot prove whether
  # this is already our card. Preserve potentially live work until reconciled.
  AMBIGUOUS=$(printf '%s' "$BOARD" | jq -r --argjson n "$ADOPT" '[.[] | select(.type == "Issue" and .number == $n and ((.url // "") == ""))] | length') || exit 70
  if [ "$AMBIGUOUS" != 0 ]; then
    forge run halt "Board identity is incomplete for issue #${ADOPT}; reconcile before adoption"
    exit 79
  fi
  # Never reset a card already on the board to Backlog, especially live work.
  ON_BOARD=$(printf '%s' "$BOARD" | jq -r --arg u "$URL" '[.[] | select(.url == $u)] | length') || exit 70
  if [ "$ON_BOARD" != 0 ]; then echo "$ADOPT"; exit 0; fi
  state begin "$ADOPT" || exit $?
  tag "$ADOPT" "$TYPE" "source:collect" ${EXTRA_LABELS[@]+"${EXTRA_LABELS[@]}"} || { RC=$?; echo "$ADOPT"; exit "$RC"; }
  place "$ADOPT" "$URL" || { RC=$?; echo "$ADOPT"; if refused; then state known-failure || exit $?; RC=71; fi; [ "$RC" -eq 79 ] && exit 79; echo "warn: #${ADOPT} not placed in '${HOLD}'" >&2; exit 71; }
  state success "$ADOPT" || exit $?
  echo "$ADOPT"; exit 0
fi

# --- dedupe -----------------------------------------------------------------
# Repo-wide, any label, any state. An open hit is a duplicate; a closed-only hit
# is a recurrence — file again, but name the issue that claimed the fix — unless the
# last one was dropped: somebody decided against it, so it is not filed again.
# Exact match on a whitespace-delimited token: `err|sentry|441` must not hit `err|sentry|4411`.
ISSUES_JSON=$(forge issue history --repo "$REPO_NAME" --fields number,state,stateReason,body) || exit $?
MATCHES=$(printf '%s' "$ISSUES_JSON" | jq -c --arg fp "$FP" '[.[] | select(any(.body | splits("\\s+"); . == $fp))]') || exit 70
HITS=$(printf '%s' "$MATCHES" | jq -r 'sort_by(.state != "OPEN") | map("\(.number) \(.state)") | .[]') || exit 70
DROPPED_HIT=$(printf '%s' "$MATCHES" | jq -r 'max_by(.number) | select(.stateReason == "NOT_PLANNED") | .number') || exit 70

OPEN_HIT=$(echo "$HITS" | awk '$2=="OPEN"{print $1; exit}')
CLOSED_HIT=$(echo "$HITS" | awk '$2!="OPEN" && $1!=""{print $1; exit}')

if [ -n "$OPEN_HIT" ]; then
  if [ "$YES" -ne 1 ]; then echo "duplicate|#${OPEN_HIT}|${TYPE}|${TITLE}"; exit 0; fi
  forge run check || { RC=$?; echo "$OPEN_HIT"; exit "$RC"; }
  SEEN=$(state seen "$OPEN_HIT") || exit $?
  if [ "$SEEN" = unchanged ]; then echo "$OPEN_HIT"; exit 0; fi
  state begin "$OPEN_HIT" || exit $?
  forge issue comment "$OPEN_HIT" ${REPO_FLAG[@]+"${REPO_FLAG[@]}"} --body "Seen again by super-collect (${SOURCE}).

$(cat "$BODY_FILE")" >/dev/null 2>&1 || {
    RC=$?
    if refused; then
      state known-failure || exit $?
      echo "$OPEN_HIT"
      if [ "$RC" -eq 11 ]; then echo "warn: #${OPEN_HIT} is worked on by someone else, so it got no comment" >&2; exit 0; fi
      echo "warn: the comment on #${OPEN_HIT} was refused" >&2; exit "$RC"
    fi
    forge run halt "Collector comment outcome unknown for #${OPEN_HIT}; reconcile before retrying"; echo "$OPEN_HIT"; exit 79
  }
  state success "$OPEN_HIT" || exit $?
  echo "$OPEN_HIT"; exit 0
fi

if [ -n "$DROPPED_HIT" ]; then
  if [ "$YES" -ne 1 ]; then echo "dropped|#${DROPPED_HIT}|${TYPE}|${TITLE}"; exit 0; fi
  echo "note: #${DROPPED_HIT} was dropped, so nothing is filed; take its label 'dropped' off to allow it again" >&2
  echo "$DROPPED_HIT"; exit 0
fi

if [ "$YES" -ne 1 ]; then
  # A bug's full shape is the QA filer's check; run it now so the plan never says
  # would-file for a body --yes would refuse with 66.
  if [ "$TYPE" = bug ]; then "$BIN/super-qa-file-bug.sh" --title "$TITLE" --body-file "$BODY_FILE" --check-body || exit $?; fi
  if [ -n "$CLOSED_HIT" ]; then echo "recurrence|#${CLOSED_HIT}|${TYPE}|${TITLE}|${HOLD}"
  else echo "would-file|${TYPE}|${TITLE}|${HOLD}"; fi
  exit 0
fi

state begin || exit $?

# --- compose + dispatch -----------------------------------------------------
BODY_TMP=$(mktemp)
trap 'rm -f "$BODY_TMP"' EXIT
{
  cat "$BODY_FILE"
  if [ -n "$CLOSED_HIT" ]; then
    echo; echo "> Recurrence: this fingerprint was last filed as #${CLOSED_HIT}, which is closed."
  fi
  echo; echo "<!-- super-collect-fingerprint: ${FP} -->"
  echo "<!-- super-collect-source: ${SOURCE} -->"
} > "$BODY_TMP"

ERR=$(mktemp)
case "$TYPE" in
  refactor)
    OUT=$("$BIN/super-review-file-refactor.sh" --config "$CONFIG" --title "$TITLE" \
      --body-file "$BODY_TMP" --fingerprint "$FP" --column "$HOLD" ${AREA:+--area "$AREA"} 2>"$ERR"); RC=$? ;;
  *)
    case "$TYPE" in bug) KIND=bug; WEAK=0 ;; feature) KIND=feature; WEAK=1 ;; fix) KIND=tech-debt; WEAK=1 ;; esac
    OUT=$(SUPER_QA_PROJECT_OWNER="$OWNER" SUPER_QA_PROJECT_TITLE="$PTITLE" \
      SUPER_QA_TARGET_OPTION_NAME="$HOLD" SUPER_QA_ALLOW_WEAK_BODY="$WEAK" SUPER_QA_REPO="$REPO_NAME" \
      "$BIN/super-qa-file-bug.sh" --title "$TITLE" --body-file "$BODY_TMP" --kind "$KIND" \
      --priority "$PRIORITY" --fingerprint "$FP" ${AREA:+--area "$AREA"} 2>"$ERR"); RC=$? ;;
esac
cat "$ERR" >&2; rm -f "$ERR"
N=$(echo "$OUT" | tail -1)
# A child may have created the issue before a required placement read failed.
# Preserve its identity without tagging or making further writes after the halt.
if [ "$RC" -ne 0 ] && [ -z "$N" ] && refused; then state known-failure || true; exit "$RC"; fi
if [ "$RC" -eq 79 ]; then [ -z "$N" ] || echo "$N"; exit 79; fi
if [ "$RC" -eq 64 ] || [ "$RC" -eq 66 ]; then state known-failure || true; fi
case "$N" in ''|*[!0-9]*) die "filer failed (exit ${RC})" "$([ "$RC" -ne 0 ] && echo "$RC" || echo 70)" ;; esac
if [ "$RC" -ne 0 ] && ! refused; then
  forge run halt "Collector filing/placement incomplete for #${N}; reconcile before retrying"
  echo "$N"; exit 79
fi
tag "$N" "source:collect" "collect:${SOURCE}" ${EXTRA_LABELS[@]+"${EXTRA_LABELS[@]}"} || { RC=$?; echo "$N"; exit "$RC"; }
state success "$N" || exit $?
echo "$N"
exit "$RC"
