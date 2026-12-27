"""Shared setup for the wave tests: two machines, one plan, and the wave-claim command run from each session."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lock_case import Barrier  # noqa: E402,F401
from owner_case import FORGE, FREE, PREFIX, ROOT, Machine, OwnerCase, Session, change, forge, issue, new_id, note  # noqa: E402,F401

WAVE = ROOT / 'scripts/super-board-wave-claim.py'
LANES = {'Ready': 'build', 'QA': 'qa', 'Review': 'review'}


class WaveCase(OwnerCase):
    def listed(self, machine, *cards):
        """The planner's answer: (number, column) pairs, in its order."""
        path = machine.root / 'plan.json'
        path.write_text(json.dumps({'cards': [{'number': number, 'title': f'Card {number}', 'status': column, 'lane': LANES[column], 'labels': []} for number, column in cards]}))
        return path

    def wave(self, machine, verb, *args, config=None):
        return machine.session.run(sys.executable, WAVE, verb, *args, '--config', config or machine.board)

    def said(self, code, result):
        self.assertExit(code, result)
        return json.loads(result.stdout)

    def claimed(self, machine, *cards, code=0, more=()):
        return self.said(code, self.wave(machine, 'take', '--cards', self.listed(machine, *cards), *more))

    def branch(self, machine, name, words, where=None):
        """A commit on a work branch, pushed past every check, as somebody outside the board would."""
        where = where or machine.root
        if self.git('branch', '--show-current', cwd=where) != name:
            self.git('checkout', '-q', '-b', name, cwd=where)
        self.git('commit', '-q', '--allow-empty', '-m', words, cwd=where)
        self.git('push', '-q', self.bare, f'HEAD:refs/heads/{name}', cwd=where)

    def head(self, where=None):
        return self.git('rev-parse', 'HEAD', cwd=where or self.root)

    def locked(self):
        """{issue: claim_id} of the locks on the remote."""
        found = {}
        for ref in self.refs():
            if ref.startswith(PREFIX):
                body = self.git('--git-dir', self.bare, 'log', '-1', '--format=%B', ref)
                found[int(ref.removeprefix(PREFIX + 'issue-'))] = json.loads(body[body.index('{'):body.rindex('}') + 1])['claim_id']
        return found
