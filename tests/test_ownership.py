#!/usr/bin/env python3
"""Who may write to GitLab when several machines share a board: the claim verbs, and the check in
front of every write. A real remote, real git over HTTP, the fake GitLab, two bots with a token each.
The lock itself is tested in test_lock_core.py, its supervisor in test_lock_supervisor.py."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from owner_case import OwnerCase, forge  # noqa: E402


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


if __name__ == '__main__':
    unittest.main()
