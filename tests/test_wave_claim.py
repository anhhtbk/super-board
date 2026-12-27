#!/usr/bin/env python3
"""The run loop of a board that several machines share: which cards a wave gets, and how it gives them
back. A real remote, real git over HTTP, the fake GitLab, two clones, two bots."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from wave_case import FREE, ROOT, WAVE, Barrier, WaveCase, change, issue, new_id  # noqa: E402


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

    def test_no_plan_without_the_lock_list(self):
        self.faults({'on': 'ls-remote', 'say': {'rc': 128, 'err': 'fatal: unable to access: The requested URL returned error: 403\n'}})
        result = self.a.session.run('bash', self.PLANNER, '--config', self.a.board)
        self.assertExit(69, result, 'cannot read')
        self.assertNotIn('"cards"', result.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
