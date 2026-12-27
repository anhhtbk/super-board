#!/usr/bin/env python3
"""The supervisor of a lock, a process of its own, and the lock verbs: a GitLab board, the bot's
login, real git over HTTP. The rules of the lock itself are tested in test_lock_core.py."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from fake_glab import world  # noqa: E402
from forge_case import GITLAB  # noqa: E402
from git_http_server import GitServer  # noqa: E402
from lock_case import PREFIX, LockCase, forge, lock, new_id  # noqa: E402

PROJECT, ISSUE = GITLAB['gitlab']['project'], PREFIX + 'issue-101'


class BoardCase(LockCase):
    def setUp(self):
        super().setUp()
        there = self.temp / 'srv' / f'{PROJECT}.git'
        there.parent.mkdir(parents=True)
        self.bare = self.bare.rename(there)
        self.git('config', '--file', self.bare / 'config', 'http.receivepack', 'true')
        self.server = GitServer(self.temp / 'srv', 'bot-token')
        self.addCleanup(self.server.close)
        self.gitlab(world(url=self.server.url, tokens={'bot-token': {'user': 'robot', 'scopes': ['api'], 'expires_at': '2099-01-01'}}))
        self.path = self.home / '.config/super-board' / (quote(f'{self.server.url.split("://")[1]}/{PROJECT}', safe='') + '.token')
        self.path.parent.mkdir(parents=True)
        self.path.write_text('bot-token\n')
        self.identity = self.path.with_suffix('.worker.json')
        self.board = self.config('lab', forge='gitlab', gitlab={'url': self.server.url, 'project': PROJECT}, notifications={'bot_identity': 'robot'}, max_workers=1)
        self.git('remote', 'set-url', 'origin', f'{self.server.url}/{PROJECT}.git', cwd=self.root)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)

    def locks(self, beat=1):
        """The board's locks with a heartbeat no config may ask for."""
        lock.make_worker(forge, self.identity, bot='robot')
        locks = forge.connect(self.board).locks()
        locks.settings = SimpleNamespace(enabled=True, heartbeat_seconds=beat, stale_after_seconds=3 * beat)
        self.addCleanup(lambda: [os.kill(row['supervisor'], signal.SIGKILL) for row in locks.local() if row['supervised']])
        return locks

    def other(self):
        """Another machine, straight at the remote."""
        locks = self.machine('b')
        locks.account['project_id'] = 16
        return locks

    def until(self, happened, what):
        ends = time.monotonic() + 60
        while not happened():
            self.assertLess(time.monotonic(), ends, f'never happened: {what}')
            time.sleep(0.05)

    def supervisor(self, locks):
        return locks.local()[0]['supervisor']


