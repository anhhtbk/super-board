#!/usr/bin/env python3
"""lock recover: a person puts right what a dead machine left behind (T09). Every claim here was made by a
real machine of the fixtures; only its age is set by hand, for a lock is stale after minutes."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from owner_case import FORGE, PREFIX, USERS, Machine, change, new_id  # noqa: E402
from test_shared_setup import SetupCase  # noqa: E402

OLD = '2026-01-01T00:00:00Z'


class RecoverCase(SetupCase):
    def setUp(self):
        super().setUp()
        self.person('ann')
        self.b = self.second()

    def person(self, name, **more):
        """Who glab is signed in as."""
        self.gitlab({**self.now(), 'users': {**USERS, **more}, 'tokens': {**self.now()['tokens'], '': {'user': name, 'scopes': ['api'], 'expires_at': '2099-01-01'}}})

    def bare_git(self, *args, **more):
        return subprocess.run(['git', '--git-dir', str(self.bare), '-c', 'user.name=x', '-c', 'user.email=x@example.com', *args],
                              capture_output=True, text=True, check=True, **more).stdout.strip()

    def oid(self, name='issue-101'):
        found = self.bare_git('for-each-ref', '--format=%(objectname)', PREFIX + name)
        return found or None

    def claimed(self, oid):
        return json.loads(self.bare_git('cat-file', 'commit', oid).partition('\n\n')[2])

    def age(self, machine, name='issue-101'):
        """The same claim with an old heartbeat, on the remote and in the journal of its machine."""
        before = self.oid(name)
        tree = self.bare_git('mktree', input='')
        after = self.bare_git('commit-tree', '-F', '-', tree, input=json.dumps({**self.claimed(before), 'created_at': OLD, 'heartbeat_at': OLD}))
        self.bare_git('update-ref', PREFIX + name, after, before)
        for path in (machine.root / '.git/super-board/locks').glob(f'{name}.*.json'):
            path.write_text(path.read_text().replace(before, after))
        return after

    def take(self, machine):
        return machine.data('claim', 'take', '101', '--run', new_id(), '--stage', 'build', '--column', 'Ready')['config']

    def dead(self, machine=None):
        """A machine that took #101 and died: the OID it left."""
        machine = machine or self.b
        self.config_of_dead = self.take(machine)
        machine.stop()
        self.calls()
        return self.age(machine)

    def recover(self, oid, *more, machine=None, on=('--issue', '101')):
        return (machine or self.a).forge('lock', 'recover', *on, '--expected-oid', oid, '--reason', 'the laptop fell into the sea', *more)

    def applied(self, oid, *more, **where):
        return self.recover(oid, '--apply', '--old-worker-stopped', self.claimed(oid)['worker_id'], *more, **where)

    def fine(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)


