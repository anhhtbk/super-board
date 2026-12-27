#!/usr/bin/env python3
"""Who may write to GitLab when several machines share a board: the claim verbs, and the check in
front of every write. A real remote, real git over HTTP, the fake GitLab, two bots with a token each.
The lock itself is tested in test_lock_core.py, its supervisor in test_lock_supervisor.py."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from owner_case import FREE, PREFIX, OwnerCase, change, forge, issue, new_id  # noqa: E402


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
    def take(self, *more, machine=None, number=101, column='Ready', stage='build'):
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

    def test_a_card_that_is_not_as_the_plan_saw_it_is_given_back(self):
        """The plan is minutes old when a claim is made: every fact is looked up again under the lock."""
        for name, now in {'a person has it': {'assignees': ['ann']}, 'the other machine has it': {'assignees': ['robot2']}, 'a person has it too': {'assignees': ['ann', 'robot']},
                          'it was moved': {'labels': ['status::qa']}, 'it is closed': {'state': 'closed'},
                          'it waits for another one': {'description': '## Blocked by\n- #102\n'}, 'nobody can tell': {'description': 'x'}}.items():
            with self.subTest(name):
                self.has(issue(101, 'Export', **{'labels': ['status::ready'], 'description': FREE, **now}), issue(102, 'Other', labels=['status::qa'], description=FREE))
                before = self.issue()
                result = self.take()
                self.assertExit(11, result)
                self.assertEqual(json.loads(result.stdout)['state'], 'CHANGED')
                self.assertEqual((self.written(), self.issue(), self.refs()), ([], before, {}))
                self.assertEqual(list((self.root / '.git/super-board/claims').glob('*')), [])

    def ready(self, *changes):
        self.has(issue(101, 'Export', labels=['status::ready'], description=FREE), changes=changes)

    def test_the_change_of_the_issue_comes_with_the_claim(self):
        ours = {'source_branch': 'issue-101-export', 'sha': 'a' * 40}
        theirs = [change(7, source_branch='issue-1010-x', description='Closes #101'), change(8, **{**ours, 'source': 99}, description='Closes #101'), change(9, **ours, state='closed')]
        for name, more in {'closing it': {'description': 'Closes #101'}, 'a part of it': {'description': 'Refs #101'}, 'linked on GitLab only': {'closes': [101]},
                           'of an older run': {'description': 'Closes #101', 'source_branch': 'loop/issue-101'}}.items():
            with self.subTest(name):
                self.ready(change(5, **{**ours, **more}), *theirs)
                found = self.take('--head', 'a' * 40)
                self.assertExit(0, found)
                self.assertEqual(json.loads(found.stdout)['change'], {'number': 5, 'branch': more.get('source_branch', 'issue-101-export'), 'sha': 'a' * 40})
                self.lose()

    def test_a_change_that_is_in_doubt_ends_the_claim(self):
        ours = {'source_branch': 'issue-101-export', 'sha': 'a' * 40, 'description': 'Closes #101'}
        for name, code, changes in (('two of them', 66, [change(5, **ours), change(6, **{**ours, 'source_branch': 'issue-101-again'})]),
                                    ('it names another issue', 66, [change(5, **{**ours, 'description': 'Closes #102'})]),
                                    ('it has another head', 11, [change(5, **{**ours, 'sha': 'b' * 40})]), ('it is gone', 11, [])):
            with self.subTest(name):
                self.ready(*changes)
                self.assertExit(code, self.take('--head', 'a' * 40))
                self.assertEqual((self.written(), self.refs()), ([], {}))

    def test_an_assign_that_did_not_work_out_is_no_claim(self):
        """Between the look and the assign there is time for a person, who always wins."""
        assign = {'match': 'issueSetAssignees', 'times': 1}
        for name, code, fault, left in (
                ('a person was faster', 11, {'set': {'issue': 101, 'assignees': ['ann']}}, ['ann']),
                ('a person came as well', 11, {'after': True, 'set': {'issue': 101, 'assignees': ['ann', 'robot']}}, ['ann']),
                ('it was moved', 11, {'after': True, 'set': {'issue': 101, 'labels': ['status::blocked']}}, []),
                ('it was not taken up', 11, {'after': True, 'set': {'issue': 101, 'assignees': []}}, []),
                ('GitLab says no', 69, {'status': 403}, [])):
            with self.subTest(name):
                self.ready()
                self.fault({**assign, **fault})
                self.assertExit(code, self.take())
                self.assertEqual((self.issue()['assignees'], self.refs()), (left, {}))
                self.assertEqual(list((self.root / '.git/super-board/claims').glob('*')), [])
        self.assertFalse(self.a.halt.exists())

    def test_a_lost_answer_to_the_assign_is_settled_by_the_card(self):
        self.fault({'match': 'issueSetAssignees', 'times': 1, 'after': True, 'down': True})
        self.assertExit(0, self.take())
        self.assertEqual((self.issue()['assignees'], list(self.refs())), (['robot'], [PREFIX + 'issue-101']))


if __name__ == '__main__':
    unittest.main()
