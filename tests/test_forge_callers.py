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
    'scripts/super-board-forge-gitlab.py': 'the GitLab adapter',
    'scripts/super-board-forge-git.py': 'pushes and deletes branches for every adapter',
    'scripts/super-board-forge-lock.py': 'moves the lock refs, and no other, by compare-and-swap',
    'scripts/super-board-github-read.py': 'inside the GitHub adapter: tries and halt file',
    'scripts/super-board-card.sh': 'inside the GitHub adapter: project board calls',
}
ALLOWED = {
    'scripts/super-board-gh-guard.sh': 'inside the GitHub path',
    'scripts/super-board-throttle.sh': 'inside the GitHub path',
    'scripts/super-board-setup.py': 'installs and checks the CLIs; the old-board migration is GitHub only',
    'scripts/super-board-wave-claim.py': 'pushes with change push, and names git and glab to wait for them',
    'install.sh': 'names the files it copies',
    'get.sh': 'says which CLIs are there',
    'skills/super-board/references/onboard.md': 'describes signing in to one forge',
    'skills/super-board/references/onboard-gitlab.md': 'signing in to GitLab and making the project',
    'skills/super-board/references/second-account.md': "adding the robot's own GitHub account",
    'skills/super-board/references/forge/github.md': 'what differs on GitHub',
    'skills/super-board/references/forge/gitlab.md': 'signing in to GitLab, and why a lane does not push by itself',
    'skills/git-sync/SKILL.md': 'pushes as the user',
    'hooks/guard-protected-push.py': 'the hook that reads git push commands',
    'hooks/guard-shared-board.py': 'the hook that blocks raw git push and glab writes on a shared board',
    'hooks/guard-secrets.py': 'the hook that blocks glab commands printing a token',
    'hooks/README.md': 'describes those hooks',
}
# (file, text in the line): a sentence that forbids a command must name it.
NAMED = [
    ('skills/super-board/references/agents-md-block.md', 'NEVER merge directly (`gh pr merge`, `glab mr merge`'),
    ('scripts/super-board-lane.sh', 'Never run bare gh pr merge or glab mr merge'),
    ('hooks/cleanup-wt.py', 'git push origin <sha>:refs/heads/<name>'),
]
NOT_MOVED = {}  # {path: "the PR that moves it"}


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

    def test_every_dispatcher_tells_its_worker_the_card_is_claimed(self):
        # On GitLab a second claim by the same bot is lost: a worker that claims again never starts.
        for name in ('workflows/super-board-wave.js', 'scripts/super-board-lane.sh', 'scripts/super-board-run.sh'):
            self.assertIn('call neither issue claim nor issue release', (ROOT / name).read_text(encoding='utf-8'), name)

    def test_the_pattern_sees_each_way_to_call(self):
        for line in ('gh issue view 1', 'x=$(gh "$@")', '["gh", *args]', "run(['gh', 'pr'])", 'glab api x', 'git push -u origin HEAD',
                     'git(cwd, "push", "origin")', 'python3 "$HERE/super-board-github-read.py" --check'):
            self.assertRegex(line, CALL)
        for line in ('gh_issue: 4', 'gh-quota-on-exit: x', 'source super-board-gh-guard.sh', 'the graph pushes'):
            self.assertNotRegex(line, CALL)


if __name__ == '__main__':
    unittest.main()