class Issue(RecoverCase):
    def test_a_dry_run_says_what_it_would_do_and_does_nothing(self):
        oid = self.dead()
        said = self.fine(self.recover(oid))
        self.assertEqual((said['applied'], said['oid'], said['claim']['worker_id']), (False, oid, self.claimed(oid)['worker_id']))
        self.assertEqual(said['issue'], {'state': 'OPEN', 'column': 'Ready', 'assignees': ['robot2']})
        self.assertIn('robot2', ' '.join(said['plan']))
        self.assertIn('--old-worker-stopped ' + self.claimed(oid)['worker_id'], said['next'])
        self.assertEqual((self.written(), self.oid()), ([], oid))

    def test_it_frees_the_issue_and_takes_only_the_old_bot_off(self):
        oid = self.dead()
        self.update(101, assignees=['ann', 'robot2'])
        said = self.fine(self.applied(oid))
        self.assertEqual((said['applied'], said['removed']), (True, ['robot2']))
        self.assertEqual((self.issue()['assignees'], self.oid()), (['ann'], None))
        note = self.issue()['notes'][-1]['body']
        for text in ('the laptop fell into the sea', 'ann', oid, self.claimed(oid)['worker_id']):
            self.assertIn(text, note)
        rows = [json.loads(line) for line in (self.a.root / '.git/super-board/locks/log.jsonl').read_text().splitlines()]
        row = next(row for row in rows if row['event'] == 'RECOVERED')
        self.assertEqual((row['oid'], row['worker_id']), (oid, self.claimed(oid)['worker_id']))
        self.assertIn('ann', row['reason'])

    def test_the_next_machine_can_take_the_issue(self):
        self.fine(self.applied(self.dead()))
        self.take(self.a)
        self.assertEqual(self.issue()['assignees'], ['robot'])

    def test_the_card_is_moved_when_the_person_says_where(self):
        oid = self.dead()
        self.assertIn('Done', ' '.join(self.fine(self.recover(oid, '--column', 'Done'))['plan']))
        self.says(66, self.recover(oid, '--column', 'Nowhere'), 'Nowhere')
        self.fine(self.applied(oid, '--column', 'Blocked'))
        self.assertIn('status::blocked', self.issue()['labels'])

    def test_what_a_person_has_to_look_at_is_said(self):
        oid = self.dead()
        self.assertIn('no open change and no checkpoint', ' '.join(self.fine(self.recover(oid))['attention']))
        self.gitlab({**self.now(), 'changes': [change(41, 'Export', source_branch='issue-101-export', state='merged', sha='a' * 40)]})
        self.assertIn('!41 of this issue is merged', ' '.join(self.fine(self.recover(oid))['attention']))

    def test_a_recovery_that_broke_off_can_be_done_again(self):
        oid = self.dead()
        self.fault({'match': 'issueSetAssignees', 'status': 403, 'body': {'message': 'no'}})
        broken = self.applied(oid)
        self.says(69, broken, 'recovery claim', 'lock inspect --issue 101')
        self.fault()
        left = self.oid()
        self.assertNotIn(left, (None, oid))
        self.assertEqual(self.claimed(left)['stage'], 'recovery')
        self.fine(self.applied(left))
        self.assertEqual((self.issue()['assignees'], self.oid()), ([], None))


class Refused(RecoverCase):
    """Nothing is written and the lock stays."""

    def untouched(self, oid, code, result, *texts):
        self.says(code, result, *texts)
        self.assertEqual((self.written(), self.oid()), ([], oid))

    def test_a_worker_that_may_be_alive(self):
        self.take(self.b)
        self.calls()
        self.untouched(self.oid(), 11, self.applied(self.oid()), 'may well be alive', self.claimed(self.oid())['worker_id'])

    def test_a_run_of_this_machine_that_is_still_there(self):
        self.take(self.a)
        self.calls()
        oid = self.age(self.a)
        self.untouched(oid, 11, self.applied(oid), 'still there', 'stop that run')

    def test_a_lock_that_is_not_the_one_the_person_saw(self):
        oid = self.dead()
        self.untouched(oid, 11, self.recover('1' * 40, '--apply', '--old-worker-stopped', self.claimed(oid)['worker_id']), 'look again', oid)

    def test_a_person_who_did_not_say_that_the_machine_stopped(self):
        oid = self.dead()
        self.untouched(oid, 66, self.recover(oid, '--apply'), '--old-worker-stopped', self.claimed(oid)['worker_id'])
        self.untouched(oid, 66, self.recover(oid, '--apply', '--old-worker-stopped', new_id()), '--old-worker-stopped')

    def test_somebody_who_may_not(self):
        oid = self.dead()
        self.person('robot2')
        self.untouched(oid, 66, self.applied(oid), 'sign in to glab as yourself')
        self.person('eve', eve={'id': 9, 'bot': False, 'level': 30})
        self.untouched(oid, 66, self.applied(oid), 'Maintainer')

    def test_a_lane(self):
        config = self.take(self.a)
        self.calls()
        result = self.a.forge('lock', 'recover', '--issue', '101', '--expected-oid', self.oid(), '--reason', 'x', config=config)
        self.untouched(self.oid(), 66, result, 'config of the board')

    def test_a_short_oid(self):
        self.says(64, self.recover('abc123'))

    def test_a_board_that_is_not_shared(self):
        self.configure(distributed={'enabled': False})
        self.says(66, self.recover('1' * 40), 'shared board')


