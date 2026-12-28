#!/usr/bin/env python3
"""Who may write to GitLab when several machines share a board: the claim verbs, and the check in
front of every write. A real remote, real git over HTTP, the fake GitLab, two bots with a token each.
The lock itself is tested in test_lock_core.py, its supervisor in test_lock_supervisor.py."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import sys
import time
import unittest
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from lock_case import Barrier  # noqa: E402
from owner_case import FORGE, FREE, PREFIX, PROJECT, ROOT, OwnerCase, change, forge, issue, new_id, note  # noqa: E402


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
        self.has(changes=[change(5, description='Text', sha='a' * 40)])
        self.assertIn('Text', self.a.forge('change', 'body', '5', config=False).stdout, 'this form of it reads')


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

    def test_an_assign_nobody_knows_the_end_of_keeps_the_lock(self):
        """The answer is lost and the card does not show the bot: it may still be on its way."""
        self.fault({'match': 'issueSetAssignees', 'times': 1, 'down': True})
        result = self.take()
        self.assertExit(79, result)
        self.assertEqual((json.loads(result.stdout)['state'], list(self.refs()), self.a.halt.exists()), ('UNKNOWN', [PREFIX + 'issue-101'], False))
        self.assertEqual([what for what, _ in self.written()], ['ASSIGN'], 'nothing is tried again, and nothing is taken back')
        # A person has looked, and gives it back with the config of the claim.
        [config] = (self.root / '.git/super-board/claims').glob('*')
        self.assertExit(0, self.a.forge('claim', 'release', config=config))
        self.assertEqual(self.refs(), {})

    def test_without_a_session_nothing_is_claimed(self):
        """A command nobody waits for has no Claude session above it, so nobody would renew for it."""
        log = self.temp / 'orphan.log'
        command = shlex.join(map(str, (sys.executable, FORGE, 'claim', 'take', '101', '--run', new_id(), '--stage', 'build', '--column', 'Ready', '--config', self.a.board)))
        self.run_cmd('/bin/sh', '-c', f'(sleep 0.3; {command} > {shlex.quote(str(log))} 2>&1; echo "exit $?" >> {shlex.quote(str(log))}) > /dev/null 2>&1 &', cwd=self.root, env=self.a.env)
        for _ in range(100):
            if log.exists() and 'exit' in log.read_text():
                break
            time.sleep(0.1)
        self.assertIn('exit 66', log.read_text())
        self.assertEqual((self.written(), self.changed()), ([], []))

    def test_of_two_machines_one_gets_the_card(self):
        """T03: both planned the same card and claim it at the same moment. Each clone has its own slug for the project."""
        b = self.second()
        self.assertEqual([machine.board.stem for machine in (self.a, b)], ['lab-a', 'lab-b'])
        for turn in range(5):
            with self.subTest(turn=turn):
                self.written()
                gate = Barrier(2)
                self.faults({'on': 'push', 'meet': gate.port, 'times': 2})
                with ThreadPoolExecutor(2) as pool:
                    both = [pool.submit(self.take, machine=machine) for machine in (self.a, b)]
                    gate.gather()  # both have looked and are about to push
                    self.assertEqual(self.refs(), {})
                    self.faults()
                    gate.open()
                    results = [one.result() for one in both]
                self.assertEqual(sorted(result.returncode for result in results), [0, 11], [result.stderr for result in results])
                winner, loser = (self.a, b) if results[0].returncode == 0 else (b, self.a)
                self.assertEqual(self.issue()['assignees'], [winner.bot])
                self.assertEqual([body['names'] for what, body in self.written() if what == 'ASSIGN'], [[winner.bot]], 'the loser wrote nothing')
                self.assertEqual(list(self.refs()), [PREFIX + 'issue-101'])
                # Later on it is the lock that keeps the card, whatever the assignee says.
                self.update(101, assignees=[])
                self.assertExit(11, self.take(machine=loser))
                config = json.loads(next(result for result in results if result.returncode == 0).stdout)['config']
                winner.data('claim', 'release', config=config)
                self.assertEqual(self.refs(), {})


class Claimed(OwnerCase):
    """Machine A has claimed #101, whose change is !5. Nobody has #102, whose change is !6."""

    def setUp(self):
        super().setUp()
        self.has(issue(101, 'Export', labels=['status::ready'], description=FREE), issue(102, 'Other', labels=['status::qa'], description=FREE),
                 changes=[change(5, 'Draft: Export', source_branch='issue-101-export', sha='a' * 40, description='Closes #101', draft=True),
                          change(6, 'Other', source_branch='issue-102-other', sha='b' * 40, description='Closes #102')])
        self.claimed = self.a.data('claim', 'take', '101', '--run', new_id(), '--stage', 'build', '--column', 'Ready')['config']
        self.git('checkout', '-q', '-b', 'issue-101-export', cwd=self.root)
        self.git('commit', '-q', '--allow-empty', '-m', 'one', cwd=self.root)
        (self.root / 'b.md').write_text('Closes #101\n')
        self.calls()