class Supervised(BoardCase):
    def test_it_renews_by_itself_until_the_release(self):
        locks = self.locks()
        handle = self.take(locks)
        pid = self.supervisor(locks)
        self.assertNotEqual(os.getsid(pid), os.getsid(0))
        self.until(lambda: self.changed().count('update') >= 2, 'two heartbeats')
        claim = self.enter(locks, handle)
        self.assertGreaterEqual(claim['seq'], 2)
        self.assertEqual((claim['project_id'], claim['bot_id']), (16, 2))
        self.assertIn('robot <2-robot@users.noreply.127.0.0.1>', self.git('--git-dir', self.bare, 'log', '-1', '--format=%an <%ae>', claim['oid']))
        locks.release(handle)
        self.assertEqual(self.refs(), {})
        self.until(lambda: lock.started(pid) is None, 'the end of the supervisor')
        self.assertEqual((self.changed()[-1], self.changed().count('create')), ('delete', 1))
        self.assertEqual(set(self.server.pushed), {'oauth2'})

    def test_t08_a_killed_supervisor_stops_the_worker_and_frees_nothing(self):
        locks, other = self.locks(), self.other()
        handle = self.take(locks)
        os.kill(self.supervisor(locks), signal.SIGKILL)
        self.until(lambda: not locks.supervised(handle), 'the death of the supervisor')
        error = self.fails('UNKNOWN', self.enter, locks, handle)
        self.assertNotIn('bot-token', str(error))
        other.settings.stale_after_seconds = 0
        other.now = lambda: lock.moment('2099-01-01T00:00:00Z')
        self.assertTrue(self.fails('BUSY', self.take, other).data['stale'])
        self.assertIn(ISSUE, self.refs())
        self.assertEqual(locks.release(handle)['state'], 'RELEASED')

    def test_the_owner_dies(self):
        for reused in (False, True):
            locks = self.locks()
            owner = subprocess.Popen(['cat'], stdin=subprocess.PIPE)
            self.addCleanup(owner.kill)
            handle = locks.acquire(locks.issue(101), run_id=new_id(), stage='build', owner_pid=owner.pid)
            if reused:  # the same number, another process
                with locks.mutex(locks.issue(101)):
                    saved = self.journal(handle)
                    saved['owner']['started'] = 'long ago'
                    lock.keep(handle, saved)
            else:
                owner.kill()
            self.until(lambda: not locks.supervised(handle), 'the end of the supervisor')
            owner.kill()
            owner.wait()
            owner.stdin.close()
            self.assertIn(ISSUE, self.refs())
            self.fails('UNKNOWN', self.enter, locks, handle)
            self.assertEqual(json.loads((locks.folder / 'log.jsonl').read_text().splitlines()[-1])['event'], 'owner gone')
            locks.release(handle)

    def test_no_network_and_back(self):
        locks = self.locks()
        handle = self.take(locks)
        self.faults({'on': 'push', 'drop': True}, {'on': 'ls-remote', 'drop': True})
        self.until(lambda: self.journal(handle)['state'] == 'UNKNOWN', 'a heartbeat without network')
        self.fails('UNKNOWN', self.enter, locks, handle)
        self.faults()
        self.until(lambda: self.journal(handle)['state'] == 'OWNED', 'the next heartbeat')
        self.enter(locks, handle)
        self.assertEqual(self.changed().count('create'), 1)

    def test_it_loses_the_lock_and_leaves(self):
        locks, other = self.locks(), self.other()
        handle = self.take(locks)
        self.git('--git-dir', self.bare, 'update-ref', '-d', ISSUE)
        theirs = self.take(other)
        self.until(lambda: self.journal(handle)['state'] == 'LOST' and not locks.supervised(handle), 'the loss')
        self.fails('LOST', self.enter, locks, handle)
        self.enter(other, theirs)

    def test_a_supervisor_that_cannot_start_gives_the_lock_back(self):
        locks = self.locks()
        locks.board = {**locks.board, 'gitlab': {**locks.board['gitlab'], 'project': 'group/other'}}
        self.assertIn('supervisor', str(self.fails('UNKNOWN', self.take, locks)))
        self.assertEqual((self.refs(), locks.local()), ({}, []))

    def test_t06_over_http(self):
        locks = self.locks(beat=600)
        for arrives in (True, False):
            self.server.arrives, self.server.lose = arrives, 1
            handle = self.take(locks)
            self.server.lose = 1
            self.assertEqual(locks.renew(handle), 'OWNED')
            self.server.lose = 1
            self.assertEqual(locks.release(handle)['state'], 'RELEASED')
        self.assertEqual(self.changed(), ['create', 'update', 'delete'] * 2)

    def test_t07_a_login_that_ends(self):
        locks = self.locks(beat=600)
        handle = self.take(locks)
        self.server.token = 'another'
        self.fails('DENIED', self.enter, locks, handle)
        self.fails('DENIED', self.take, locks, 102)
        self.assertEqual(locks.renew(handle), 'UNKNOWN')
        self.assertNotIn('bot-token', ''.join(path.read_text() for path in locks.folder.iterdir()))
        # A new token in the file is enough, for the supervisor too.
        self.path.write_text('another\n')
        self.assertEqual(locks.renew(handle), 'OWNED')
        locks.release(handle)


class Clocks(LockCase):
    """T08: what makes a supervisor renew, with clocks the test turns."""

    def beats(self, *steps):
        """The heartbeats after each (monotonic, wall) step, in seconds; one is due every 120."""
        a = self.machine('a', watch=False)
        handle, clock, seen = self.take(a), [1000.0, 5000.0], []
        steps = iter(steps)

        def sleep(_):
            seen.append(self.changed().count('update'))
            step = next(steps, None)
            if step is None:
                a.release(handle)
            for index, passed in enumerate(step or (0, 0)):
                clock[index] += passed
        supervisor = lock.Supervisor(a, handle, clock=lambda: clock[0], wall=lambda: clock[1], sleep=sleep)
        supervisor.hold()
        self.assertEqual(supervisor.run(), 'RELEASED')
        supervisor.let_go()
        return seen[1:]

    def test_by_the_monotonic_clock(self):
        self.assertEqual(self.beats((60, 60), (59, 59), (2, 2), (60, 60), (61, 61)), [0, 0, 1, 1, 2])

    def test_at_once_after_the_machine_slept_or_its_clock_was_set(self):
        self.assertEqual(self.beats((2, 2), (2, 9000), (2, 2), (2, -9000), (2, 2)), [0, 1, 1, 2, 2])


