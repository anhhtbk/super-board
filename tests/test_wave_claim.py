#!/usr/bin/env python3
"""The run loop of a board that several machines share: which cards a wave gets, and how it gives them
back. A real remote, real git over HTTP, the fake GitLab, two clones, two bots."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from fake_glab import note  # noqa: E402
from wave_case import FORGE, FREE, PREFIX, ROOT, WAVE, Barrier, Machine, Session, WaveCase, change, issue, new_id  # noqa: E402


class Take(WaveCase):
    def ready(self, *numbers, **more):
        self.has(*(issue(number, f'Card {number}', labels=['status::ready'], description=FREE) for number in numbers), **more)

    def test_t02_two_machines_with_one_list_work_on_two_cards(self):
        self.ready(101, 102)
        self.settings['max_workers'] = 1
        self.config(self.a.board.stem, self.a.root, **self.settings)
        b = self.second()
        plans = [(machine, self.listed(machine, (101, 'Ready'), (102, 'Ready'))) for machine in (self.a, b)]
        # Both want #101 before either has it.
        gate = Barrier(2)
        self.faults({'on': 'push', 'meet': gate.port, 'times': 2})
        with ThreadPoolExecutor(2) as pool:
            both = [pool.submit(self.wave, machine, 'take', '--cards', path) for machine, path in plans]
            gate.gather()
            self.assertEqual(self.refs(), {})
            self.faults()
            gate.open()
            waves = [self.said(0, one.result()) for one in both]
        taken = [[card['number'] for card in wave['cards']] for wave in waves]
        self.assertEqual(sorted(taken), [[101], [102]], 'no slot stays empty because of a busy card')
        self.assertEqual(sorted((row['number'], row['state']) for wave in waves for row in wave['skipped']), [(101, 'BUSY')])
        self.assertEqual(self.locked(), {wave['cards'][0]['number']: wave['cards'][0]['claim_id'] for wave in waves})
        for machine, wave in zip((self.a, b), waves):
            [card] = wave['cards']
            self.assertEqual(self.issue(card['number'])['assignees'], [machine.bot])
            claim = json.loads(Path(card['config']).read_text())['claim']
            self.assertEqual((claim['iid'], claim['run_id'], card['status'], card['lane']), (card['number'], wave['run'], 'Ready', 'build'))
        self.assertEqual([what for what, _ in self.written()], ['ASSIGN', 'ASSIGN'])

    def test_a_busy_card_is_passed_over_and_the_list_goes_on(self):
        """The planner does not cut the list, so a slot never waits behind cards of another machine."""
        self.ready(101, 102, 103, 104)
        b = self.second()
        first = self.claimed(b, (101, 'Ready'), (102, 'Ready'))
        wave = self.claimed(self.a, *((number, 'Ready') for number in (101, 102, 103, 104)))
        self.assertEqual([card['number'] for card in wave['cards']], [103, 104])
        self.assertEqual([(row['number'], row['state']) for row in wave['skipped']], [(101, 'BUSY'), (102, 'BUSY')])
        # The slots are full: nothing more is asked for, and nothing is held for later.
        again = self.claimed(self.a, (101, 'Ready'))
        self.assertEqual((again['slots'], again['cards'], again['skipped']), (0, [], []))
        self.assertEqual(self.locked(), {card['number']: card['claim_id'] for card in first['cards'] + wave['cards']})

    def test_max_workers_counts_the_clones_of_one_machine_together(self):
        self.ready(101, 102, 103, 104)
        root = self.clone('a-again')
        self.git('remote', 'set-url', 'origin', self.git('remote', 'get-url', 'origin', cwd=self.root), cwd=root)
        again = Machine(self, 'a-again', root, self.home, 'bot-token', 'robot')
        cards = [(number, 'Ready') for number in (101, 102, 103, 104)]
        self.assertEqual(len(self.claimed(self.a, cards[0])['cards']), 1)
        self.claimed(self.second(), cards[3])  # another machine has its own slots
        wave = self.claimed(again, *cards[1:])
        self.assertEqual((wave['slots'], [card['number'] for card in wave['cards']]), (1, [102]))
        self.assertEqual(self.claimed(self.a, *cards[2:])['slots'], 0)

    def test_two_clones_of_one_machine_that_ask_at_once_share_its_slots(self):
        root = self.clone('a-again')
        self.git('remote', 'set-url', 'origin', self.git('remote', 'get-url', 'origin', cwd=self.root), cwd=root)
        again = Machine(self, 'a-again', root, self.home, 'bot-token', 'robot')
        for turn in range(3):
            with self.subTest(turn=turn), ThreadPoolExecutor(2) as pool:
                self.ready(101, 102, 103, 104)
                plans = [(self.a, self.listed(self.a, (101, 'Ready'), (102, 'Ready'))), (again, self.listed(again, (103, 'Ready'), (104, 'Ready')))]
                waves = [self.said(0, one.result()) for one in [pool.submit(self.wave, machine, 'take', '--cards', path) for machine, path in plans]]
                self.assertEqual((sum(len(wave['cards']) for wave in waves), len(self.locked())), (2, 2))
                for (machine, _), wave in zip(plans, waves):
                    for card in wave['cards']:
                        machine.data('claim', 'release', config=card['config'])

    def test_nothing_free_is_no_error(self):
        self.ready(101)
        self.claimed(self.second(), (101, 'Ready'))
        self.calls()
        wave = self.claimed(self.a, (101, 'Ready'))
        self.assertEqual((wave['cards'], wave['skipped'][0]['number'], self.written()), ([], 101, []))

    def test_t04_a_card_that_changed_since_the_plan_is_left_alone(self):
        self.ready(101, 102, 103, 104, 105)
        blocker = issue(90, 'First', labels=['status::ready'], description=FREE)
        state = self.now()
        state['issues'].append(blocker)
        self.gitlab(state)
        path = self.listed(self.a, *((number, 'Ready') for number in (101, 102, 103, 104, 105)))
        self.update(101, state='closed', labels=['status::done'])
        self.update(102, assignees=['ann'])
        self.update(103, description='## Blocked by\n- #90\n')
        self.update(104, labels=['status::building'])
        before = {number: self.issue(number) for number in (101, 102, 103, 104)}
        wave = self.said(0, self.wave(self.a, 'take', '--cards', path))
        self.assertEqual([card['number'] for card in wave['cards']], [105])
        self.assertEqual([(row['number'], row['state']) for row in wave['skipped']], [(number, 'CHANGED') for number in (101, 102, 103, 104)])
        self.assertEqual({number: self.issue(number) for number in before}, before, 'what a person did stays')
        self.assertEqual(([what for what, _ in self.written()], list(self.locked())), (['ASSIGN'], [105]))

    def test_a_refusal_ends_the_wave_before_anything_is_dispatched(self):
        self.ready(101, 102)
        hook = self.bare / 'hooks/pre-receive'
        hook.write_text('#!/bin/sh\nif grep -q issue-102; then echo "not allowed" >&2; exit 1; fi\n')
        hook.chmod(0o755)
        said = self.claimed(self.a, (101, 'Ready'), (102, 'Ready'), code=69)
        self.assertEqual((said['state'], said['returned'], said['kept']), ('DENIED', [101], []))
        self.assertNotIn('cards', said)
        self.assertEqual((self.locked(), self.issue(101)['assignees'], self.a.halt.exists()), ({}, [], False))
        self.a.identity.unlink()
        self.assertEqual((self.claimed(self.a, (101, 'Ready'), code=66)['state'], self.locked()), ('INVALID', {}))

    def test_a_card_nobody_can_verify_takes_its_slot_and_no_other(self):
        self.ready(101, 102, 103)
        self.fault({'match': 'issueSetAssignees', 'times': 1, 'after': True, 'set': {'issue': 101, 'labels': ['status::building']}},
                   {'match': 'issueSetAssignees', 'times': 1, 'after': True, 'set': {'issue': 101, 'assignees': ['robot']}})
        wave = self.claimed(self.a, (101, 'Ready'), (102, 'Ready'), (103, 'Ready'))
        self.assertEqual(([(row['number'], row['state']) for row in wave['unknown']], [card['number'] for card in wave['cards']]), ([(101, 'UNKNOWN')], [102]))
        self.assertEqual((sorted(self.locked()), self.a.halt.exists()), ([101, 102], False))

    def test_a_halted_run_claims_nothing(self):
        self.ready(101)
        self.a.forge('run', 'halt', 'rate limit')
        result = self.wave(self.a, 'take', '--cards', self.listed(self.a, (101, 'Ready')))
        self.assertExit(79, result, 'HALT')
        self.assertEqual((json.loads(result.stdout)['state'], self.locked()), (None, {}))

    def test_a_card_with_two_changes_is_for_a_person_and_holds_nothing(self):
        both = [change(number, 'Export', source_branch=f'issue-101-{name}', sha='a' * 40, description='Closes #101') for number, name in ((5, 'one'), (6, 'two'))]
        self.ready(101, 102, changes=both)
        wave = self.claimed(self.a, (101, 'Ready'), (102, 'Ready'))
        self.assertEqual([card['number'] for card in wave['cards']], [102])
        [row] = wave['person']
        self.assertEqual(row['number'], 101)
        self.assertIn('several open changes', row['reason'])
        self.assertEqual((list(self.locked()), self.issue(101)['assignees']), ([102], []))


class Plan(WaveCase):
    PLANNER = ROOT / 'scripts/super-board-wave-plan.sh'

    def planned(self, machine, code=0):
        return self.said(code, machine.session.run('bash', self.PLANNER, '--config', machine.board))

    def test_the_plan_leaves_out_what_is_locked_and_is_not_cut(self):
        """Decision 15: a lock decides, not a missing assignee. One of each kind, locked by the other machine."""
        def blocked(number, *labels):
            return issue(number, f'Card {number}', labels=['status::blocked', *labels], description='## Blocked by\n- #90\n')
        ready = [issue(number, f'Card {number}', labels=['status::ready'], description=FREE) for number in (101, 102, 103, 104)]
        self.has(issue(90, 'Old', state='closed', labels=['status::done']), *ready, blocked(105), blocked(106),
                 issue(107, 'Card 107', labels=['status::building'], description=FREE), issue(108, 'Card 108', labels=['status::building'], description=FREE))
        before = self.planned(self.a)
        self.assertEqual(([card['number'] for card in before['cards']], [card['number'] for card in before['sweep']], [card['number'] for card in before['stranded']]),
                         ([101, 102, 103, 104], [105, 106], [107, 108]), 'more than max_workers')
        self.assertEqual(before['locked'], [])
        b = self.second()
        for number, column in ((101, 'Ready'), (106, 'Blocked'), (108, 'Building')):
            b.data('claim', 'take', number, '--run', new_id(), '--stage', 'build', '--column', column)
        for number in (106, 108):
            self.update(number, assignees=[])  # the lock alone has to do
        plan = self.planned(self.a)
        self.assertEqual({name: [card['number'] for card in plan[name]] for name in ('cards', 'sweep', 'stranded')}, {'cards': [102, 103, 104], 'sweep': [105], 'stranded': [107]})
        self.assertEqual([(card['number'], card['status'], card['stale']) for card in plan['locked']], [(101, 'Ready', False), (106, 'Blocked', False), (108, 'Building', False)])

    def test_a_card_another_machine_can_do_is_left_free(self):
        """This machine reports what it lacks and touches nothing; the one with the key takes the card."""
        self.has(issue(101, 'Card 101', labels=['status::ready'], description='## Context\n- **Needs:** env `SB_TEST_KEY`\n\n' + FREE))
        plan = self.planned(self.a)
        self.assertEqual((plan['cards'], [(card['number'], card['missing']) for card in plan['lacking']]), ([], [(101, ['env SB_TEST_KEY: missing'])]))
        self.assertEqual((self.issue(101)['labels'], self.issue(101)['assignees'], list(self.locked())), (['status::ready'], [], []))
        b = self.second()
        (b.root / '.env').write_text('SB_TEST_KEY=x\n', encoding='utf-8')
        plan = self.planned(b)
        self.assertEqual(([card['number'] for card in plan['cards']], plan['lacking']), ([101], []))

    def test_a_card_a_person_put_back_in_ready_can_be_taken(self):
        self.has(issue(101, 'Card 101', labels=['status::ready'], description=FREE, notes=[note(1, '🔐\nblocked-by: -')]))
        [card] = self.planned(self.a)['cards']
        wave = self.claimed(self.a, (card['number'], 'Ready'))
        self.assertEqual([card['number'] for card in wave['cards']], [101])

    def test_no_plan_without_the_lock_list(self):
        self.faults({'on': 'ls-remote', 'say': {'rc': 128, 'err': 'fatal: unable to access: The requested URL returned error: 403\n'}})
        result = self.a.session.run('bash', self.PLANNER, '--config', self.a.board)
        self.assertExit(69, result, 'cannot read')
        self.assertNotIn('"cards"', result.stdout)


class Continue(WaveCase):
    """T11: the next machine goes on where the last one stopped."""

    def setUp(self):
        super().setUp()
        self.branch(self.a, 'issue-101-export', 'one')
        self.has(issue(101, 'Export', labels=['status::ready'], description=FREE),
                 changes=[change(5, 'Export', source_branch='issue-101-export', sha=self.head(), description='Closes #101')])
        config = self.claimed(self.a, (101, 'Ready'))['cards'][0]['config']
        self.a.data('claim', 'yield', '--column', 'QA', '--tests', '3 passed', '--next', 'qa: look at the export', config=config)
        self.b = self.second()
        self.calls()

    def test_t11_the_same_branch_and_change_at_the_same_commit(self):
        self.git('--git-dir', self.bare, 'update-ref', f'{PREFIX}issue-999', self.head())
        [card] = self.claimed(self.b, (101, 'QA'))['cards']
        self.assertEqual(card['resume'], {'branch': 'issue-101-export', 'sha': self.head(), 'change': 5, 'tests': '3 passed', 'next': 'qa: look at the export'})
        self.assertEqual(self.git('rev-parse', 'refs/remotes/origin/issue-101-export', cwd=self.b.root), self.head())
        self.assertNotIn('issue-999', self.git('for-each-ref', cwd=self.b.root), 'no lock of another card was fetched')
        self.assertEqual(([what for what, _ in self.written()], len(self.now()['changes'])), (['ASSIGN'], 1))

    def test_work_that_moved_on_is_for_a_person_until_a_person_said_yes(self):
        old = self.head()
        self.branch(self.a, 'issue-101-export', 'two')
        self.update(5, 'changes', sha=self.head())
        wave = self.claimed(self.b, (101, 'QA'))
        self.assertEqual((wave['cards'], [row['number'] for row in wave['person']], self.locked(), self.issue()['assignees']), ([], [101], {}, []))
        self.assertIn(old[:12], wave['person'][0]['reason'])
        wave = self.claimed(self.b, (101, 'QA'), more=('--accept', f'101={old}'))
        self.assertEqual((wave['cards'], len(wave['person'])), ([], 1), 'the yes was for another commit')
        [card] = self.claimed(self.b, (101, 'QA'), more=('--accept', f'101={self.head()}'))['cards']
        self.assertEqual((card['resume']['sha'], card['resume']['change']), (self.head(), 5))
        self.b.data('claim', 'release', config=card['config'])
        self.assertEqual(len(self.claimed(self.a, (101, 'QA'))['cards']), 1, 'the yes is on GitLab, for every machine')

    def test_a_change_gitlab_shows_at_another_commit_is_left_for_later(self):
        self.update(5, 'changes', sha='c' * 40)
        wave = self.claimed(self.b, (101, 'QA'))
        self.assertEqual((wave['cards'], [row['state'] for row in wave['skipped']], self.locked()), ([], ['CHANGED'], {}))

    def test_a_branch_nobody_wrote_down_is_continued_and_two_are_for_a_person(self):
        self.update(101, notes=[], labels=['status::ready'])
        state = self.now()
        self.gitlab({**state, 'changes': []})
        [card] = self.claimed(self.b, (101, 'Ready'))['cards']
        self.assertEqual(card['resume'], {'branch': 'issue-101-export', 'sha': self.head(), 'change': None, 'tests': '', 'next': ''})
        self.b.data('claim', 'release', config=card['config'])
        self.branch(self.a, 'issue-101-again', 'three')
        wave = self.claimed(self.b, (101, 'Ready'))
        self.assertEqual((wave['cards'], len(wave['person']), self.locked()), ([], 1, {}))
        self.assertIn('issue-101-again', wave['person'][0]['reason'])

    def test_what_only_this_clone_has_is_for_a_person(self):
        self.git('fetch', '-q', self.bare, 'issue-101-export', cwd=self.b.root)
        self.git('worktree', 'add', '-q', '-b', 'issue-101-export', self.b.root / '.claude/worktrees/issue-101-qa', self.head(), cwd=self.b.root)
        tree = self.b.root / '.claude/worktrees/issue-101-qa'
        (tree / 'new.txt').write_text('half done')
        wave = self.claimed(self.b, (101, 'QA'))
        self.assertEqual((wave['cards'], len(wave['person']), self.locked(), tree.exists()), ([], 1, {}, True))
        self.assertIn('not committed', wave['person'][0]['reason'])
        (tree / 'new.txt').unlink()
        self.git('commit', '-q', '--allow-empty', '-m', 'never pushed', cwd=tree)
        wave = self.claimed(self.b, (101, 'QA'))
        self.assertEqual((wave['cards'], len(wave['person']), self.locked(), tree.exists()), ([], 1, {}, True))
        self.assertIn('issue-101-export', wave['person'][0]['reason'])
        self.git('reset', '-q', '--hard', 'HEAD~1', cwd=tree)
        self.assertEqual(len(self.claimed(self.b, (101, 'QA'))['cards']), 1)
        self.assertFalse(tree.exists(), 'a clean leftover makes room for the lane')


class Finish(WaveCase):
    """The end of a card on this machine: the next one, here or elsewhere, finds everything on the remote."""

    def setUp(self):
        super().setUp()
        self.git('commit', '-q', '--allow-empty', '-m', 'base', cwd=self.root)
        self.has(*(issue(number, f'Card {number}', labels=['status::ready'], description=FREE) for number in (101, 102)))
        self.wave_a = self.claimed(self.a, (101, 'Ready'), (102, 'Ready'))
        self.config_of = {card['number']: card['config'] for card in self.wave_a['cards']}
        self.tree = self.root / '.claude/worktrees/issue-101-build'
        self.git('worktree', 'add', '-q', '-b', 'issue-101-export', self.tree, cwd=self.root)
        self.calls()

    def work(self, words='one', send=True):
        if send:
            self.branch(self.a, 'issue-101-export', words, self.tree)
        else:
            self.git('commit', '-q', '--allow-empty', '-m', words, cwd=self.tree)

    def finish(self, number=101, code=0):
        [row] = self.said(code, self.wave(self.a, 'finish', config=self.config_of[number]))['cards']
        return row

    def in_column(self, name, **more):
        self.update(101, labels=[f'status::{name}'], **more)

    def test_a_card_that_moved_on_is_saved_unassigned_and_unlocked(self):
        self.work()
        self.in_column('qa')
        self.a.data('claim', 'checkpoint', '--tests', '3 passed', '--next', 'qa: look at the export', config=self.config_of[101])
        row = self.finish()
        self.assertEqual((row['number'], row['lock'], row['column'], row['worktrees']), (101, 'released', 'QA', []))
        self.assertEqual((self.issue()['labels'], self.issue()['assignees'], list(self.locked())), (['status::qa'], [], [102]))
        self.assertFalse(self.tree.exists())
        [card] = self.claimed(self.second(), (101, 'QA'))['cards']
        self.assertEqual((card['resume']['sha'], card['resume']['next'], card['resume']['tests']), (self.git('--git-dir', self.bare, 'rev-parse', 'issue-101-export'), 'qa: look at the export', '3 passed'))
        self.assertEqual(self.finish()['lock'], 'released', 'asked again it changes nothing')
        self.assertEqual(self.issue()['assignees'], ['robot2'])

    def test_a_stop_in_building_goes_back_to_ready_and_blocked_waits_without_a_lock(self):
        self.work(send=False)
        self.in_column('building')
        row = self.finish()
        self.assertEqual((row['lock'], row['column'], self.issue()['labels']), ('released', 'Ready', ['status::ready']))
        self.assertIn('refs/heads/issue-101-export', self.refs(), 'the last commits were pushed')
        self.update(102, labels=['status::blocked'])
        self.assertEqual((self.finish(102)['column'], self.issue(102)['labels'], self.locked()), ('Blocked', ['status::blocked'], {}))

    def test_a_card_that_is_done_is_only_let_go(self):
        self.work()
        self.in_column('done', state='closed')
        self.git('--git-dir', self.bare, 'update-ref', '-d', 'refs/heads/issue-101-export')
        self.assertEqual((self.finish()['lock'], self.issue()['assignees'], self.issue()['notes'], self.issue()['labels']), ('released', [], [], ['status::done']))

    def test_work_that_is_not_saved_keeps_its_lock(self):
        (self.tree / 'new.txt').write_text('half done')
        row = self.finish()
        self.assertEqual((row['lock'], row['worktrees']), ('kept', [str(self.tree)]))
        self.assertIn('not committed', row['reason'])
        self.assertEqual((self.written(), sorted(self.locked()), self.tree.exists()), ([], [101, 102], True))

    def test_a_lock_that_is_lost_leaves_everything_as_it_is(self):
        self.work()
        self.lose()
        row = self.finish()
        self.assertEqual((row['lock'], self.written(), self.tree.exists()), ('lost', [], True))

    def test_the_end_of_a_wave_gives_back_what_the_run_still_holds_and_no_other(self):
        self.update(102, labels=['status::blocked'])
        self.has(*self.now()['issues'], issue(103, 'Card 103', labels=['status::qa'], description=FREE))
        other = self.a.data('claim', 'take', '103', '--run', new_id(), '--stage', 'qa', '--column', 'QA')
        rows = self.said(0, self.wave(self.a, 'finish', '--run', self.wave_a['run']))['cards']
        self.assertEqual({row['number']: (row['lock'], row['column']) for row in rows}, {101: ('released', 'Ready'), 102: ('released', 'Blocked')})
        self.assertEqual(self.locked(), {103: other['claim_id']})
        self.assertEqual(self.said(0, self.wave(self.a, 'finish', '--run', self.wave_a['run']))['cards'], [])


class Stop(WaveCase):
    """T10: a stop ends what this run holds on this machine, and nothing of anybody else."""

    def setUp(self):
        super().setUp()
        # The stop of a board alone looks for its processes on the whole machine. Never from a test.
        (self.bin / 'pgrep').write_text('#!/bin/sh\nexit 1\n')
        (self.bin / 'pgrep').chmod(0o755)
        self.git('commit', '-q', '--allow-empty', '-m', 'base', cwd=self.root)
        self.has(*(issue(number, f'Card {number}', labels=['status::ready'], description=FREE) for number in (101, 102, 103)))

    def working(self, machine, *cards):
        """A wave with a Builder at work on every card: the card in Building, a worktree, a process."""
        wave = self.claimed(machine, *((number, 'Ready') for number in cards))
        for card in wave['cards']:
            number = card['number']
            tree = machine.root / f'.claude/worktrees/issue-{number}-build'
            self.git('commit', '-q', '--allow-empty', '-m', 'base', cwd=machine.root)
            self.git('worktree', 'add', '-q', '-b', f'issue-{number}-x', tree, cwd=machine.root)
            self.git('commit', '-q', '--allow-empty', '-m', 'work', cwd=tree)
            machine.data('card', 'move', number, 'Building', config=card['config'])
            worker = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)', '--config', card['config']], env=machine.env, cwd=tree)
            self.addCleanup(lambda worker=worker: (worker.kill(), worker.wait()))
            card.update(tree=tree, worker=worker)
        return wave

    def stop(self, machine, *args):
        return self.said(0, machine.session.run('bash', ROOT / 'scripts/super-board-stop.sh', machine.board.stem, *args))

    def test_t10_stopping_one_machine_leaves_the_other_at_work(self):
        [mine] = self.working(self.a, 101)['cards']
        b = self.second()
        [theirs] = self.working(b, 102)['cards']
        before, ref = self.issue(102), self.refs()[f'{PREFIX}issue-102']
        [row] = self.stop(self.a)['cards']
        self.assertEqual((row['number'], row['lock'], row['column']), (101, 'released', 'Ready'))
        self.assertIsNotNone(mine['worker'].poll(), 'its worker is ended')
        self.assertEqual((self.issue(101)['labels'], self.issue(101)['assignees'], mine['tree'].exists()), (['status::ready'], [], False))
        self.assertIn('refs/heads/issue-101-x', self.refs())
        # B: the claim, the labels, the assignee, the worktree, the process.
        self.assertEqual((self.locked(), self.refs()[f'{PREFIX}issue-102'], self.issue(102)), ({102: theirs['claim_id']}, ref, before))
        self.assertEqual((theirs['tree'].exists(), theirs['worker'].poll()), (True, None))
        self.assertExit(0, b.forge('issue', 'comment', '102', '--body', 'still here', config=theirs['config']))

    def test_a_stopped_run_takes_no_new_card(self):
        run = self.working(self.a, 101)['run']
        self.assertEqual(self.stop(self.a)['run'], run)
        wave = self.claimed(self.a, (102, 'Ready'), more=('--run', run))
        self.assertEqual((wave['stopped'], wave['cards'], self.locked()), (True, [], {}))

    def test_the_marks_of_runs_long_over_are_cleared_away(self):
        run = self.working(self.a, 101)['run']
        marks = self.a.root / '.git/super-board/stops'
        marks.mkdir(parents=True)
        for name in ('over', 'recent', run):
            (marks / name).touch()
        for name in ('over', run):
            os.utime(marks / name, (0, 0))
        self.stop(self.a, '--run', run)
        self.assertEqual({path.name for path in marks.iterdir()}, {'recent', run})

    def test_a_run_of_another_session_here_is_only_told_to_end(self):
        """Its lanes are alive in there, so nobody else can say that no write is under way."""
        self.settings['max_workers'] = 3
        self.config(self.a.board.stem, self.a.root, **self.settings)
        [mine] = self.working(self.a, 101)['cards']
        other = Session(self.a.env, self.root, self.temp)
        self.addCleanup(other.end)
        ours, self.a.session = self.a.session, other
        self.addCleanup(ours.end)
        mine_too = self.working(self.a, 103)
        result = self.wave(self.a, 'stop')
        self.assertExit(64, result, '--run')
        rows = self.stop(self.a, '--run', json.loads(Path(mine['config']).read_text())['claim']['run_id'])['cards']
        self.assertEqual([(row['number'], row['lock']) for row in rows], [(101, 'kept')])
        self.assertIn('session', rows[0]['reason'])
        self.assertEqual((sorted(self.locked()), mine['worker'].poll(), mine_too['cards'][0]['worker'].poll()), ([101, 103], None, None))

    def test_a_card_nobody_watches_any_more_keeps_its_lock(self):
        [mine] = self.working(self.a, 101)['cards']
        self.a.session.end()
        [row] = self.a.locks_local()
        self.until(lambda: not self.a.locks_local()[0]['supervised'], 'the supervisor ends with its session')
        self.a.session = Session(self.a.env, self.root, self.temp)
        [row] = self.stop(self.a)['cards']
        self.assertEqual((row['lock'], self.locked(), self.issue(101)['assignees'], mine['tree'].exists()), ('kept', {101: mine['claim_id']}, ['robot'], True))

    def test_a_write_under_way_comes_to_its_end_first(self):
        [mine] = self.working(self.a, 101)['cards']
        gate = Barrier(1)
        self.faults({'on': 'ls-remote', 'meet': gate.port, 'times': 1})
        write = subprocess.Popen([sys.executable, FORGE, 'issue', 'comment', '101', '--body', 'half way', '--config', mine['config']], env=self.a.env, cwd=self.root,
                                 stdout=subprocess.DEVNULL)
        self.addCleanup(lambda: (write.kill(), write.wait()))
        gate.gather()
        with ThreadPoolExecutor(1) as pool:
            stop = pool.submit(self.stop, self.a)
            self.until(lambda: mine['worker'].poll() is not None, 'the worker is ended')
            self.assertEqual((write.poll(), list(self.locked()), self.issue(101)['assignees']), (None, [101], ['robot']))
            gate.open()
            [row] = stop.result()['cards']
        self.assertEqual((write.wait(), row['lock'], [entry['body'].splitlines()[0] for entry in self.issue(101)['notes']]),
                         (0, 'released', ['half way', '<!-- super-board:checkpoint v1 -->']))

    def test_nothing_to_stop(self):
        self.assertEqual(self.stop(self.a)['cards'], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