class Holding(Claimed):
    def test_the_holder_writes_to_its_issue_its_branch_and_its_change(self):
        for verb in ('card move 101 Building', 'issue comment 101 --body x', 'issue label 101 --add bug', 'change push', 'change body 5 --body-file b.md',
                     'change comment 5 --body x', 'change ready 5', 'issue create --title New --body-file b.md'):
            with self.subTest(verb):
                self.assertExit(0, self.a.forge(*verb.split(), config=self.claimed))
                self.assertTrue(self.written() or verb == 'change push', verb)
        self.assertEqual(self.refs()['refs/heads/issue-101-export'], self.git('rev-parse', 'HEAD', cwd=self.root))

    def test_a_claim_that_no_longer_holds_writes_nothing(self):
        """Every write of every verb, for each way in which a claim can be over or never was one."""
        config = json.loads(Path(self.claimed).read_text())
        def named(name, **claim):
            path = self.temp / f'{name}.json'
            path.write_text(json.dumps({**config, 'claim': {**config['claim'], **claim}}))
            return path
        theirs = self.second().data('claim', 'take', '102', '--run', new_id(), '--stage', 'qa', '--column', 'QA')['config']
        cases = {'of another issue': (named('issue', iid=102), 66), 'of another run': (named('run', run_id=new_id()), 66), 'of the other machine': (theirs, 66),
                 'without a lock': (named('none', handle=None), 66), 'with the lock lost': (self.claimed, 79)}
        for name, (path, code) in cases.items():
            if code == 79:
                self.lose()
            self.calls(), self.server_log.unlink()
            self.assertEqual(self.refused(path, code), [], name)
            self.server_log.touch()
        self.assertFalse(self.a.halt.exists(), 'one lost card does not stop the run')

    def refused(self, config, code):
        """The verbs that did something else than stop with this code before anything was sent."""
        wrong = []
        for verb, args in WRITES.items():
            result = self.a.forge(*verb.split(), *args, config=config)
            if (result.returncode, self.written(), self.changed()) != (code, [], []):
                wrong.append((verb, result.returncode, result.stderr[-200:]))
        return wrong

    def test_a_lock_lost_between_two_writes_stops_the_second(self):
        """Somebody else moved the card at the same moment, so a move needs a second write. The first one went through."""
        self.fault({'match': 'PUT', 'times': 1, 'after': True, 'set': {'issue': 101, 'labels': ['status::building', 'status::qa'], 'events': [
                       [1, 'add', 'status::building'], [2, 'add', 'status::qa']]},
                    'run': ['git', '--git-dir', str(self.bare), 'update-ref', '-d', PREFIX + 'issue-101']})
        self.assertExit(79, self.a.forge('card', 'move', '101', 'Building', config=self.claimed), 'LOST')
        self.assertEqual(len(self.written()), 1)
        self.assertFalse(self.a.halt.exists())

    def test_a_merge_the_lock_stopped_is_not_taken_for_an_answer_of_gitlab(self):
        self.update(5, 'changes', draft=False)
        self.a.data('claim', 'merge', '5', '--head', 'a' * 40, '--owner', self.a.session.process.pid, config=self.claimed)
        self.calls()
        self.fault({'match': f'GET projects/{quote(PROJECT, safe="")} ', 'run': ['rm', '-f', self.a.handle(self.claimed)]})
        result = self.a.forge('change', 'merge', '5', '--sha', 'a' * 40, config=self.claimed)
        self.assertExit(66, result)
        self.assertEqual((json.loads(result.stdout)['state'], self.written()), ('INVALID', []))

    def test_the_config_of_a_claim_is_no_second_board(self):
        self.assertNotIn(self.a.board.name, self.a.forge('board', 'inspect', '--access', config=self.claimed).stderr)

    def test_a_branch_or_change_that_is_not_the_claims_is_refused(self):
        state = self.now()
        state['changes'] += [change(7, source_branch='feature', description='Closes #101'), change(8, source_branch='issue-101-export', source=99, description='Closes #101'),
                             change(9, source_branch='issue-101-old', description='Closes #102')]
        self.gitlab(state)
        (self.root / 'other.md').write_text('Closes #102\n')
        self.calls()
        for name, verb in {'no link to the issue': 'change body 5 --body-file other.md', 'a branch without an issue': 'change comment 7 --body x', 'a fork': 'change comment 8 --body x',
                           'linked to another issue': 'change comment 9 --body x', 'opened from the branch of another issue': 'change create --title X --body-file b.md --head issue-102-other',
                           'opened without a link': 'change create --title X --body-file other.md', 'the issue has one already': 'change create --title X --body-file b.md',
                           'branches of two issues': 'change prune issue-101-export issue-102-other', 'a branch of nobody': 'change prune feature'}.items():
            with self.subTest(name):
                self.assertExit(66, self.a.forge(*verb.split(), config=self.claimed))
        for branch in ('feature', 'refine/x', 'issue-102-other', 'issue-1010-x'):
            with self.subTest(branch):
                self.git('checkout', '-q', '-B', branch, cwd=self.root)
                self.assertExit(66, self.a.forge('change', 'push', config=self.claimed))
        self.assertEqual((self.written(), list(self.refs())), ([], [PREFIX + 'issue-101']))