class Verbs(BoardCase):
    def test_looking(self):
        locks = self.locks(beat=600)
        self.assertEqual(self.data('lock', 'list', '--json'), [])
        self.assertEqual(self.data('lock', 'inspect', '--issue', '101')['state'], 'ABSENT')
        handle = self.take(locks)
        found = self.data('lock', 'inspect', '--config', self.board, '--issue', '101')
        self.assertEqual((found['state'], found['handle'], found['claim']['iid'], found['stale']), ('OWNED', handle, 101, False))
        self.assertEqual(self.data('lock', 'list'), [found])
        self.assertEqual(self.data('lock', 'inspect', '--target', 'staging')['name'], locks.target('staging').name)
        self.assertExit(66, self.forge('lock', 'inspect', '--target', 'a:b'), '"INVALID"')
        self.assertExit(64, self.forge('lock', 'inspect'))
        self.assertExit(64, self.forge('lock', 'inspect', '--issue', '1', '--target', 'main'))
        self.assertEqual(self.changed(), ['create'])
        locks.release(handle)

    def test_looking_needs_no_identity_of_this_machine(self):
        self.assertEqual(self.data('lock', 'list'), [])
        self.assertExit(66, self.forge('lock', 'probe', '--apply'), 'no identity')

    def test_a_look_that_fails_does_not_halt_a_run(self):
        self.server.token = 'another'
        result = self.forge('lock', 'list')
        self.assertExit(69, result)
        self.assertEqual(json.loads(result.stdout)['state'], 'DENIED')
        self.path.write_text('wrong\n')
        result = self.forge('lock', 'list')
        self.assertEqual(json.loads(result.stdout)['state'], 'DENIED')
        self.path.unlink()
        result = self.forge('lock', 'list')
        self.assertExit(66, result)
        self.assertEqual(json.loads(result.stdout)['state'], 'INVALID')
        self.assertFalse(self.halt.exists())

    def test_the_bot_must_be_the_one_of_this_machine(self):
        lock.make_worker(forge, self.identity, bot='robot-b')
        self.assertExit(66, self.forge('lock', 'probe', '--apply'), 'robot-b')
        self.assertEqual(self.changed(), [])

    def test_a_claim_is_signed_by_the_bot_of_this_machine(self):
        """The config is shared and names the first machine's bot."""
        lock.make_worker(forge, self.identity, bot='robot-b')
        state = world(url=self.server.url, tokens={'bot-token': {'user': 'robot-b', 'scopes': ['api'], 'expires_at': '2099-01-01'}})
        state['users']['robot-b'] = {'id': 7, 'bot': True, 'level': 30}
        self.gitlab(state)
        locks = self.locks(beat=600)
        handle = self.take(locks)
        locks.renew(handle)
        self.assertEqual(self.git('--git-dir', self.bare, 'log', '--format=%an <%ae>', ISSUE).splitlines(), ['robot-b <7-robot-b@users.noreply.127.0.0.1>'] * 2)
        self.assertEqual(self.enter(locks, handle)['bot_id'], 7)
        locks.release(handle)

    def test_the_probe_only_tells_without_apply(self):
        lock.make_worker(forge, self.identity, bot='robot')
        self.assertFalse(self.data('lock', 'probe')['applied'])
        self.assertEqual(self.changed(), [])
        self.assertEqual(self.data('lock', 'probe', '--apply')['steps'], ['create', 'read', 'renew', 'delete'])
        self.assertEqual((self.changed(), self.refs()), (['create', 'update', 'delete'], {}))

    def test_github_has_none(self):
        self.board.unlink()
        self.assertExit(66, self.forge('lock', 'list'), 'not available on GitHub')

    def test_no_lane_is_told_about_them(self):
        self.assertEqual([verb for verbs in forge.LANES.values() for verb in verbs if verb.startswith('lock')], [])


if __name__ == '__main__':
    unittest.main()
