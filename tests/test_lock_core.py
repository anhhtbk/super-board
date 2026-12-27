#!/usr/bin/env python3
"""The distributed lock: names, payloads, compare-and-swap, journal, assert and release, against
a real bare remote. The supervisor's process is tested in test_lock_supervisor.py. T-numbers are
those of docs/gitlab-forge/distributed-plan.md."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from lock_case import PREFIX, PROJECT_ID, Barrier, LockCase, forge, lock, new_id  # noqa: E402

GONE = 'fatal: unable to access: Could not resolve host: gitlab.example.com\n'


class Names(LockCase):
    """T03 and T15: a lock is named by its project's issue or target, never by a caller's text."""

    def test_the_ref_of_each_kind(self):
        a = self.machine('a')
        self.assertEqual(a.issue(101).ref, 'refs/heads/sb-lock/v1/issue-101')
        self.assertEqual(a.target('staging').ref, PREFIX + 'merge-' + hashlib.sha256(b'refs/heads/staging').hexdigest())
        self.assertNotEqual(a.target('Staging').ref, a.target('staging').ref)
        self.assertEqual(a.target('phát-hành').ref, PREFIX + 'merge-' + hashlib.sha256('refs/heads/phát-hành'.encode()).hexdigest())

    def test_what_is_not_an_issue_or_a_target(self):
        a = self.machine('a')
        for number in (0, -1, True, 1.0, '1', None, '1:refs/heads/main', 10 ** 30):
            self.fails('INVALID', a.issue, number)
        for name in ('', '-x', 'a b', 'a..b', 'a:b', 'x\n', 'a~1', '*', '/a', 'a.lock', None, 'sb-lock/v1/issue-1', '\udcff', '@{-1}'):
            self.fails('INVALID', a.target, name)
        self.assertEqual(self.refs(), {})

    def test_no_caller_can_name_a_ref(self):
        a = self.machine('a')
        for name in ('refs/heads/main', PREFIX + 'issue-1', '+refs/heads/main', 'main', None):
            for call in (lambda: a.remote.push(name, None, 'a' * 40), lambda: a.remote.read(name)):
                with self.assertRaises(ValueError):
                    call()
        for kind, ident in (('issue', '1:refs/heads/main'), ('issue', '01'), ('merge', 'main'), ('probe', '../../main'), ('main', '1')):
            with self.assertRaises(ValueError):
                lock.Key(kind, ident)
        forged = a.issue(1)
        object.__setattr__(forged, 'ident', '1:refs/heads/main')
        with self.assertRaises(ValueError):
            a.remote.push(forged, None, 'a' * 40)
        for oid in ('HEAD', 'main', '+' + 'a' * 40, 'a' * 39, ''):
            with self.assertRaises(ValueError):
                a.remote.push(a.issue(1), None, oid)
            with self.assertRaises(ValueError):
                a.remote.push(a.issue(1), oid, 'a' * 40)
        self.assertEqual(self.changed(), [])

    def test_one_push_moves_one_ref_and_runs_no_hook(self):
        root = self.clone('a')
        self.git('-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-q', '--allow-empty', '-m', 'one', cwd=root)
        self.git('-c', 'user.name=t', '-c', 'user.email=t@example.com', 'tag', '-a', 'v1', '-m', 'v1', cwd=root)
        for name, value in (('push.followTags', 'true'), ('push.default', 'matching'), ('remote.origin.push', 'refs/heads/*:refs/heads/*'),
                            ('commit.gpgSign', 'true'), ('push.gpgSign', 'true'), ('push.pushOption', 'merge_request.create'), ('remote.origin.mirror', 'true'), ('gpg.program', '/usr/bin/false')):
            self.git('config', name, value, cwd=root)
        hook = root / '.git/hooks/pre-push'
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f'#!/bin/sh\ntouch "{self.temp}/hook-ran"\nexit 1\n')
        hook.chmod(0o755)
        a = self.machine('a', root)
        handle = self.take(a)
        self.assertEqual(list(self.refs()), [PREFIX + 'issue-101'])
        a.renew(handle)
        a.release(handle)
        self.assertEqual((self.refs(), self.changed(PREFIX + 'issue-101')), ({}, ['create', 'update', 'delete']))
        self.assertEqual(len(self.changed()), 3)
        self.assertFalse((self.temp / 'hook-ran').exists())


class Payloads(LockCase):
    def put(self, message, tree=None, name='issue-101'):
        """Somebody else's commit on a lock ref."""
        tree = tree or self.git('--git-dir', self.bare, 'hash-object', '-t', 'tree', '-w', '/dev/null')
        oid = self.git('--git-dir', self.bare, '-c', 'user.name=x', '-c', 'user.email=x@example.com', 'commit-tree', tree, '-m', message)
        self.git('--git-dir', self.bare, 'update-ref', PREFIX + name, oid)
        return oid

    def test_what_a_claim_says(self):
        a = self.machine('a')
        handle = self.take(a)
        oid = self.refs()[PREFIX + 'issue-101']
        shown = self.git('--git-dir', self.bare, 'cat-file', 'commit', oid)
        head, _, message = shown.partition('\n\n')
        said = json.loads(message)
        self.assertEqual({name: said[name] for name in ('v', 'kind', 'project_id', 'iid', 'bot_id', 'stage', 'seq')},
                         {'v': 1, 'kind': 'issue', 'project_id': PROJECT_ID, 'iid': 101, 'bot_id': 71, 'stage': 'build', 'seq': 0})
        self.assertEqual(set(said), {'v', 'kind', 'project_id', 'iid', 'worker_id', 'run_id', 'claim_id', 'bot_id', 'stage', 'seq', 'created_at', 'heartbeat_at'})
        self.assertNotIn('parent', head)
        self.assertNotIn('gpgsig', head)
        self.assertEqual(head.count('a <a@noreply.example.com>'), 2)
        self.assertEqual(self.git('--git-dir', self.bare, 'ls-tree', oid), '')
        a.renew(handle)
        later = self.refs()[PREFIX + 'issue-101']
        self.assertEqual(self.git('--git-dir', self.bare, 'rev-parse', f'{later}^'), oid)
        self.assertEqual(json.loads(self.git('--git-dir', self.bare, 'log', '-1', '--format=%B', later))['seq'], 1)

    def test_a_merge_claim_names_what_it_merges(self):
        a = self.machine('a')
        facts = {'iid': 101, 'mr_iid': 12, 'reviewed_head': 'a' * 40, 'issue_claim_id': new_id()}
        handle = a.acquire(a.target('staging'), run_id=new_id(), stage='merge', owner_pid=os.getpid(), **facts)
        said = self.enter(a, handle)
        self.assertEqual({name: said[name] for name in facts}, facts)
        self.assertEqual(said['target'], 'staging')
        for wrong in ({**facts, 'mr_iid': 0}, {**facts, 'reviewed_head': 'main'}, {**facts, 'issue_claim_id': 'x'}, {**facts, 'note': 'x'}, {'iid': 101}):
            self.fails('INVALID', a.acquire, a.target('main'), run_id=new_id(), stage='merge', owner_pid=os.getpid(), **wrong)

    def test_a_payload_that_is_not_one_is_never_taken_over(self):
        a, b = self.machine('a'), self.machine('b')
        self.take(a)
        good = self.enter(a, a.local()[0]['handle'])
        good.pop('oid')
        blob = self.git('--git-dir', self.bare, 'hash-object', '-w', '/dev/null')
        full = self.run_cmd('git', '--git-dir', self.bare, 'mktree', input=f'100644 blob {blob}\tx\n', check=True).stdout.strip()
        cases = ['not json', '[]', '{}', json.dumps({**good, 'iid': 102}), json.dumps({**good, 'project_id': 43}), json.dumps({**good, 'v': 2}),
                 json.dumps({**good, 'extra': 1}), json.dumps({**good, 'seq': True}), json.dumps({**good, 'stage': '$(touch x)'}),
                 json.dumps({**good, 'claim_id': 'mine'}), json.dumps({**good, 'heartbeat_at': 'now'}), json.dumps(good)[:-1] + ',"seq":0}',
                 json.dumps({**good, 'stage': 'x' * 5000})]
        for message in cases:
            oid = self.put(message)
            error = self.fails('UNKNOWN', self.take, b)
            self.assertIn('issue-101', str(error))
            self.assertEqual(self.refs(), {PREFIX + 'issue-101': oid}, message)
        self.put(json.dumps(good), tree=full)
        self.fails('UNKNOWN', self.take, b)
        self.assertEqual(b.local(), [])