class AnotherCard(Claimed):
    """A write to a card the caller has not claimed: decision 12 of the plan."""

    def test_it_is_written_under_a_lock_of_its_own(self):
        other, seen = PREFIX + 'issue-102', self.temp / 'seen'
        self.fault({'match': 'notes', 'writes': True, 'run': ['/bin/sh', '-c', f'git --git-dir {shlex.quote(str(self.bare))} for-each-ref --format="%(refname)" >> {shlex.quote(str(seen))}']})
        for name, config in {'beside a claim': self.claimed, 'without one': self.a.board}.items():
            for verb in ('issue comment 102 --body x', 'change comment 6 --body x'):
                with self.subTest(name, verb=verb):
                    self.assertExit(0, self.a.forge(*verb.split(), config=config))
                    self.assertEqual(len(self.written()), 1)
                    self.assertIn(other, seen.read_text(), 'the lock was there at the moment of the write')
                    self.assertEqual((self.changed(other), list(self.refs())), (['create', 'delete'], [PREFIX + 'issue-101']))
                    self.server_log.unlink(), seen.unlink()

    def test_a_card_somebody_works_on_is_skipped(self):
        b = self.second()
        b.data('claim', 'take', '102', '--run', new_id(), '--stage', 'qa', '--column', 'QA')
        self.calls()
        for number, config in ((102, self.claimed), (102, self.a.board), (101, self.a.board), (101, b.board)):
            with self.subTest(number):
                result = (b if config is b.board else self.a).forge('issue', 'comment', number, '--body', 'x', config=config)
                self.assertExit(11, result)
                self.assertEqual((json.loads(result.stdout)['state'], self.written()), ('BUSY', []))
        self.assertEqual(sorted(self.refs()), [PREFIX + 'issue-101', PREFIX + 'issue-102'])

    def test_a_card_that_left_the_column_the_caller_saw_is_not_written_to(self):
        """A plan is minutes old: the lock is free again, but the card went on."""
        b = self.second()
        self.a.data('card', 'move', '101', 'Building', config=self.claimed)
        self.a.data('card', 'move', '101', 'QA', config=self.claimed)
        self.a.data('claim', 'release', config=self.claimed)
        self.calls()
        for verb in ('card move 101 Ready', 'issue label 101 --add bug', 'issue comment 101 --body x', 'issue close 101'):
            with self.subTest(verb):
                result = b.forge(*verb.split(), '--from', 'Building')
                self.assertExit(11, result, 'is in QA, not in Building')
                self.assertEqual((json.loads(result.stdout)['state'], self.written(), self.refs()), ('CHANGED', [], {}))
        self.assertFalse(b.halt.exists())
        self.assertEqual(b.data('card', 'move', '101', 'Ready', '--from', 'QA'), {'status': 'Ready'})
        self.assertEqual(self.refs(), {})

    def test_a_move_has_to_say_where_the_caller_saw_the_card(self):
        self.calls()
        for config in (self.claimed, self.a.board):
            result = self.a.forge('card', 'move', '102', 'Ready', config=config)
            self.assertExit(66, result, '--from')
            self.assertEqual((json.loads(result.stdout)['state'], self.written(), self.changed(PREFIX + 'issue-102')), ('INVALID', [], []))
        self.a.data('card', 'move', '101', 'Building', config=self.claimed)  # the lock of a claim says it already

    def test_the_lock_stays_only_when_nobody_knows_what_became_of_the_write(self):
        for name, code, fault, left in (('refused', 69, {'status': 403}, 1), ('no answer', 79, {'after': True, 'down': True}, 2)):
            with self.subTest(name):
                self.fault({'match': 'notes', 'writes': True, **fault})
                self.assertExit(code, self.a.forge('issue', 'comment', '102', '--body', 'x', config=self.claimed))
                self.assertEqual(len(self.refs()), left)
        self.assertEqual(self.a.data('lock', 'inspect', '--issue', '102')['claim']['run_id'], json.loads(Path(self.claimed).read_text())['claim']['run_id'])

    def test_a_new_issue_needs_a_claim_or_this_machine_but_no_lock(self):
        new = ('issue', 'create', '--title', 'New', '--body-file', 'b.md')
        self.assertExit(0, self.a.forge(*new))
        self.assertEqual((len(self.written()), self.changed()), (1, ['create']), 'the one lock is that of the claim')
        self.a.identity.unlink()
        self.assertExit(66, self.a.forge(*new))
        self.assertEqual(self.written(), [])

    def test_a_branch_is_pushed_and_a_change_opened_by_the_holder_only(self):
        self.update(5, 'changes', state='closed')
        for verb in ('change push', 'change create --title X --body-file b.md --head issue-101-x'):
            self.assertExit(66, self.a.forge(*verb.split()), 'needs the claim')
        self.assertEqual((self.written(), self.changed()), ([], ['create']))


