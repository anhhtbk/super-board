"""Shared setup for the lock tests: a bare remote that writes down every ref it changes, and
machines with a clone of their own. No network; HOME is temporary."""
import json
import os
from pathlib import Path
import shutil
import socket
import sys
from types import SimpleNamespace
from unittest import mock
import uuid

from forge_case import ROOT, ForgeCase

sys.path.insert(0, str(ROOT / 'scripts'))
sys.dont_write_bytecode = True
forge = __import__('importlib').import_module('super-board-forge')
lock = forge.load('super-board-forge-lock.py')
PREFIX = 'refs/heads/sb-lock/v1/'
PROJECT_ID = 42


def new_id():
    return str(uuid.uuid4())


class LockCase(ForgeCase):
    def setUp(self):
        super().setUp()
        self.plan = self.temp / 'faults.json'
        self.env['GIT_GATE'] = str(self.plan)
        real, shim = shutil.which('git'), self.bin / 'git'
        # Only what reaches the remote goes through the gate; the rest stays fast.
        shim.write_text(f'#!/bin/sh\nfor word in "$@"; do case "$word" in push|ls-remote|fetch|commit-tree) '
                        f'exec "{sys.executable}" "{ROOT}/tests/fixtures/git_gate.py" "{real}" "$@";; esac; done\nexec "{real}" "$@"\n')
        shim.chmod(0o755)
        patch = mock.patch.dict(os.environ, self.env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.bare = self.temp / 'remote.git'
        self.server_log = self.temp / 'server.log'
        self.git('init', '-q', '--bare', '-b', 'main', self.bare)
        hook = self.bare / 'hooks/post-receive'
        hook.write_text(f'#!/bin/sh\ncat >> "{self.server_log}"\n')
        hook.chmod(0o755)

    def git(self, *args, cwd=None):
        return self.run_cmd('git', *args, check=True, cwd=cwd or self.temp).stdout.strip()

    def clone(self, name):
        root = self.temp / name
        self.git('init', '-q', '-b', 'main', root)
        self.git('remote', 'add', 'origin', self.bare, cwd=root)
        return root

    def machine(self, name, root=None, bot_id=71, watch=True, **options):
        """The locks of one machine. watch: something stands in for the supervisor's process and
        holds what it holds; the tests that need the process itself use the bot's login."""
        root = root or self.clone(name)
        remote = lock.Remote(cwd=root / '.git', who=(name, f'{name}@noreply.example.com'), pace=0)
        locks = lock.Locks(forge, remote, root / '.git/super-board/locks',
                           account={'project_id': PROJECT_ID, 'bot_id': bot_id, 'worker_id': new_id()},
                           settings=SimpleNamespace(enabled=True, heartbeat_seconds=120, stale_after_seconds=600), **options)
        self.watchers = getattr(self, 'watchers', {})

        def hold(handle):
            self.watchers[handle] = lock.Supervisor(locks, handle)
            self.watchers[handle].hold()
        locks.watch = hold if watch else lambda handle: None
        return locks

    def take(self, locks, iid=101, **more):
        return locks.acquire(locks.issue(iid), run_id=new_id(), stage='build', owner_pid=os.getpid(), **more)

    def faults(self, *faults):
        self.plan.write_text(json.dumps(faults))

    def refs(self):
        """{name: OID} of everything on the remote."""
        rows = self.git('--git-dir', self.bare, 'for-each-ref', '--format=%(refname) %(objectname)').splitlines()
        return dict(row.split() for row in rows)

    def changed(self, ref=None):
        """What the remote did, in order: create, update or delete."""
        rows = [row.split() for row in self.server_log.read_text().splitlines()] if self.server_log.exists() else []
        return ['create' if not old.strip('0') else 'delete' if not new.strip('0') else 'update'
                for old, new, name in rows if ref in (None, name)]

    def journal(self, handle):
        return json.loads(Path(handle).read_text())

    def fails(self, state, action, *args, **options):
        """The error of a call that must fail in this way."""
        with self.assertRaises(forge.ForgeError) as caught:
            action(*args, **options)
        self.assertEqual((caught.exception.data or {}).get('state'), state, str(caught.exception))
        self.assertEqual(caught.exception.code, {'BUSY': 11, 'LOST': 79, 'UNKNOWN': 79, 'DENIED': 69, 'INVALID': 66}[state])
        return caught.exception

    def enter(self, locks, handle):
        with locks.owned(handle) as claim:
            return claim


class Barrier:
    """Everybody who comes to the port waits until `size` have come; whoever comes later walks through."""

    def __init__(self, size):
        self.size, self.waiting = size, []
        self.listener = socket.create_server(('127.0.0.1', 0))
        self.listener.settimeout(60)
        self.port = self.listener.getsockname()[1]

    def gather(self):
        while len(self.waiting) < self.size:
            self.waiting.append(self.listener.accept()[0])

    def open(self):
        for one in self.waiting:
            one.close()
        self.listener.close()