class Settings(LockCase):
    def config(self, distributed=None, **more):
        config = {'forge': 'gitlab', 'max_workers': 2, 'notifications': {'bot_identity': 'robot'}, **more}
        return config if distributed is None else {**config, 'distributed': distributed}

    def test_off(self):
        for config in ({}, {'forge': 'github', 'max_workers': 0}, self.config({'enabled': False}), self.config({'enabled': False, 'protocol': 9})):
            self.assertFalse(lock.settings(forge, config).enabled)

    def test_on(self):
        found = lock.settings(forge, self.config({'enabled': True, 'protocol': 1}))
        self.assertEqual((found.enabled, found.heartbeat_seconds, found.stale_after_seconds), (True, 120, 600))
        found = lock.settings(forge, self.config({'enabled': True, 'protocol': 1, 'heartbeat_seconds': 30, 'stale_after_seconds': 90, 'auto_takeover': False}))
        self.assertEqual((found.heartbeat_seconds, found.stale_after_seconds), (30, 90))

    def test_refused(self):
        on = {'enabled': True, 'protocol': 1}
        for distributed, more, said in (
                ({**on, 'protocol': 2}, {}, 'protocol'), ({'enabled': True}, {}, 'protocol'), ({**on, 'auto_takeover': True}, {}, 'auto_takeover'),
                ({**on, 'heartbeat_seconds': 29}, {}, 'heartbeat_seconds'), ({**on, 'heartbeat_seconds': '120'}, {}, 'heartbeat_seconds'),
                ({**on, 'heartbeat_seconds': 200, 'stale_after_seconds': 599}, {}, 'stale_after_seconds'), ({'enabled': 'yes'}, {}, 'enabled'),
                ({**on, 'takeover': True}, {}, 'takeover'), ([], {}, 'distributed'), (on, {'forge': 'github'}, 'gitlab'), (on, {'max_workers': 0}, 'max_workers'),
                (on, {'max_workers': None}, 'max_workers'), (on, {'max_workers': True}, 'max_workers'), (on, {'max_workers': 1.5}, 'max_workers'),
                (on, {'notifications': {}}, 'bot')):
            self.assertIn(said, str(self.fails('INVALID', lock.settings, forge, self.config(distributed, **more))))

    def test_the_identity_of_a_machine(self):
        path = self.home / '.config/super-board/x.worker.json'
        self.fails('INVALID', lock.worker, forge, path)
        made = lock.make_worker(forge, path, bot='robot-a', name='Desk')
        self.assertEqual(lock.make_worker(forge, path, bot='robot-b'), made)
        self.assertEqual((lock.worker(forge, path), path.stat().st_mode & 0o777), (made, 0o600))
        self.assertRegex(made['worker_id'], lock.UUID)
        self.assertEqual((made['bot'], made['name']), ('robot-a', 'Desk'))
        for text in ('', '{}', '{"v":1,"worker_id":"desk","bot":"robot","name":""}'):
            path.write_text(text)
            self.fails('INVALID', lock.worker, forge, path)
            self.fails('INVALID', lock.make_worker, forge, path, bot='robot')