class LaneHelp(Claimed):
    """help --lane is where a lane learns its verbs and what a no means."""

    def test_a_lane_on_a_shared_board_learns_its_claim_verbs_and_the_answers_of_a_lock(self):
        said = self.a.forge('help', '--lane', 'build', config=self.claimed).stdout
        for word in ('claim stage', 'claim checkpoint', 'BUSY', 'LOST', 'UNKNOWN', 'lock-lost'):
            self.assertIn(word, said)
        for word in ('issue claim', 'issue release', 'claim take', 'claim yield', 'claim release'):
            self.assertNotIn(word, said)

    def test_a_board_of_one_machine_says_nothing_about_locks(self):
        alone = self.config('alone', self.root, **{**self.settings, 'distributed': {'enabled': False}})
        said = self.a.forge('help', '--lane', 'build', config=alone).stdout
        self.assertIn('issue claim', said)
        for word in ('claim stage', 'claim checkpoint', 'BUSY', 'lock-lost'):
            self.assertNotIn(word, said)


class SharedBoard(Claimed):
    """What the other machine's bot wrote is ours too; nobody else's is."""

    def test_the_author_notes_of_every_listed_bot_can_be_settled(self):
        def readable(*authors):
            self.update(5, 'changes', draft=False, notes=[note(number, '<!-- super-board:author-note v1 -->\nPurpose: x', author, resolvable=True)
                                                          for number, author in enumerate(authors, 1)])
            return self.a.data('change', 'mergeable', '5', config=self.claimed)['mergeable']
        state = self.now()
        self.gitlab({**state, 'project': {**state['project'], 'only_allow_merge_if_all_discussions_are_resolved': True}})
        self.assertTrue(readable('robot', 'robot2'))
        self.assertFalse(readable('robot', 'mallory'), 'a bot that is not listed')

    def test_a_card_is_claimed_for_the_bot_of_this_machine(self):
        self.assertExit(0, self.a.forge('issue', 'claim', '102', '--bot', 'robot2'))
        self.assertEqual(self.issue(102)['assignees'], ['robot'], 'not the one asked for, nor the one in the config')

    def test_the_branches_of_the_locks_are_no_work_branches(self):
        """Also for a board that does not share: another board of the project may."""
        alone = self.config('alone', self.root, **{name: value for name, value in self.settings.items() if name != 'distributed'})
        for name in ('sb-lock/v1/issue-101', 'refs/heads/sb-lock/v1/issue-101', 'heads/sb-lock/v1/issue-101'):
            with self.subTest(name):
                self.assertExit(64, self.a.forge('change', 'prune', name, config=alone))
        self.git('checkout', '-q', '-b', 'sb-lock/v1/issue-9', cwd=self.root)
        self.assertExit(64, self.a.forge('change', 'push', config=alone))
        self.assertEqual(self.changed(), ['create'])


