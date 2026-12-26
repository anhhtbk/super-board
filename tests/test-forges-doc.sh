#!/usr/bin/env bash
# Tests docs/forges.md — every forge value the module accepts has a table row, and README's
# Install section links the page. Each forge also has its notes, which the page links.
set -euo pipefail
cd "$(dirname "$0")/.."
fail() { echo "FAIL: $1" >&2; exit 1; }
DOC=docs/forges.md
[ -f "$DOC" ] || fail "$DOC is missing"

# The accepted values: FORGES = ('github', 'gitlab').
values=$(sed -n "s/^FORGES = (\(.*\))$/\1/p" scripts/super-board-forge.py | tr -d "',")
[ -n "$values" ] || fail "no forge values found in super-board-forge.py"
n=0
for v in $values; do
  grep -q "^| \`$v\` |" "$DOC" || fail "forge \`$v\` has no row in $DOC"
  [ -f "skills/super-board/references/forge/$v.md" ] || fail "forge \`$v\` has no notes"
  grep -q "(../skills/super-board/references/forge/$v.md)" "$DOC" || fail "$DOC does not link the notes of \`$v\`"
  n=$((n + 1))
done
[ "$n" -ge 2 ] || fail "expected at least github and gitlab, got: $values"

# README links the page from the Install section (between ## Install and the next ## heading).
awk '/^## Install/{on=1; next} /^## /{on=0} on' README.md | grep -q '(docs/forges.md)' \
  || fail "README Install section must link docs/forges.md"
echo "PASS: test-forges-doc.sh ($n forges)"