class Contention(LockCase):
    def test_t01_one_winner_in_each_of_100_rounds(self):
        rounds, workers = 100, []
        for name in ('a', 'b'):
            root = self.clone(name)
            workers.append(subprocess.Popen([sys.executable, Path(__file__).parent / 'fixtures/lock_worker.py', root, name], env=self.env,
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
        self.addCleanup(lambda: [(one.kill(), one.wait(), one.stdin.close(), one.stdout.close()) for one in workers])
        wins = [0, 0]
        for number in range(1, rounds + 1):
            # Nobody's push leaves before both machines have read that the ref is absent.
            gate = Barrier(2)
            self.faults({'on': 'push', 'meet': gate.port, 'times': 2})
            for one in workers:
                print(json.dumps({'acquire': 7}), file=one.stdin, flush=True)
            gate.gather()
            self.assertEqual(self.refs(), {})
            self.faults()
            gate.open()
            said = [json.loads(one.stdout.readline()) for one in workers]
            self.assertEqual(sorted(one['state'] for one in said), ['BUSY', 'OWNED'], said)
            winner = [one['state'] for one in said].index('OWNED')
            wins[winner] += 1
            self.assertEqual(self.refs(), {PREFIX + 'issue-7': said[winner]['oid']})
            self.assertEqual(said[1 - winner]['owner'], said[winner]['claim_id'])
            self.assertEqual(self.changed(), ['create', 'delete'] * (number - 1) + ['create'])
            print(json.dumps({'release': said[winner]['handle']}), file=workers[winner].stdin, flush=True)
            self.assertEqual(json.loads(workers[winner].stdout.readline())['state'], 'RELEASED')
        spawned = [len((self.temp / name / 'spawned').read_text().splitlines()) if (self.temp / name / 'spawned').exists() else 0 for name in ('a', 'b')]
        self.assertEqual((spawned, sum(wins), self.refs()), (wins, rounds, {}))

    def test_busy_says_who_and_changes_nothing(self):
        a, b = self.machine('a'), self.machine('b')
        mine = self.enter(a, self.take(a))
        error = self.fails('BUSY', self.take, b)
        self.assertEqual((error.data['claim']['claim_id'], error.data['stale']), (mine['claim_id'], False))
        self.assertEqual((self.changed(), b.local()), (['create'], []))
        self.take(b, 102)
        self.assertEqual(set(self.refs()), {PREFIX + 'issue-101', PREFIX + 'issue-102'})

    def test_the_same_machine_does_not_claim_twice(self):
        a = self.machine('a')
        handle = self.take(a)
        self.assertEqual(self.fails('BUSY', self.take, a).data['handle'], handle)
        self.assertEqual(self.changed(), ['create'])

    def test_a_lock_in_use_here_is_busy_at_once(self):
        a = self.machine('a')
        with a.owned(self.take(a)):
            self.assertIn('in use', str(self.fails('BUSY', self.take, a)))

    def test_off_means_no_claim(self):
        a = self.machine('a')
        a.settings.enabled = False
        self.assertIn('distributed', str(self.fails('INVALID', self.take, a)))
        self.assertEqual((self.changed(), a.local()), ([], []))

    def test_a_worktree_shares_the_claims_of_its_clone(self):
        root = self.clone('a')
        self.git('-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-q', '--allow-empty', '-m', 'one', cwd=root)
        self.git('worktree', 'add', '-q', self.temp / 'tree', cwd=root)
        self.assertEqual(lock.folder(forge, self.temp / 'tree'), lock.folder(forge, root))
        self.assertEqual(lock.folder(forge, root), root / '.git/super-board/locks')

    def test_t08_a_stale_lock_is_still_taken(self):
        old = lambda: datetime.now(timezone.utc) - timedelta(hours=9)
        early = lambda: datetime.now(timezone.utc) + timedelta(hours=9)
        a, b, c = self.machine('a', now=old), self.machine('b'), self.machine('c', now=early)
        self.take(a)
        self.assertTrue(self.fails('BUSY', self.take, b).data['stale'])
        self.take(c, 102)
        self.assertFalse(self.fails('BUSY', self.take, b, 102).data['stale'])
        self.assertEqual(self.changed(), ['create', 'create'])


class Holding(LockCase):
    """T05: renew, assert, mutation and release never overlap, and an old SHA opens nothing."""

    def test_release_waits_for_the_mutation(self):
        a = self.machine('a')
        handle = self.take(a)
        with a.owned(handle) as claim:
            self.assertEqual(claim['oid'], self.refs()[PREFIX + 'issue-101'])
            leaving = Thread(target=a.release, args=(handle,))
            leaving.start()
            leaving.join(1)
            self.assertTrue(leaving.is_alive())
            self.assertEqual(self.changed(), ['create'])
        leaving.join(30)
        self.assertEqual((self.refs(), self.changed()), ({}, ['create', 'delete']))
        self.fails('LOST', self.enter, a, handle)

    def test_release_waits_for_a_renewal_that_is_under_way(self):
        a = self.machine('a')
        handle = self.take(a)
        gate = Barrier(1)
        self.faults({'on': 'push', 'meet': gate.port, 'times': 1})
        renewing, leaving = Thread(target=a.renew, args=(handle,)), Thread(target=a.release, args=(handle,))
        renewing.start()
        gate.gather()
        self.assertEqual(self.journal(handle)['state'], 'PENDING')
        leaving.start()
        leaving.join(1)
        self.assertTrue(leaving.is_alive())
        gate.open()
        renewing.join(30)
        leaving.join(30)
        self.assertEqual((self.refs(), self.changed()), ({}, ['create', 'update', 'delete']))

    def test_a_failed_mutation_gives_the_lock_back(self):
        a = self.machine('a')
        handle = self.take(a)
        with self.assertRaises(ZeroDivisionError), a.owned(handle):
            1 / 0
        self.enter(a, handle)

    def test_an_old_sha_after_a_b_a(self):
        a, b = self.machine('a'), self.machine('b')
        key, first = a.issue(101), self.take(a)
        old = self.refs()[key.ref]
        a.release(first)
        b.release(self.take(b))
        second = self.take(a)
        now = self.refs()
        self.assertEqual(a.release(first)['state'], 'RELEASED')
        self.fails('LOST', self.enter, a, first)
        self.assertEqual(a.renew(first), 'RELEASED')
        late = a.remote.commit({**json.loads(Path(first).read_text())['claim'], 'seq': 1}, old)
        for new in (None, late):
            self.assertNotEqual(a.remote.push(key, old, new)[0], 'OK')
        self.assertEqual(self.refs(), now)
        self.enter(a, second)

    def test_the_stage_goes_out_with_the_next_heartbeat(self):
        a, b = self.machine('a'), self.machine('b')
        handle = self.take(a)
        a.set_stage(handle, 'qa')
        self.fails('INVALID', a.set_stage, handle, 'merge it')
        a.renew(handle)
        self.assertEqual(self.fails('BUSY', self.take, b).data['claim']['stage'], 'qa')

    def test_an_assert_needs_an_owned_journal_a_supervisor_and_the_remote(self):
        a = self.machine('a')
        handle = self.take(a)
        self.watchers[handle].let_go()
        self.assertIn('supervisor', str(self.fails('UNKNOWN', self.enter, a, handle)))
        self.watchers[handle].hold()
        self.enter(a, handle)
        for state in ('PENDING', 'UNKNOWN'):
            saved = self.journal(handle)
            Path(handle).write_text(json.dumps({**saved, 'state': state}))
            self.fails('UNKNOWN', self.enter, a, handle)
            Path(handle).write_text(json.dumps(saved))
        self.faults({'on': 'ls-remote', 'say': {'rc': 128, 'err': GONE}})
        self.fails('UNKNOWN', self.enter, a, handle)
        self.faults()
        self.enter(a, handle)
        self.git('--git-dir', self.bare, 'update-ref', '-d', PREFIX + 'issue-101')
        self.fails('LOST', self.enter, a, handle)
        self.assertEqual(self.journal(handle)['state'], 'LOST')
        self.fails('LOST', a.release, handle)

    def test_a_handle_is_a_journal_of_this_clone(self):
        a, b = self.machine('a'), self.machine('b')
        handle = Path(self.take(a))
        copy = handle.with_name('issue-102.' + handle.name.split('.', 1)[1])
        copy.write_text(handle.read_text())
        broken = handle.with_name(f'issue-103.{new_id()}.json')
        broken.write_text('{')
        for wrong in (self.temp / 'x.json', handle.with_name('none.json'), copy, broken, 'main', ''):
            self.fails('INVALID', self.enter, a, str(wrong))
            self.fails('INVALID', a.release, str(wrong))
        self.fails('INVALID', b.release, str(handle))
        self.assertEqual(self.changed(), ['create'])


class Journals(LockCase):
    def test_it_is_written_before_the_push(self):
        a = self.machine('a')
        key = a.issue(101)
        self.faults({'on': 'push', 'then': f'cp "$(ls {a.folder}/issue-101.*.json)" "{self.temp}/seen"'})

        def seen():
            return json.loads((self.temp / 'seen').read_text())
        handle = self.take(a)
        saved, first = seen(), self.refs()[key.ref]
        self.assertEqual({name: saved[name] for name in ('state', 'operation', 'expected', 'next', 'oid', 'pid')},
                         {'state': 'PENDING', 'operation': 'create', 'expected': None, 'next': first, 'oid': None, 'pid': os.getpid()})
        a.renew(handle)
        saved, second = seen(), self.refs()[key.ref]
        self.assertEqual([saved[name] for name in ('state', 'operation', 'expected', 'next', 'oid')], ['PENDING', 'renew', first, second, first])
        a.release(handle)
        self.assertEqual([seen()[name] for name in ('state', 'operation', 'expected', 'oid')], ['PENDING', 'delete', second, second])
        self.assertEqual((Path(handle).stat().st_mode & 0o777, a.folder.stat().st_mode & 0o777), (0o600, 0o700))
        self.assertEqual([path.name for path in a.folder.iterdir() if path.name.startswith('.')], [])

    def test_a_crash_between_push_and_answer(self):
        """The journal says PENDING and nobody finishes it: release compares with what it names."""
        a, b = self.machine('a'), self.machine('b')
        for landed in (True, False):
            handle = self.take(a)
            before = self.journal(handle)
            a.renew(handle)
            after = self.journal(handle)
            if not landed:
                self.git('--git-dir', self.bare, 'update-ref', PREFIX + 'issue-101', before['oid'])
            Path(handle).write_text(json.dumps({**before, 'state': 'PENDING', 'operation': 'renew', 'expected': before['oid'], 'next': after['oid']}))
            self.fails('UNKNOWN', self.enter, a, handle)
            self.assertEqual(a.release(handle)['state'], 'RELEASED')
            self.assertEqual(self.refs(), {})
            b.release(self.take(b))

    def test_closed_journals_do_not_pile_up(self):
        a = self.machine('a')
        for _ in range(4):
            handle = self.take(a)
            a.release(handle)
        # The last one stays: whoever still has its handle hears that it is over.
        self.assertEqual(len(list(a.folder.glob('issue-101.*.json'))), 2)

    def test_the_log(self):
        a, b = self.machine('a'), self.machine('b')
        handle = self.take(a)
        a.renew(handle)
        self.fails('BUSY', self.take, b)
        a.release(handle)
        rows = [json.loads(line) for line in (a.folder / 'log.jsonl').read_text().splitlines()]
        self.assertEqual([row['event'] for row in rows], ['OWNED', 'renewed', 'RELEASED'])
        for row in rows:
            self.assertLessEqual({'at', 'project_id', 'iid', 'worker_id', 'run_id', 'claim_id', 'kind', 'event', 'seq', 'oid', 'duration_ms', 'reason'}, set(row))
        self.assertEqual([json.loads(line)['event'] for line in (b.folder / 'log.jsonl').read_text().splitlines()], ['BUSY'])
        self.assertEqual((a.folder / 'log.jsonl').stat().st_mode & 0o777, 0o600)


class LostAnswers(LockCase):
    """T06"""

    def test_a_push_that_worked_and_lost_its_answer(self):
        a, b = self.machine('a'), self.machine('b')
        lost = {'on': 'push', 'lose': True, 'times': 1}
        self.faults(lost)
        handle = self.take(a)
        self.assertEqual(self.refs()[PREFIX + 'issue-101'], self.journal(handle)['oid'])
        self.faults(lost)
        self.assertEqual(a.renew(handle), 'OWNED')
        self.fails('BUSY', self.take, b)
        self.faults(lost)
        self.assertEqual(a.release(handle)['state'], 'RELEASED')
        self.assertEqual((self.changed(), self.refs()), (['create', 'update', 'delete'], {}))

    def test_a_push_that_never_left_is_sent_again_with_the_same_commit(self):
        a = self.machine('a')
        self.faults({'on': 'push', 'drop': True, 'times': 2}, {'on': 'commit-tree', 'say': {'rc': 1, 'err': 'a second commit'}, 'times': 0})
        handle = self.take(a)
        self.faults({'on': 'push', 'drop': True, 'times': 2})
        a.renew(handle)
        self.faults({'on': 'push', 'drop': True, 'times': 2})
        a.release(handle)
        self.assertEqual(self.changed(), ['create', 'update', 'delete'])

    def test_a_create_whose_outcome_nobody_knows(self):
        a, b = self.machine('a'), self.machine('b')
        # The first look says absent; after the push the network is gone.
        self.faults({'on': 'push', 'lose': True, 'then': f'printf %s \'[{{"on":"ls-remote","drop":true}}]\' > "{self.plan}"', 'times': 1})
        error = self.fails('UNKNOWN', self.take, a)
        handle = error.data['handle']
        self.assertEqual(self.journal(handle)['state'], 'UNKNOWN')
        self.fails('UNKNOWN', self.enter, a, handle)
        self.fails('UNKNOWN', a.release, handle)
        self.faults()
        # It did arrive. Nobody else can have it, and only its own claim gives it back.
        self.fails('BUSY', self.take, b)
        self.assertEqual(self.fails('BUSY', self.take, a).data['handle'], handle)
        self.assertEqual(a.release(handle)['state'], 'RELEASED')
        b.release(self.take(b))

    def test_a_create_that_may_still_arrive(self):
        a = self.machine('a')
        self.faults({'on': 'push', 'drop': True})
        handle = self.fails('UNKNOWN', self.take, a).data['handle']
        self.faults()
        self.assertEqual(self.fails('UNKNOWN', self.take, a).data['handle'], handle)
        self.fails('UNKNOWN', a.release, handle)
        saved = self.journal(handle)
        Path(handle).write_text(json.dumps({**saved, 'pushed_at': '2026-01-01T00:00:00Z'}))
        self.assertEqual(a.release(handle)['state'], 'RELEASED')
        self.take(a)

    def test_a_renewal_without_network_goes_on_with_the_same_commit(self):
        a = self.machine('a')
        handle = self.take(a)
        self.faults({'on': 'push', 'drop': True}, {'on': 'ls-remote', 'drop': True})
        self.assertEqual(a.renew(handle), 'UNKNOWN')
        meant = self.journal(handle)['next']
        self.fails('UNKNOWN', self.enter, a, handle)
        self.faults()
        self.assertEqual(a.renew(handle), 'OWNED')
        self.assertEqual((self.refs()[PREFIX + 'issue-101'], self.journal(handle)['oid']), (meant, meant))
        self.enter(a, handle)

    def test_a_delete_that_lost_its_answer_before_somebody_else_claimed(self):
        a, b = self.machine('a'), self.machine('b')
        handle = self.take(a)
        self.faults({'on': 'push', 'lose': True, 'then': f'printf %s \'[{{"on":"ls-remote","drop":true}}]\' > "{self.plan}"', 'times': 1})
        self.fails('UNKNOWN', a.release, handle)
        self.assertEqual(self.journal(handle)['operation'], 'delete')
        self.faults()
        other = self.take(b)
        self.assertEqual(a.release(handle)['state'], 'RELEASED')
        self.enter(b, other)

    def test_a_renewal_lands_while_the_claim_is_given_back(self):
        """A supervisor was killed, but its push was still on the way."""
        a = self.machine('a')
        handle = self.take(a)
        before = self.journal(handle)
        a.renew(handle)
        late = self.journal(handle)['oid']
        self.git('--git-dir', self.bare, 'update-ref', PREFIX + 'issue-101', before['oid'])
        Path(handle).write_text(json.dumps({**before, 'state': 'PENDING', 'operation': 'renew', 'expected': before['oid'], 'next': late}))
        self.faults({'on': 'ls-remote', 'then': f'git --git-dir "{self.bare}" update-ref {PREFIX}issue-101 {late}', 'times': 1})
        self.assertEqual(a.release(handle)['state'], 'RELEASED')
        self.assertEqual(self.refs(), {})


class Refusals(LockCase):
    """T07: whatever is not certain is not absent."""

    def test_a_look_that_failed_is_not_an_absent_lock(self):
        a = self.machine('a')
        for say, state in (({'rc': 128, 'err': GONE}, 'UNKNOWN'), ({'rc': 0, 'out': 'hello\n'}, 'UNKNOWN'), ({'rc': 0, 'out': f'xyz\t{PREFIX}issue-101\n'}, 'UNKNOWN'),
                           ({'rc': 0, 'out': f'{"a" * 40}\t{PREFIX}issue-101\n' * 2}, 'UNKNOWN'), ({'rc': 1}, 'UNKNOWN'),
                           ({'rc': 128, 'err': 'fatal: Authentication failed for https://x\n'}, 'DENIED'),
                           ({'rc': 128, 'err': 'fatal: unable to access: The requested URL returned error: 403\n'}, 'DENIED')):
            self.faults({'on': 'ls-remote', 'say': say})
            self.fails(state, self.take, a)
        self.assertEqual((self.changed(), a.local()), ([], []))

    def test_a_longer_ref_with_the_same_end_is_another_ref(self):
        a = self.machine('a')
        self.faults({'on': 'ls-remote', 'say': {'out': f'{"a" * 40}\trefs/heads/x/{PREFIX}issue-101\n'}, 'times': 1})
        self.take(a)

    def test_a_silent_or_slow_git(self):
        a = self.machine('a')
        a.remote.timeout = 1
        gate = Barrier(9)
        self.addCleanup(gate.open)
        self.faults({'on': 'ls-remote', 'meet': gate.port})
        self.assertIn('no answer', str(self.fails('UNKNOWN', self.take, a)))

    def test_a_push_the_server_refuses(self):
        a = self.machine('a')
        hook = self.bare / 'hooks/pre-receive'
        hook.write_text('#!/bin/sh\necho "GitLab: You are not allowed to push code to this project." >&2\nexit 1\n')
        hook.chmod(0o755)
        self.assertIn('not allowed', str(self.fails('DENIED', self.take, a)))
        self.assertEqual((self.changed(), a.local()), ([], []))
        hook.unlink()
        handle = self.take(a)
        hook.write_text('#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        self.assertEqual(a.renew(handle), 'UNKNOWN')
        self.fails('DENIED', a.release, handle)
        self.assertEqual(self.changed(), ['create'])
        hook.unlink()
        self.assertEqual(a.release(handle)['state'], 'RELEASED')

    def test_a_hidden_ref(self):
        a = self.machine('a')
        self.git('--git-dir', self.bare, 'config', 'transfer.hideRefs', 'refs/heads/sb-lock')
        self.fails('DENIED', self.take, a)
        self.git('--git-dir', self.bare, 'config', '--unset', 'transfer.hideRefs')
        self.git('--git-dir', self.bare, 'config', 'uploadpack.hideRefs', 'refs/heads/sb-lock')
        self.fails('UNKNOWN', self.take, a, 102)

    def test_exit_0_proves_nothing(self):
        a = self.machine('a')
        self.faults({'on': 'push', 'say': {'rc': 0, 'out': 'Everything up-to-date\n'}})
        self.fails('UNKNOWN', self.take, a)
        self.assertEqual(self.changed(), [])

    def test_a_ref_that_moved_is_lost_and_left_alone(self):
        a, b = self.machine('a'), self.machine('b')
        for lose in (a.renew, a.release, lambda handle: self.enter(a, handle)):
            handle = self.take(a)
            self.git('--git-dir', self.bare, 'update-ref', '-d', PREFIX + 'issue-101')
            other = self.take(b)
            if lose == a.renew:
                self.assertEqual(a.renew(handle), 'LOST')
            else:
                self.fails('LOST', lose, handle)
            self.assertEqual(self.journal(handle)['state'], 'LOST')
            self.enter(b, other)
            b.release(other)

    def test_no_secret_reaches_a_message_a_journal_or_the_log(self):
        a = self.machine('a')
        a.remote.secrets = lambda: ('s3cr3t-value',)
        err = ('fatal: could not resolve https://oauth2:hunter2@gitlab.example.com/x.git\nAuthorization: Basic aHVudGVyMg==\n'
               'PRIVATE-TOKEN: hunter2\nglpat-hunter2AAAAAAAAAAAAA s3cr3t-value \x1b[31mred\n')
        self.faults({'on': 'push', 'say': {'rc': 128, 'err': err}})
        text = str(self.fails('UNKNOWN', self.take, a)) + ''.join(path.read_text() for path in a.folder.iterdir())
        for word in ('hunter2', 'aHVudGVyMg', 's3cr3t', '\x1b', '\\u001b'):
            self.assertNotIn(word, text)
        self.assertIn('could not resolve', text)


class Recovery(LockCase):
    """The compare-and-swap half of T09."""

    def test_t09_two_operators_one_swap(self):
        a, b, c = self.machine('a'), self.machine('b'), self.machine('c')
        key, old = a.issue(101), self.take(a)
        expected = self.refs()[key.ref]
        gate, results = Barrier(2), {}
        self.faults({'on': 'push', 'meet': gate.port, 'times': 2})

        def recover(name, locks):
            try:
                results[name] = locks.replace(key, expected, run_id=new_id(), owner_pid=os.getpid())
            except forge.ForgeError as error:
                results[name] = error
        both = [Thread(target=recover, args=pair) for pair in (('b', b), ('c', c))]
        for one in both:
            one.start()
        gate.gather()
        self.faults()
        gate.open()
        for one in both:
            one.join(60)
        won = [name for name, found in results.items() if isinstance(found, str)]
        self.assertEqual(len(won), 1, results)
        lost = results['c' if won == ['b'] else 'b']
        self.assertEqual((lost.data['state'], lost.code), ('BUSY', 11))
        self.assertEqual(self.changed(), ['create', 'update'])
        winner = {'b': b, 'c': c}[won[0]]
        self.assertEqual(self.enter(winner, results[won[0]])['stage'], 'recovery')
        # The machine that was given up wakes.
        self.fails('LOST', self.enter, a, old)
        self.fails('LOST', a.release, old)
        self.assertEqual(self.refs()[key.ref], self.journal(results[won[0]])['oid'])
        winner.release(results[won[0]])
        self.assertEqual(self.refs(), {})

    def test_another_oid_than_expected(self):
        a, b = self.machine('a'), self.machine('b')
        key, handle = a.issue(101), self.take(a)
        old = self.refs()[key.ref]
        a.renew(handle)
        self.fails('BUSY', b.replace, key, old, run_id=new_id(), owner_pid=os.getpid())
        self.fails('INVALID', b.replace, key, old[:12], run_id=new_id(), owner_pid=os.getpid())
        self.enter(a, handle)
        a.release(handle)
        self.fails('BUSY', b.replace, key, old, run_id=new_id(), owner_pid=os.getpid())
        self.assertEqual((self.refs(), b.local()), ({}, []))

    def test_not_while_it_is_supervised_here(self):
        a = self.machine('a')
        key, handle = a.issue(101), self.take(a)
        oid = self.refs()[key.ref]
        self.assertIn('stop', str(self.fails('BUSY', a.replace, key, oid, run_id=new_id(), owner_pid=os.getpid())))
        self.watchers[handle].let_go()
        a.replace(key, oid, run_id=new_id(), owner_pid=os.getpid())
        self.assertEqual(self.journal(handle)['state'], 'LOST')

    def test_a_payload_nobody_can_read_can_be_replaced(self):
        b = self.machine('b')
        tree = self.git('--git-dir', self.bare, 'hash-object', '-t', 'tree', '-w', '/dev/null')
        oid = self.git('--git-dir', self.bare, '-c', 'user.name=x', '-c', 'user.email=x@example.com', 'commit-tree', tree, '-m', 'hello')
        self.git('--git-dir', self.bare, 'update-ref', PREFIX + 'issue-101', oid)
        self.enter(b, b.replace(b.issue(101), oid, run_id=new_id(), owner_pid=os.getpid()))


class Looking(LockCase):
    def test_the_list(self):
        a, b = self.machine('a'), self.machine('b')
        self.assertEqual(a.list(), [])
        handle = self.take(a)
        b.acquire(b.target('main'), run_id=new_id(), stage='merge', owner_pid=os.getpid(), iid=102, mr_iid=3, reviewed_head='a' * 40, issue_claim_id=new_id())
        self.git('--git-dir', self.bare, 'update-ref', PREFIX + 'other', self.refs()[PREFIX + 'issue-101'])
        self.git('--git-dir', self.bare, 'update-ref', PREFIX + 'issue-9', self.refs()[PREFIX + 'issue-101'])
        rows = {row['name']: row for row in a.list()}
        self.assertEqual({name: row['state'] for name, row in rows.items()},
                         {'issue-101': 'OWNED', 'issue-9': 'UNKNOWN', 'other': 'UNKNOWN', b.target('main').name: 'BUSY'})
        self.assertEqual((rows['issue-101']['handle'], rows['issue-101']['stale'], rows['issue-101']['oid']), (handle, False, self.refs()[PREFIX + 'issue-101']))
        self.assertEqual(rows[b.target('main').name]['claim']['target'], 'main')
        self.assertEqual(rows['other']['claim'], None)
        self.assertEqual(a.inspect(a.issue(101)), rows['issue-101'])
        self.assertEqual(a.inspect(a.issue(102)), {'name': 'issue-102', 'state': 'ABSENT', 'oid': None, 'claim': None, 'stale': False, 'handle': None, 'reason': ''})
        self.faults({'on': 'ls-remote', 'drop': True})
        self.fails('UNKNOWN', a.list)
        self.fails('UNKNOWN', a.inspect, a.issue(101))
        self.assertEqual(len(self.changed()), 2)

    def test_the_probe(self):
        a = self.machine('a')
        done = a.probe()
        self.assertEqual((done['steps'], self.refs(), self.changed()), (['create', 'read', 'renew', 'delete'], {}, ['create', 'update', 'delete']))
        self.git('--git-dir', self.bare, 'config', 'receive.denyDeletes', 'true')
        error = self.fails('DENIED', a.probe)
        self.assertEqual(error.data['steps'], ['create', 'read', 'renew'])
        self.assertIn(error.data['name'], list(self.refs())[0])


if __name__ == '__main__':
    unittest.main()