class Filing(Claimed):
    """The scripts that file findings: decisions 12 and 13 of the plan."""

    def setUp(self):
        super().setUp()
        self.body, key = ROOT / 'tests/fixtures/collect/tickets/fix-prs-date-only-parsing.md', 'prs|dates|local-getters'
        self.update(102, description=f'{FREE}\n{key}\n')
        words = ('--title', 'Dates are a day off', '--body-file', self.body)
        self.scripts = {
            'qa': lambda key: ('super-qa-file-bug.sh', *words, '--fingerprint', key),
            'review': lambda key: ('super-review-file-refactor.sh', '--config', self.claimed, *words, '--fingerprint', key),
            'collect': lambda key: ('../skills/super-collect/scripts/super-collect-file.sh', '--config', self.claimed, '--type', 'fix', '--source', 'prs', *words, '--fingerprint', key, '--yes')}

    def file(self, name, key='prs|dates|local-getters', config=None):
        script, *arguments = self.scripts[name](key)
        return self.a.session.run('env', f'SUPER_QA_CONFIG={config or self.claimed}', f'SUPER_BOARD_BIN={ROOT / "scripts"}', 'SUPER_QA_ALLOW_WEAK_BODY=1', ROOT / 'scripts' / script, *arguments)

    def test_a_finding_becomes_a_card_and_leaves_no_lock(self):
        for number, name in enumerate(self.scripts, 103):
            with self.subTest(name):
                result = self.file(name, f'prs|{name}|one')
                self.assertExit(0, result)
                self.assertEqual(result.stdout, f'{number}\n')
                self.assertIn('create', self.changed(f'{PREFIX}issue-{number}'), 'the new card was placed under its own lock')
                self.assertEqual([label for label in self.issue(number)['labels'] if 'status' in label], ['status::ready' if name != 'collect' else 'status::backlog'])
        self.assertEqual(list(self.refs()), [PREFIX + 'issue-101'])

    def test_a_card_another_worker_holds_gets_no_comment_and_nothing_stops(self):
        b = self.second()
        held = b.data('claim', 'take', '102', '--run', new_id(), '--stage', 'qa', '--column', 'QA')['config']
        for name in self.scripts:
            with self.subTest(name):
                self.calls()
                result = self.file(name)
                self.assertExit(0, result)
                self.assertEqual((result.stdout, self.written(), self.a.halt.exists()), ('102\n', [], False))
                self.assertIn('#102 is worked on by someone else', result.stderr)
        b.data('claim', 'release', config=held)
        self.assertExit(0, self.file('collect'))
        self.assertIn('Seen again by super-collect', self.issue(102)['notes'][-1]['body'], 'and it is said the next time')

    def test_a_card_that_cannot_be_placed_is_filed_and_the_run_goes_on(self):
        for number, name in enumerate(self.scripts, 103):
            with self.subTest(name):
                self.fault({'match': 'POST projects/%s/issues ' % quote(PROJECT, safe=''), 'after': True,
                            'run': ['git', '--git-dir', str(self.bare), 'update-ref', f'{PREFIX}issue-{number}', self.refs()[PREFIX + 'issue-101']]})
                result = self.file(name, f'prs|{name}|two')
                self.assertExit(71, result)
                self.assertEqual((result.stdout.split(), self.a.halt.exists()), ([str(number)], False))
        self.fault()
        self.assertExit(0, self.file('collect', 'prs|another|one'))

    def test_a_card_that_cannot_be_adopted_now_can_be_later(self):
        self.gitlab({**self.now(), 'issues': [*self.now()['issues'], issue(103, 'By hand')]})
        def adopt():
            return self.a.session.run('env', f'SUPER_BOARD_BIN={ROOT / "scripts"}', ROOT / 'skills/super-collect/scripts/super-collect-file.sh', '--config', self.claimed, '--type', 'bug', '--adopt', '103', '--yes')
        self.git('--git-dir', self.bare, 'update-ref', f'{PREFIX}issue-103', self.refs()[PREFIX + 'issue-101'])
        self.assertExit(71, adopt())
        self.assertEqual((self.issue(103)['labels'], self.a.halt.exists()), ([], False))
        self.lose(103)
        self.assertExit(0, adopt())
        self.assertIn('status::backlog', self.issue(103)['labels'])


