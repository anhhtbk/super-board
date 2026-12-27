#!/usr/bin/env bash
# Only the Claude workflow drains a board that several machines share. The other
# backends hold no lock, so each says no before its first forge call or worker.
set -euo pipefail
KIT=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail() { echo "FAIL: $1" >&2; cat "$T/err" >&2 2>/dev/null || true; exit 1; }

mkdir -p "$T/bin" "$T/home" "$T/repo/.claude/super-board/configs"
# A PATH where every tool that could reach a forge or start a worker leaves a trace.
for tool in gh glab codex claude; do printf '#!/bin/sh\necho "%s $*" >> "%s/called"\nexit 1\n' "$tool" "$T" > "$T/bin/$tool"; chmod +x "$T/bin/$tool"; done
git -C "$T/repo" init -q
C="$T/repo/.claude/super-board/configs/shared.json"
printf '%s' '{"forge":"gitlab","gitlab":{"url":"https://gitlab.example","project":"g/p"},"distributed":{"enabled":true,"protocol":1},"worker_backend":"claude-p","usage_fallback":"codex","base_branch":"staging","max_workers":1,"verify_commands":["true"]}' > "$C"
jq '.distributed.enabled = false' "$C" > "$T/repo/.claude/super-board/configs/alone.json"
CARD='{"number":1,"title":"t","status":"Ready","lane":"build"}'

run() { (cd "$T/repo" && env -i PATH="$T/bin:$PATH" HOME="$T/home" "$@") > "$T/out" 2> "$T/err"; }
refused() {
  local rc=0; run "$@" || rc=$?
  [ "$rc" = 78 ] || fail "'$*' should exit 78, got $rc"
  [ ! -s "$T/out" ] || fail "'$*' should print nothing on stdout"
  grep -q 'distributed' "$T/err" && grep -q '/super-board run' "$T/err" || fail "'$*' should say why, and what to run"
  [ ! -e "$T/called" ] || fail "'$*' called $(cat "$T/called")"
  [ -z "$(find "$T/repo/.claude/super-board" -type f ! -path '*/configs/*')" ] || fail "'$*' left something behind"
}
refused bash "$KIT/scripts/super-board-run.sh" shared
refused bash "$KIT/scripts/super-board-codex-wave.sh" --config "$C" --cards "[$CARD]" --codex
refused bash "$KIT/scripts/super-board-codex-lane.sh" --config "$C" --card "$CARD" --lane build
refused bash "$KIT/scripts/super-board-lane.sh" --backend codex --codex --config "$C" --card "$CARD" --lane build
for sign in CODEX_THREAD_ID=1 OPENCODE=1 SUPER_BOARD_HOST=codex SUPER_BOARD_HOST=opencode; do refused "$sign" bash "$KIT/scripts/super-board-host.sh" --config "$C"; done
run CLAUDECODE=1 bash "$KIT/scripts/super-board-host.sh" --config "$C" || fail 'the Claude host may drain a shared board'
[ "$(cat "$T/out")" = claude ] || fail 'the Claude host is still claude'

# Off is off: the host says what it said, and the other backends get past this check.
run CODEX_THREAD_ID=1 bash "$KIT/scripts/super-board-host.sh" --config "$T/repo/.claude/super-board/configs/alone.json" || fail 'codex on a board of one machine'
[ "$(cat "$T/out")" = codex ] || fail 'codex on a board of one machine is codex'
rc=0; run bash "$KIT/scripts/super-board-codex-lane.sh" --config "$T/repo/.claude/super-board/configs/alone.json" --card "$CARD" --lane build || rc=$?
[ "$rc" != 78 ] || fail 'a board of one machine still has the Codex lane'
echo 'PASS: only the workflow runs on a shared board'
