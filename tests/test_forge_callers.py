#!/usr/bin/env python3
"""Only the forge adapters call gh, glab or git push (docs/gitlab-forge/contract.md §10).

Scans scripts, skills, workflows, hooks and the prompts inside them. Every hit must be
in ALLOWED (for good), in NAMED (a sentence that has to name the command) or in
NOT_MOVED (still to move, with the PR that does it). The lists must match what is
found exactly, so an entry that is no longer needed fails too. Comment lines in code
are skipped; everything an agent or a person may copy is not."""
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ('scripts', 'skills', 'workflows', 'hooks', 'install.sh', 'get.sh')
CALL = re.compile(r'''
    \bgh\ (?:api|auth|issue|label|pr|project|release|repo|run|search|secret|workflow)\b
  | \bgh\ ["$]                               # gh "$@"
  | (?<![\w-])["']gh["']                      # ["gh", ...]
  | \bglab\b
  | \bgit\ push\b
  | ["']push["'],                             # git("push", ...)
  | super-board-github-read\.py
  | super-board-card\.sh
''', re.VERBOSE)

ADAPTERS = {
    'scripts/super-board-forge.py': 'the module; it loads the adapters',
    'scripts/super-board-forge-github.py': 'the GitHub adapter',
    'scripts/super-board-github-read.py': 'inside the GitHub adapter: tries and halt file',
    'scripts/super-board-card.sh': 'inside the GitHub adapter: project board calls',
}
ALLOWED = {
    'scripts/super-board-gh-guard.sh': 'inside the GitHub path',
    'scripts/super-board-throttle.sh': 'inside the GitHub path',
    'scripts/super-board-setup.py': 'installs and checks the CLIs; the old-board migration is GitHub only',
    'install.sh': 'names the files it copies',
    'skills/super-board/references/onboard.md': 'describes signing in to one forge',
    'skills/git-sync/SKILL.md': 'pushes as the user',
    'hooks/guard-protected-push.py': 'the hook that reads git push commands',
    'hooks/guard-secrets.py': 'the hook that blocks glab commands printing a token',
    'hooks/README.md': 'describes those hooks',
}
# (file, text in the line): a sentence that forbids a command must name it.
NAMED = [
    ('skills/super-board/references/agents-md-block.md', 'NEVER `gh pr merge` direct'),
]
NOT_MOVED = {
    'scripts/super-board-collect-state.py': 'B2',
    'scripts/super-board-deps.sh': 'B2',
    'scripts/super-board-preflight.sh': 'B2',
    'scripts/super-board-skills-ready.py': 'B2',
    'scripts/super-board-status.py': 'B2',
    'scripts/super-board-wave-plan.sh': 'B2',
    'skills/super-build/scripts/super-build-dispatch.sh': 'B2',
    'scripts/super-board-run.sh': 'B2 reads, B3 writes',
    'skills/super-collect/scripts/super-collect-file.sh': 'B2 reads, B3 writes',
    'scripts/super-board-stop.sh': 'B3 issues, B4 changes',
    'scripts/super-qa-file-bug.sh': 'B3',
    'scripts/super-review-file-refactor.sh': 'B3',
    'hooks/cleanup-wt.py': 'B4',
    'scripts/super-board-approval.py': 'B4',
    'scripts/super-board-merge-gate.sh': 'B4',
    'scripts/super-board-merge-policy.py': 'B4',
    'scripts/super-board-pr-body.sh': 'B4',
    'skills/super-collect/scripts/collect_prs.py': 'B4',
    'scripts/super-board-codex-wave.sh': 'B5',
    'scripts/super-board-lane.sh': 'B5',
    'workflows/super-board-wave.js': 'B5',
    'skills/pr-security-review/SKILL.md': 'B5',
    'skills/super-board/references/block-template.md': 'B5',
    'skills/super-board/references/config-schema.json': 'B5',
    'skills/super-board/references/lint.md': 'B5',
    'skills/super-board/references/pr-author-notes.md': 'B5',
    'skills/super-board/references/rate-limit-etiquette.md': 'B5',
    'skills/super-board/references/run-workflow.md': 'B5',
    'skills/super-board/references/run.md': 'B5',
    'skills/super-board/references/second-account.md': 'B5',
    'skills/super-board/references/status.md': 'B5',
    'skills/super-board/references/stop.md': 'B5',
    'skills/super-build/SKILL.md': 'B5',
    'skills/super-build/references/worker-preamble.md': 'B5',
    'skills/super-collect/SKILL.md': 'B5',
    'skills/super-qa/SKILL.md': 'B5',
    'skills/super-qa/references/iteration-preamble.md': 'B5',
    'skills/super-review/SKILL.md': 'B5',
    'skills/ui-refine-loop/SKILL.md': 'B5',
}


def is_comment(path, line):
    marks = {'.sh': '#', '.py': '#', '.js': ('//', '*')}.get(Path(path).suffix)
    return bool(marks) and line.lstrip().startswith(marks)


def hits():
    names = subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard', *SCANNED], cwd=ROOT,
                           check=True, capture_output=True, text=True).stdout.split('\0')
    found = {}
    for name in filter(None, names):
        try:
            text = (ROOT / name).read_text(encoding='utf-8')
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if CALL.search(line) and not is_comment(name, line):
                found.setdefault(name, []).append((number, line.strip()))
    return found


class ForgeCallers(unittest.TestCase):
    maxDiff = None

    def test_every_caller_is_known(self):
        found = hits()
        for name, text in NAMED:
            lines = found.get(name, [])
            kept = [hit for hit in lines if text not in hit[1]]
            self.assertNotEqual(lines, kept, f'NAMED has a sentence that is gone: {name}: {text}')
            found[name] = kept
        found = {name: lines for name, lines in found.items() if lines and name not in ADAPTERS}
        unknown = [f'{name}:{number}: {line[:120]}' for name in sorted(set(found) - set(ALLOWED) - set(NOT_MOVED))
                   for number, line in found[name]]
        self.assertEqual(unknown, [], 'calls a forge outside the adapters: use a super-board-forge.py verb')
        stale = sorted((set(ALLOWED) | set(NOT_MOVED)) - set(found))
        self.assertEqual(stale, [], 'no longer calls a forge: take it off the list')

    def test_the_pattern_sees_each_way_to_call(self):
        for line in ('gh issue view 1', 'x=$(gh "$@")', '["gh", *args]', "run(['gh', 'pr'])", 'glab api x', 'git push -u origin HEAD',
                     'git(cwd, "push", "origin")', 'python3 "$HERE/super-board-github-read.py" --check'):
            self.assertRegex(line, CALL)
        for line in ('gh_issue: 4', 'gh-quota-on-exit: x', 'source super-board-gh-guard.sh', 'the graph pushes'):
            self.assertNotRegex(line, CALL)


if __name__ == '__main__':
    unittest.main()
