#!/usr/bin/env python3
"""Who may write to GitLab when several machines share a board: the claim verbs, and the check in
front of every write. A real remote, real git over HTTP, the fake GitLab, two bots with a token each.
The lock itself is tested in test_lock_core.py, its supervisor in test_lock_supervisor.py."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from owner_case import PREFIX, OwnerCase, forge, new_id  # noqa: E402


class VerbTable(unittest.TestCase):
    def test_every_verb_says_what_it_writes(self):
        self.assertEqual(set(forge.VERBS) - set(forge.WRITES), set(), 'add the new verb to WRITES')
        self.assertEqual(set(forge.WRITES) - set(forge.VERBS), set())
        self.assertLessEqual(set(forge.WRITES.values()), {None, 'operator', 'issue', 'change', 'branch', 'new', 'claim'})


# One call of every verb that writes to an issue, a change or a branch, or makes something new.
WRITES = {
    'card add': ('101',), 'card move': ('101', 'QA'), 'issue edit': ('101', '--title', 'X'), 'issue comment': ('101', '--body', 'x'), 'issue label': ('101', '--add', 'bug'),
    'issue claim': ('101',), 'issue release': ('101',), 'issue close': ('101',), 'issue create': ('--title', 'X', '--body-file', 'b.md'),
    'label ensure': ('new', '--color', 'D93F0B'), 'change create': ('--title', 'X', '--body-file', 'b.md', '--head', 'issue-101-x'), 'change ready': ('5',),
    'change body': ('5', '--body-file', 'b.md'), 'change comment': ('5', '--body', 'x'), 'change note': ('5', '--path', 'a', '--sha', 'a' * 40, '--body-file', 'b.md'),
    'change resolve': ('5', 't1'), 'change merge': ('5', '--sha', 'a' * 40), 'change push': (), 'change prune': ('issue-101-x',),
}


class Refused(OwnerCase):
    def test_a_script_without_a_claim_config_writes_nothing(self):
        self.assertEqual(set(WRITES), {verb for verb, what in forge.WRITES.items() if what not in (None, 'operator', 'claim')})
        (self.root / 'b.md').write_text('Closes #101\n')
        self.calls()
        for verb, args in WRITES.items():
            with self.subTest(verb):
                result = self.a.forge(*verb.split(), *args, config=False)
                self.assertExit(66, result, '--config')
                self.assertIn('INVALID', result.stdout)
                self.assertEqual((self.written(), self.changed(), self.refs()), ([], [], {}))
        self.assertFalse(self.a.halt.exists())


class Taking(OwnerCase):
    def take(self, machine=None, number=101, *more, column='Ready', stage='build'):
        return (machine or self.a).forge('claim', 'take', number, '--run', new_id(), '--stage', stage, '--column', column, *more)

    def test_a_claim_is_a_lock_an_assignee_and_a_config(self):
        run = new_id()
        claim = self.a.data('claim', 'take', '101', '--run', run, '--stage', 'build', '--column', 'Ready')
        [ref] = self.refs()
        self.assertEqual(ref, PREFIX + 'issue-101')
        self.assertEqual(self.issue()['assignees'], ['robot'], 'the bot of this machine, not the one in the shared config')
        self.assertEqual((claim['iid'], claim['run_id'], claim['stage'], claim['column'], claim['change']), (101, run, 'build', 'Ready', None))
        self.assertEqual(Path(claim['config']).parent, self.root / '.git/super-board/claims')
        config = json.loads(Path(claim['config']).read_text())
        block = config.pop('claim')
        self.assertEqual(config, json.loads(self.a.board.read_text()))
        self.assertEqual((block['iid'], block['run_id'], block['claim_id'], block['board']), (101, run, claim['claim_id'], str(self.a.board)))
        self.assertEqual(self.a.data('lock', 'inspect', '--issue', '101')['handle'], block['handle'])
        # The session is the owner: the lock outlives the command that took it.
        self.assertEqual(json.loads(Path(block['handle']).read_text())['owner']['pid'], self.a.session.process.pid)


if __name__ == '__main__':
    unittest.main()
