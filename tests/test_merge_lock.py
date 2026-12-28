#!/usr/bin/env python3
"""The merge gate on a board that several machines share: one merge at a time into a target branch,
under the lock of the issue and that of the target. Offline: two clones, a real git server and
tests/fixtures/fake_glab.py. The gate of one machine is tested in test_gate_gitlab.py."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from wave_case import FREE, PREFIX, ROOT, WaveCase, change, issue, new_id, note  # noqa: E402,F401

GATE = ROOT / 'scripts/super-board-merge-gate.sh'
MERGE = PREFIX + 'merge-'


class SharedGate(WaveCase):
    policy = {'default': 'auto'}

    def setUp(self):
        super().setUp()
        self.settings.update(verify_commands=['true'], base_branch='main', merge_policy=self.policy)
        self.reconfigure(self.a)
        self.git('commit', '-q', '--allow-empty', '-m', 'base', cwd=self.root)
        self.git('push', '-q', self.bare, 'HEAD:refs/heads/main', cwd=self.root)
        self.main = self.head()
        self.shas = {}
        for number in (101, 102):
            self.git('checkout', '-q', '-b', f'issue-{number}-x', self.main, cwd=self.root)
            (self.root / f'{number}.txt').write_text('work\n')
            self.git('add', f'{number}.txt', cwd=self.root)
            self.git('commit', '-q', '-m', 'work', cwd=self.root)
            self.git('push', '-q', self.bare, f'issue-{number}-x', cwd=self.root)
            self.shas[number] = self.head()
        self.git('checkout', '-q', '--detach', self.main, cwd=self.root)
        self.board_has()

    def reconfigure(self, *machines):
        for machine in machines:
            # The gate fetches with the login of the person at this machine, not with the bot's. The empty
            # helper comes first: it drops those of the system, so no test reaches a real keychain.
            self.git('config', '--replace-all', 'credential.helper', '', cwd=machine.root)
            self.git('config', '--add', 'credential.helper', '!f() { echo username=oauth2; echo password=bot-token; }; f', cwd=machine.root)
            machine.board = self.config(machine.board.stem, machine.root, **{**self.settings, 'repo': {'path': str(machine.root)}})

    def board_has(self, **more):
        self.has(*(issue(number, f'Card {number}', labels=['status::review'], description=FREE) for number in (101, 102)),
                 changes=[self.change_for(number, **more) for number in (101, 102)])

    def change_for(self, number, **more):
        diff = self.git('diff', self.main, self.shas[number], cwd=self.root) + '\n'
        return change(number - 96, f'Change {number}', **{'sha': self.shas[number], 'source_branch': f'issue-{number}-x', 'description': f'Closes #{number}', 'diff': diff,
                                                         'files': [{'path': f'{number}.txt', 'additions': 1, 'deletions': 0}], **more})

    def claim(self, number=101, machine=None):
        machine = machine or self.a
        return machine.data('claim', 'take', number, '--run', new_id(), '--stage', 'review', '--column', 'Review')['config']

    def gate(self, config, *more, number=101, machine=None, head=None):
        machine = machine or self.a
        return machine.session.run('bash', GATE, '--config', config, '--pr', number - 96, '--expect-head', head or self.shas[number], '--lock-timeout', 0, *more)

    def lock_target(self, config, machine=None, number=101):
        """The merge lock, held by the session itself: what a gate that is under way looks like."""
        machine = machine or self.a
        return machine.forge('claim', 'merge', number - 96, '--head', self.shas[number], '--owner', machine.session.process.pid, config=config)

    def during(self, code):
        """What changes while the gate verifies. code sees the state of the GitLab as `state`."""
        script = self.temp / 'during.py'
        script.write_text(f'import json, subprocess\npath = {str(self.gitlab_file)!r}\nstate = json.load(open(path))\n{code}\njson.dump(state, open(path, "w"))\n')
        self.settings['verify_commands'] = [f'python3 "{script}"']
        self.reconfigure(self.a)

    def refuses(self, code, result, text='', held=('issue',), halted=False):
        self.assertExit(code, result, text)
        self.assertEqual((self.merges(), self.held(), self.a.halt.exists()), ([], list(held), halted))

    def merges(self):
        return [what for what, _ in self.written() if what.endswith('/merge')]

    def held(self):
        return sorted(ref.removeprefix(PREFIX).split('-')[0] for ref in self.refs() if ref.startswith(PREFIX))


class Merging(SharedGate):
    def test_both_locks_are_held_when_the_merge_is_sent_and_the_targets_is_given_back(self):
        seen = self.temp / 'seen'
        self.fault({'match': 'merge_requests/5/merge ', 'run': ['sh', '-c', f'git --git-dir "{self.bare}" log --no-walk --format=%B --glob=refs/heads/sb-lock/ > "{seen}"']})
        claimed = self.claim()
        self.calls()
        result = self.gate(claimed)
        self.assertExit(0, result)
        self.assertEqual(len(self.merges()), 1)
        claims = {claim['kind']: claim for claim in map(json.loads, filter(None, seen.read_text().splitlines()))}
        self.assertEqual({name: claims['merge'][name] for name in ('target', 'iid', 'mr_iid', 'reviewed_head', 'issue_claim_id', 'stage')},
                         {'target': 'main', 'iid': 101, 'mr_iid': 5, 'reviewed_head': self.shas[101], 'issue_claim_id': claims['issue']['claim_id'], 'stage': 'merge'})
        self.assertEqual(self.held(), ['issue'])
        self.assertFalse((self.root / '.claude/super-board/inflight/merge.lock').exists())

    def test_another_merge_into_the_target_leaves_the_card_in_review(self):
        self.b = self.second()
        self.reconfigure(self.b)
        self.assertExit(0, self.lock_target(self.claim(102, self.b), self.b, 102))
        claimed = self.claim()
        before = self.issue(101)
        self.calls()
        result = self.gate(claimed)
        self.refuses(4, result, 'the card stays in Review', held=('issue', 'issue', 'merge'))
        self.assertEqual((json.loads(result.stdout)['state'], self.issue(101)), ('BUSY', before))
        self.a.data('claim', 'yield', '--column', 'Review', '--tests', 'all', '--next', 'merge', config=claimed)
        self.assertEqual((self.issue(101)['labels'], self.held()), (['status::review'], ['issue', 'merge']), 'the next wave of any machine takes it again')

    def test_an_old_lock_is_no_free_lock(self):
        self.b = self.second()
        self.reconfigure(self.b)
        self.assertExit(0, self.lock_target(self.claim(102, self.b), self.b, 102))
        self.b.stop()
        [(ref, oid)] = [row for row in self.refs().items() if row[0].startswith(MERGE)]
        claim = json.loads(self.git('--git-dir', self.bare, 'log', '-1', '--format=%B', oid))
        claim.update(created_at='2020-01-01T00:00:00Z', heartbeat_at='2020-01-01T00:00:00Z')
        before = self.git('--git-dir', self.bare, '-c', 'user.name=b', '-c', 'user.email=b@example.com', 'commit-tree', f'{oid}^{{tree}}', '-m', json.dumps(claim))
        self.git('--git-dir', self.bare, 'update-ref', ref, before)
        left = self.root / '.claude/super-board/inflight/merge.lock'
        left.mkdir(parents=True)
        (left / 'at').write_text('0\n')
        claimed = self.claim()
        self.calls()
        result = self.gate(claimed, '--lock-timeout', 1800, '--stale-after', 1)
        self.refuses(4, result, held=('issue', 'issue', 'merge'))
        self.assertRegex(result.stderr.strip().splitlines()[-1], r'stale.*worker \S+', 'the last line is what the wave reports')
        self.assertEqual((self.refs()[ref], (left / 'at').read_text()), (before, '0\n'))

    def test_another_target_is_another_lock(self):
        self.git('push', '-q', self.bare, f'{self.main}:refs/heads/staging', cwd=self.root)
        self.b = self.second()
        self.settings['base_branch'] = 'staging'
        self.reconfigure(self.b)
        self.update(6, 'changes', target_branch='staging')
        self.assertExit(0, self.lock_target(self.claim(102, self.b), self.b, 102))
        self.assertExit(0, self.gate(self.claim()))
        self.assertEqual(self.held(), ['issue', 'issue', 'merge'])

    def test_a_dry_run_locks_and_merges_nothing(self):
        claimed, before = self.claim(), self.changed()
        self.calls()
        self.refuses(0, self.gate(claimed, '--dry-run'), 'would squash-merge')
        self.assertEqual(self.changed(), before)


class Refusing(SharedGate):
    def test_nobody_merges_past_the_gate(self):
        claimed = self.claim()
        self.calls()
        result = self.a.forge('change', 'merge', 5, '--sha', self.shas[101], config=claimed)
        self.refuses(66, result, 'only super-board-merge-gate.sh merges')
        self.assertExit(0, self.lock_target(claimed))
        for sha in (self.shas[102], self.main):
            self.refuses(66, self.a.forge('change', 'merge', 5, '--sha', sha, config=claimed), held=('issue', 'merge'))
        self.assertExit(66, self.a.forge('change', 'merge', 6, '--sha', self.shas[102], config=claimed))
        self.refuses(66, self.lock_target(claimed, number=102), held=('issue', 'merge'))

    def test_the_gate_needs_the_claim(self):
        self.calls()
        self.refuses(66, self.gate(self.a.board), 'config of a claim', held=())

    def test_a_lock_lost_during_the_verification_stops_the_merge(self):
        for name, ref, left in (('the target', MERGE, ['issue']), ('the issue', PREFIX + 'issue-101', [])):
            with self.subTest(name):
                self.during(f'refs = subprocess.run(["git", "--git-dir", {str(self.bare)!r}, "for-each-ref", "--format=%(refname)", "{PREFIX.rstrip("/")}/"], capture_output=True, text=True).stdout.split()\n'
                            f'[subprocess.run(["git", "--git-dir", {str(self.bare)!r}, "update-ref", "-d", ref]) for ref in refs if ref.startswith("{ref}")]')
                claimed = self.claim()
                self.calls()
                result = self.gate(claimed)
                self.refuses(79, result, held=left)
                self.assertEqual(json.loads(result.stdout.splitlines()[-1])['state'], 'LOST')
                self.a.forge('claim', 'release', config=claimed)
                self.board_has()

    def test_what_changed_during_the_verification(self):
        push = f'subprocess.run(["git", "--git-dir", {str(self.bare)!r}, "update-ref", "refs/heads/main", {self.shas[102]!r}], check=True)'
        for name, code, text, change in (('the head', 6, 'head moved', 'state["changes"][0]["sha"] = "b" * 40'), ('the target branch moved', 4, 'moved during the verification', push),
                                         ('another target', 10, 'forge-refused: target', 'state["changes"][0]["target_branch"] = "staging"'),
                                         ('the pipeline', 10, 'forge-refused: pipeline_running', 'state["changes"][0].update(status="ci_still_running", pipeline="running")'),
                                         ('it was closed', 3, 'closed', 'state["changes"][0]["state"] = "closed"')):
            with self.subTest(name):
                self.board_has()
                self.during(change)
                claimed = self.claim()
                self.calls()
                self.refuses(code, self.gate(claimed), text)
                self.a.forge('claim', 'release', config=claimed)

    def test_a_pipeline_is_waited_for_before_the_target_is_locked(self):
        seen = self.temp / 'seen'
        (self.bin / 'sleep').write_text(f'#!/bin/sh\n[ "$1" = 30 ] || exec /bin/sleep "$1"\ngit --git-dir "{self.bare}" for-each-ref --format="%(refname)" refs/heads/sb-lock >> "{seen}"\n')
        (self.bin / 'sleep').chmod(0o755)
        self.board_has(status=['ci_still_running', 'ci_still_running', 'mergeable'])
        self.assertExit(0, self.gate(self.claim()))
        self.assertEqual(set(seen.read_text().split()), {PREFIX + 'issue-101'})


class Unknown(SharedGate):
    def test_a_lost_answer_keeps_both_locks_and_sends_no_second_merge(self):
        self.fault({'match': 'merge_requests/5/merge ', 'writes': True, 'down': True})
        claimed = self.claim()
        self.calls()
        self.assertExit(79, self.gate(claimed), 'is kept')
        self.assertEqual((len(self.merges()), self.held(), self.a.halt.exists()), (1, ['issue', 'merge'], True))
        self.a.halt.unlink()  # a person resumed the run without looking at the merge
        self.fault()
        for verb in (('claim', 'release'), ('claim', 'yield', '--column', 'Review', '--next', 'x')):
            result = self.a.forge(*verb, config=claimed)
            self.assertExit(79, result, 'merge lock')
            self.assertEqual(json.loads(result.stdout)['state'], 'UNKNOWN')
        self.assertExit(4, self.gate(claimed))
        self.assertEqual((self.written(), self.held(), self.a.halt.exists()), ([], ['issue', 'merge'], False))
        self.git('--git-dir', self.bare, 'update-ref', '-d', next(ref for ref in self.refs() if ref.startswith(MERGE)))  # what a recovery ends with
        self.a.data('claim', 'release', config=claimed)
        self.assertEqual(self.held(), [])

    def test_the_command_itself_keeps_the_target_of_a_merge_nobody_knows_the_end_of(self):
        claimed = self.claim()
        self.assertExit(0, self.lock_target(claimed))
        self.fault({'match': 'merge_requests/5/merge ', 'writes': True, 'down': True})
        merge = lambda: self.a.forge('change', 'merge', 5, '--sha', self.shas[101], config=claimed)
        self.assertExit(79, merge())
        self.a.halt.unlink()
        self.fault()
        for verb in (('claim', 'merge-end'), ('claim', 'release')):
            with self.subTest(verb):
                result = self.a.forge(*verb, config=claimed)
                self.assertExit(79, result, '!5 may have been merged')
                self.assertEqual((json.loads(result.stdout)['state'], self.held()), ('UNKNOWN', ['issue', 'merge']))
        self.update(5, 'changes', state='merged')
        self.assertExit(0, merge(), 'already merged')
        self.a.data('claim', 'merge-end', config=claimed)
        self.assertEqual(self.held(), ['issue'])

    def test_a_merge_with_a_known_end_gives_the_target_back(self):
        for name, fault, code in (('refused', {'status': 405}, 69), ('lost, but it landed', {'after': True, 'down': True}, 0), ('merged', None, 0)):
            with self.subTest(name):
                self.board_has()
                claimed = self.claim()
                self.assertExit(0, self.lock_target(claimed))
                self.fault(*([{'match': 'merge_requests/5/merge ', 'writes': True, **fault}] if fault else []))
                self.assertExit(code, self.a.forge('change', 'merge', 5, '--sha', self.shas[101], config=claimed))
                self.fault()
                self.assertEqual(self.a.data('claim', 'merge-end', config=claimed), {'state': 'RELEASED'})
                self.assertEqual(self.held(), ['issue'])
                self.a.data('claim', 'release', config=claimed)

    def test_a_lost_answer_of_a_merge_that_landed(self):
        self.fault({'match': 'merge_requests/5/merge ', 'writes': True, 'after': True, 'down': True})
        claimed = self.claim()
        self.calls()
        self.assertExit(0, self.gate(claimed), 'response was lost')
        self.assertEqual((len(self.merges()), self.held()), (1, ['issue']))

    def test_a_halt_before_the_merge_was_sent_keeps_no_target(self):
        self.during('state["changes"][0]["status"] = ["mergeable", "checking"]')
        claimed = self.claim()
        self.calls()
        self.refuses(79, self.gate(claimed), halted=True)


class Policy(SharedGate):
    policy = {}

    def test_a_person_decides_unless_the_config_says_auto(self):
        claimed = self.claim()
        self.calls()
        result = self.gate(claimed)
        self.refuses(7, result, 'human-gate: default')
        [request] = [line for line in result.stdout.splitlines() if line.startswith('approval-request: ')]
        self.a.data('claim', 'release', config=claimed)
        notes = [note(10, f'Reason tag: 🙋 needs you\n{request}', 'robot2'), note(20, 'done', 'ann')]
        notes = [{**entry, 'created_at': at, 'updated_at': at} for entry, at in zip(notes, ('2026-12-01T10:00:10.000Z', '2026-12-01T10:00:20.000Z'))]
        with self.subTest('an approval that ends during the verification'):
            self.board_has(notes=notes)
            self.during('state["changes"][0]["notes"].pop()')
            claimed = self.claim()
            self.calls()
            self.refuses(7, self.gate(claimed), 'approval changed')
            self.a.data('claim', 'release', config=claimed)
        self.board_has(notes=notes)
        self.settings['verify_commands'] = ['true']
        self.reconfigure(self.a)
        self.assertExit(0, self.gate(self.claim()))

    def test_no_migration_runs_by_itself(self):
        meta, diff = self.temp / 'meta.json', self.temp / 'diff'
        meta.write_text(json.dumps({'labels': [], 'files': [{'path': 'migrations/1.sql', 'additions': 1, 'deletions': 0}], 'additions': 1, 'deletions': 0, 'changedFiles': 1, 'body': ''}))
        diff.write_text('+create table a ();\n')
        for shared, run, needs in ((False, [{'env': 'staging', 'cmd': 'migrate it'}], []), (True, [], ['migrate it   # staging: several machines share this board, so no migration runs by itself'])):
            with self.subTest(shared=shared):
                config = self.config('policy', base_branch='staging', distributed={'enabled': shared}, merge_policy={'default': 'auto'},
                                     migrations={'globs': ['migrations/**'], 'allowed_envs': ['staging'], 'commands': {'staging': 'migrate it'}})
                plan = json.loads(self.run_cmd(sys.executable, ROOT / 'scripts/super-board-merge-policy.py', '--config', config, '--meta', meta, '--diff', diff, check=True).stdout)
                self.assertEqual((plan['human'], plan['run'], plan['needs_you']), ([], run, needs))


class Race(SharedGate):
    LOCKS, GATES = 50, 15

    def setUp(self):
        super().setUp()
        self.b = self.second()
        self.critical = self.temp / 'critical'
        self.settings['verify_commands'] = [f'echo in >> "{self.critical}"; sleep 0.3; echo out >> "{self.critical}"']
        self.reconfigure(self.a, self.b)
        self.sides = [(self.a, 101, self.claim()), (self.b, 102, self.claim(102, self.b))]

    def together(self, action):
        start = threading.Barrier(2)
        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(lambda side: (start.wait(), action(*side))[1], self.sides))

    def test_t12_one_of_two_reviewers_gets_the_target(self):
        for number in range(self.LOCKS):
            results = self.together(lambda machine, card, config: self.lock_target(config, machine, card))
            self.assertEqual(sorted(result.returncode for result in results), [0, 11], f'round {number}: {results}')
            [lost] = [result for result in results if result.returncode]
            self.assertEqual((json.loads(lost.stdout)['state'], self.held()), ('BUSY', ['issue', 'issue', 'merge']))
            for (machine, _, config), result in zip(self.sides, results):
                self.assertEqual(machine.data('claim', 'merge-end', config=config)['state'], 'ABSENT' if result.returncode else 'RELEASED')
        self.assertEqual(self.held(), ['issue', 'issue'])

    def test_t12_two_gates_never_verify_or_merge_at_once(self):
        merged = busy = 0
        for number in range(self.GATES):
            self.board_has()
            self.calls()
            codes = [result.returncode for result in self.together(lambda machine, card, config: self.gate(config, number=card, machine=machine))]
            self.assertTrue(set(codes) <= {0, 4} and 0 in codes, f'round {number}: {codes}')
            self.assertEqual((len(self.merges()), self.held()), (codes.count(0), ['issue', 'issue']))
            merged, busy = merged + codes.count(0), busy + codes.count(4)
        self.assertEqual(self.critical.read_text().split(), ['in', 'out'] * merged, 'the critical sections do not overlap')
        self.assertGreater(busy, 0, 'the gates met at least once')


if __name__ == '__main__':
    unittest.main()
