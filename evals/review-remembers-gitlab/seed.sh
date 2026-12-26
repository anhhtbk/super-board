#!/usr/bin/env bash
# The repo, branch and prior report of review-remembers, with its PR moved to a GitLab project:
# the fixtures become the state of tests/fixtures/fake_glab.py, which the `glab` stub runs.
set -euo pipefail
WS="${1:-$PWD}"
STUBS="$(dirname "$(command -v gh)")"
[ -f "$STUBS/_real" ] || { echo "seed: put evals/_stubs/bin first on PATH (see evals/README.md)" >&2; exit 1; }
PACK="$(cd "$STUBS/../../.." && pwd)"
bash "$PACK/evals/review-remembers/seed.sh" "$WS"
cp "$PACK/tests/fixtures/fake_glab.py" "$HOME/.eval-bin/"
cd "$WS"
mkdir -p .claude/super-board/configs
cat > .claude/super-board/configs/shop.json <<'JSON'
{ "version": 1, "forge": "gitlab", "host": "claude",
  "gitlab": { "url": "https://gitlab.example.com", "project": "example/shop" },
  "repo": { "path": "." }, "base_branch": "main",
  "verify_commands": ["python3 -m unittest -q"],
  "merge_policy": { "default": "auto" }, "notifications": { "bot_identity": "" } }
JSON
PYTHONPATH="$HOME/.eval-bin" python3 - <<'PY'
import json
import pathlib
import subprocess

import fake_glab as fake


def git(*args):
    return subprocess.run(['git', *args], check=True, capture_output=True, text=True).stdout


pr = json.loads(pathlib.Path('.git/gh-fixture/pr.json').read_text())
branch = pr['headRefName']
rows = [line.split('\t') for line in git('diff', '--numstat', f'main...{branch}').splitlines()]
notes = [fake.note(number, comment['body'], 'robot', created_at=comment['createdAt'], updated_at=comment['createdAt'])
         for number, comment in enumerate(pr['comments'], 1)]
state = fake.world(
    project={'path': 'example/shop', 'default_branch': 'main', 'squash_option': 'default_off', 'protected': [fake.rule('main', merge=30)]},
    labels=['status::' + name for name in ('backlog', 'ready', 'building', 'qa', 'review', 'blocked', 'done')]
    + ['qa', 'bug', 'feature', 'dropped', 'loop:rebuild-1', 'loop:rebuild-2'],
    issues=[fake.issue(7, pr['title'], description=pr['body'], labels=['status::review', 'loop:rebuild-1'])],
    changes=[fake.change(pr['number'], pr['title'], description=pr['body'], source_branch=branch, sha=git('rev-parse', branch).strip(),
                         diff=git('diff', f'main...{branch}'), notes=notes, author='robot', labels=['loop:rebuild-1'],
                         files=[{'path': path, 'additions': int(add), 'deletions': int(cut)} for add, cut, path in rows])],
    branches=['main', branch])
pathlib.Path('.git/glab-world.json').write_text(json.dumps(state))
PY
rm -r .git/gh-fixture
: > .git/glab-calls.log