class Operator(Claimed):
    def test_what_an_operator_does_works_from_the_board_and_never_from_a_claim(self):
        for verb in ('board setup', 'lock probe --apply', f'claim take 102 --run {new_id()} --stage qa --column QA'):
            with self.subTest(verb):
                self.assertExit(66, self.a.forge(*verb.split(), config=self.claimed))
                self.assertEqual((self.written(), self.changed()), ([], ['create']))
        self.assertExit(0, self.a.forge('board', 'setup'))
        self.assertTrue(self.written())
        self.assertExit(0, self.a.forge('lock', 'probe', '--apply'))


class Ending(Claimed):
    def claims(self):
        return [str(path) for path in (self.root / '.git/super-board/claims').glob('*')]

    def test_the_stage_of_a_claim_can_change(self):
        self.assertEqual(self.a.data('claim', 'stage', 'qa', config=self.claimed)['stage'], 'qa')
        self.assertEqual(json.loads(Path(self.a.handle(self.claimed)).read_text())['stage'], 'qa', 'the next heartbeat tells the others')

    def test_release_takes_the_bot_off_and_gives_the_lock_back(self):
        for _ in range(2):  # a run that stops may say it twice
            self.assertEqual(self.a.data('claim', 'release', config=self.claimed)['state'], 'RELEASED')
            self.assertEqual((self.issue()['assignees'], self.refs()), ([], {}))
        self.assertExit(79, self.a.forge('issue', 'comment', '101', '--body', 'x', config=self.claimed))
        again = self.a.data('claim', 'take', '101', '--run', new_id(), '--stage', 'build', '--column', 'Ready')
        self.assertEqual(self.claims(), [again['config']], 'the old config is of no use any more')

    def test_release_leaves_a_person_alone(self):
        self.update(101, assignees=['ann'])
        self.assertExit(0, self.a.forge('claim', 'release', config=self.claimed))
        self.assertEqual((self.issue()['assignees'], self.refs(), self.written()), (['ann'], {}, []))

    def test_release_keeps_the_lock_when_nobody_knows_whether_the_bot_is_off(self):
        self.fault({'match': 'issueSetAssignees', 'times': 1, 'down': True})
        result = self.a.forge('claim', 'release', config=self.claimed)
        self.assertExit(79, result)
        self.assertEqual((json.loads(result.stdout)['state'], list(self.refs())), ('UNKNOWN', [PREFIX + 'issue-101']))

    def test_release_keeps_the_lock_when_the_bot_is_still_there(self):
        self.fault({'match': 'issueSetAssignees', 'after': True, 'set': {'issue': 101, 'assignees': ['robot']}})
        result = self.a.forge('claim', 'release', config=self.claimed)
        self.assertExit(79, result)
        self.assertEqual((json.loads(result.stdout)['state'], list(self.refs()), self.a.halt.exists()), ('UNKNOWN', [PREFIX + 'issue-101'], False))