class TwoOperators(RecoverCase):
    """T09."""

    def test_one_of_two_operators_wins(self):
        other = Machine(self, 'c', self.clone('c-repo'), self.temp / 'home-c', 'two-token', 'robot2')
        self.git('remote', 'set-url', 'origin', self.git('remote', 'get-url', 'origin', cwd=self.b.root).strip(), cwd=other.root)
        oid = self.dead()
        for _ in range(5):
            self.bare_git('update-ref', PREFIX + 'issue-101', oid)
            with ThreadPoolExecutor() as pool:
                results = list(pool.map(lambda machine: self.applied(oid, machine=machine), (self.a, other)))
            self.assertEqual(sorted(result.returncode for result in results), [0, 11], [result.stderr for result in results])
            self.assertIsNone(self.oid())

    def test_the_old_machine_wakes_up(self):
        config = self.take(self.b)
        self.fine(self.applied(self.age(self.b)))
        self.take(self.a)
        now, self.b.board = self.oid(), config
        self.calls()
        self.says(79, self.b.forge('issue', 'comment', '101', '--body-file', self.text_file()), 'LOST')
        self.says(79, self.b.forge('claim', 'release'), 'LOST')
        self.assertEqual((self.written(), self.oid(), self.issue()['assignees']), ([], now, ['robot']))


class Merge(RecoverCase):
    """The lock of a target branch, left by a gate that was killed."""

    def setUp(self):
        super().setUp()
        self.gitlab({**self.now(), 'changes': [change(41, 'Export', source_branch='issue-101-export', closes=[101], sha='a' * 40)]})
        config = json.loads(Path(self.take(self.b)).read_text())
        script = ('import importlib.util as u,sys; s=u.spec_from_file_location("f", sys.argv[1]); m=u.module_from_spec(s); s.loader.exec_module(m); l=m.connect(sys.argv[2]).locks(); '
                  'l.acquire(l.target("main"), sys.argv[3], "merge", int(sys.argv[4]), iid=101, mr_iid=41, reviewed_head="a"*40, issue_claim_id=sys.argv[5])')
        self.run_cmd(sys.executable, '-c', script, FORGE, self.b.board, config['claim']['run_id'], str(self.b.session.process.pid), config['claim']['claim_id'],
                     env=self.b.env, cwd=self.b.root, check=True)
        self.merge = next(row['name'] for row in self.a.data('lock', 'list') if row['name'].startswith('merge-'))
        self.on = ('--target', 'main')

    def die(self):
        self.b.stop()
        self.calls()
        return self.age(self.b), self.age(self.b, self.merge)

    def test_the_target_comes_first_and_then_the_issue(self):
        issue, target = self.die()
        self.says(11, self.applied(issue), 'Recover that lock first', '--target main', target)
        said = self.fine(self.recover(target, on=self.on))
        self.assertEqual((said['change']['number'], said['change']['state'], said['issue']['number']), (41, 'opened', 101))
        self.assertEqual(self.fine(self.applied(target, on=self.on))['lock'], 'RELEASED')
        self.assertEqual((self.oid(self.merge), self.oid(), self.written()), (None, issue, []))
        self.fine(self.applied(issue))
        self.assertIsNone(self.oid())

    def test_what_happened_to_the_change_is_said(self):
        _, target = self.die()
        self.update(41, 'changes', state='locked')
        self.says(11, self.applied(target, on=self.on), 'merging !41 right now')
        self.update(41, 'changes', state='merged', sha='b' * 40)
        said = ' '.join(self.fine(self.recover(target, on=self.on))['attention'])
        self.assertIn('not at the reviewed ' + 'a' * 40, said)

    def test_a_run_that_still_renews_the_issue_is_alive(self):
        target = self.age(self.b, self.merge)
        self.says(11, self.applied(target, on=self.on), 'issue-101', 'alive')
        self.assertEqual(self.oid(self.merge), target)


if __name__ == '__main__':
    unittest.main()