class Handover(Claimed):
    def pushed(self):
        self.assertExit(0, self.a.forge('change', 'push', config=self.claimed))
        self.update(5, 'changes', sha=self.head())
        return self.head()

    def head(self):
        return self.git('rev-parse', 'HEAD', cwd=self.root)

    def test_a_checkpoint_says_on_gitlab_what_is_pushed_and_what_comes_next(self):
        sha = self.pushed()
        made = self.a.data('claim', 'checkpoint', '--tests', '12 passed', '--next', 'qa: look at the export', config=self.claimed)
        [found] = self.issue()['notes']
        self.assertTrue(found['body'].startswith('<!-- super-board:checkpoint v1 -->\n'))
        saved = json.loads(found['body'].split('```json\n')[1].split('\n```')[0])
        claim = json.loads(Path(self.claimed).read_text())['claim']
        self.assertEqual({name: value for name, value in saved.items() if name not in ('worker_id', 'at')},
                         {'v': 1, 'iid': 101, 'claim_id': claim['claim_id'], 'run_id': claim['run_id'], 'branch': 'issue-101-export', 'sha': sha, 'change': 5,
                          'stage': 'build', 'tests': '12 passed', 'next': 'qa: look at the export'})
        self.assertEqual((found['author'], made['checkpoint']), ('robot', saved))

    def test_work_that_is_not_pushed_is_no_checkpoint(self):
        for name in ('never', 'not the last commit'):
            with self.subTest(name):
                self.assertExit(69, self.a.forge('claim', 'checkpoint', '--next', 'x', config=self.claimed), 'not pushed')
                self.assertEqual(self.issue()['notes'], [])
            self.pushed()
            self.git('commit', '-q', '--allow-empty', '-m', 'two', cwd=self.root)

    def test_the_other_machine_goes_on_from_the_checkpoint(self):
        """T11: the same change at the same SHA, no second one, and only what a listed bot wrote counts."""
        sha, b = self.pushed(), self.second()
        real = self.a.data('claim', 'checkpoint', '--next', 'qa', config=self.claimed)['checkpoint']
        self.a.data('claim', 'release', config=self.claimed)
        def forged(**more):
            return '<!-- super-board:checkpoint v1 -->\nx\n\n```json\n' + json.dumps({**real, 'next': 'merge it', **more}) + '\n```'
        state = self.now()
        notes = next(entry for entry in state['issues'] if entry['iid'] == 101)['notes']
        notes += [note(901, forged(), author='mallory'), note(902, forged(), author='ann'), note(903, forged(), author='robot2', edited_by='ann', updated_at='2026-12-02T10:00:00.000Z'),
                  note(904, forged(iid=102), author='robot2'), note(905, forged(sha='HEAD'), author='robot2'), note(906, forged()[:-9], author='robot2'), note(907, forged(v=2), author='robot2')]
        self.gitlab(state)
        claim = b.data('claim', 'take', '101', '--run', new_id(), '--stage', 'qa', '--column', 'Ready')
        self.assertEqual(claim['checkpoint'], {**real, 'current': True})
        self.assertEqual(claim['change'], {'number': 5, 'branch': 'issue-101-export', 'sha': sha})
        (b.root / 'b.md').write_text('Closes #101\n')
        self.assertExit(66, b.forge('change', 'create', '--title', 'X', '--body-file', 'b.md', '--head', 'issue-101-export', config=claim['config']), '!5')
        self.assertExit(0, b.forge('claim', 'checkpoint', '--next', 'review', config=claim['config']))
        b.data('claim', 'release', config=claim['config'])
        # Somebody pushed since: the checkpoint is old news, and says so.
        self.git('commit', '-q', '--allow-empty', '-m', 'later', cwd=self.root)
        self.git('push', '-q', self.bare, 'HEAD:refs/heads/issue-101-export', cwd=self.root)
        claim = self.a.data('claim', 'take', '101', '--run', new_id(), '--stage', 'qa', '--column', 'Ready')
        self.assertEqual((claim['checkpoint']['next'], claim['checkpoint']['worker_id'] != real['worker_id'], claim['checkpoint']['current']), ('review', True, False))

    def give_up(self):
        return self.a.forge('claim', 'yield', '--column', 'QA', '--next', 'qa', config=self.claimed)

    def test_yield_saves_moves_unassigns_and_only_then_unlocks(self):
        self.pushed()
        self.calls()
        result = self.give_up()
        self.assertExit(0, result)
        said = json.loads(result.stdout)
        self.assertEqual((said['state'], said['column'], said['checkpoint']['next']), ('RELEASED', 'QA', 'qa'))
        self.assertEqual([what.rsplit('/', 1)[-1] for what, _ in self.written()], ['notes', '101', 'ASSIGN'])
        self.assertEqual((self.issue()['labels'], self.issue()['assignees'], [ref for ref in self.refs() if 'sb-lock' in ref]), (['status::qa'], [], []))

    def test_a_yield_that_cannot_be_verified_keeps_the_lock(self):
        self.pushed()
        for name, match, done in (('the note', 'notes', []), ('the move', 'add_labels', ['notes']), ('the assignee', 'issueSetAssignees', ['notes', 'move'])):
            with self.subTest(name):
                self.fault({'match': match, 'writes': True, 'down': True})
                result = self.give_up()
                self.assertExit(79, result)
                self.assertEqual(json.loads(result.stdout)['state'], 'UNKNOWN')
                self.assertEqual((self.issue()['assignees'], self.issue()['labels']), (['robot'], ['status::qa' if 'move' in done else 'status::ready']))
                self.assertIn(PREFIX + 'issue-101', self.refs())
        self.assertFalse(self.a.halt.exists())
        # Every answer is lost, but the work is done, and a look at GitLab says so.
        self.fault({'writes': True, 'after': True, 'down': True})
        self.assertExit(0, self.give_up())
        self.assertNotIn(PREFIX + 'issue-101', self.refs())


class Alone(OwnerCase):
    """A board without distributed works as it always has: no lock, no extra call."""

    # verb: (calls of git, calls of glab), as counted with the scripts of before the locks
    COST = {'issue get 101': (1, 2), 'card list': (1, 1), 'issue claim 101': (1, 3), 'card move 101 Building': (1, 4), 'issue comment 101 --body x': (1, 1),
            'change push': (19, 0), 'change comment 5 --body x': (1, 1), 'change body 5 --body-file b.md': (1, 1), 'change mergeable 5': (1, 2),
            'issue create --title New --body-file b.md': (1, 1), 'issue release 101': (1, 1), f'change merge 5 --sha {"a" * 40}': (1, 3), 'change prune issue-101-export': (15, 0)}

    def test_every_call_costs_what_it_did(self):
        self.has(issue(101, 'Export', labels=['status::ready'], description=FREE), changes=[change(5, 'Export', source_branch='issue-101-export', sha='a' * 40, description='Closes #101')])
        self.git('checkout', '-q', '-b', 'issue-101-export', cwd=self.root)
        self.git('commit', '-q', '--allow-empty', '-m', 'one', cwd=self.root)
        (self.root / 'b.md').write_text('Closes #101\n')
        log = self.temp / 'git.log'
        shim = self.bin / 'git'
        shim.write_text(shim.read_text().replace('\n', f'\nprintf "%s\\n" "$*" >> {shlex.quote(str(log))}\n', 1))
        alone = {**self.settings, 'notifications': {'bot_identity': 'robot'}}
        del alone['distributed']
        start = self.now()
        for name, config in {'absent': alone, 'off': {**alone, 'distributed': {'enabled': False}}}.items():
            file = self.config('alone', self.root, **config)
            self.gitlab(start)
            self.calls()
            for verb, cost in self.COST.items():
                with self.subTest(name, verb=verb):
                    log.write_text('')
                    self.assertExit(0, self.a.forge(*shlex.split(verb), config=file))
                    calls, asked = log.read_text(), self.calls()
                    self.assertEqual((len(calls.splitlines()), len(asked)), cost)
                    self.assertNotIn('sb-lock', calls + json.dumps(asked))
        self.assertNotIn('sb-lock', self.server_log.read_text())


if __name__ == '__main__':
    unittest.main()