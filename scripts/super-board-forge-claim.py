#!/usr/bin/env python3
"""Who may write, when several machines share a GitLab board: the claim verbs, and the check in front
of every write. The lock is super-board-forge-lock.py; the plan is docs/gitlab-forge/distributed-plan.md.
Imported by super-board-forge.py when the config turns distributed on, never run alone.

A claim is a lock, the bot as the assignee, and a config file: a copy of the board's config plus
claim {handle, iid, claim_id, run_id, board}, in <git common dir>/super-board/claims/. A lane gets
that file as its --config, and with it may write to that issue, its branch and its change. Any other
card is written under a lock of its own, taken for that one write.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
import subprocess


def session():
    """The Claude session this command runs in: the nearest process above it named claude. None without one."""
    def ps(what, pid):
        return subprocess.run(['ps', '-o', what, '-p', str(pid)], capture_output=True, text=True, errors='replace').stdout.strip()
    pid = os.getppid()
    while pid > 1:
        parent, _, name = ps('ppid=,comm=', pid).partition(' ')
        # Linux names the program file here, and that is a version number.
        if 'claude' in (os.path.basename(name.strip()), os.path.basename((ps('args=', pid).split() or [''])[0])):
            return pid
        pid = int(parent or 0)
    return None


def attach(adapter):
    """Put the check in front of an adapter's writes, when its board is shared."""
    lock = adapter.forge.load('super-board-forge-lock.py')
    if lock.settings(adapter.forge, adapter.board.config).enabled:
        identity = adapter.token_file().with_suffix('.worker.json')
        if identity.exists():
            adapter.board.machine = lock.worker(adapter.forge, identity)
        adapter.owner = Owner(adapter, lock)
        adapter.board.sending = adapter.owner.refuse_all


class Owner:
    def __init__(self, adapter, lock):
        self.adapter, self.board, self.forge, self.lock = adapter, adapter.board, adapter.forge, lock
        self.known = None

    @property
    def locks(self):
        self.known = self.known or self.adapter.locks()
        return self.known

    def refuse(self, message, **data):
        raise self.forge.ForgeError(self.forge.CONFIG, message, {'state': 'INVALID', 'reason': message, **data})

    def refuse_all(self):
        """For a write that did not come through a verb."""
        self.refuse('nothing says which claim this write belongs to; nothing was sent')

    @contextmanager
    def writing(self, verb, args):
        """Around one verb: find the claim its writes need, or stop before anything is sent."""
        what = self.forge.WRITES[verb]
        if what and what != 'operator' and self.board.config_file is None:
            self.refuse(f'{verb} needs --config with the config of a claim; several machines share this board, so none is picked for you. Nothing was sent')
        yield

    @contextmanager
    def using(self, handle):
        """Check this lock around every single write of the block."""
        before, self.board.sending = self.board.sending, lambda: self.locks.owned(handle)
        try:
            yield
        finally:
            self.board.sending = before

    # ── claiming ────────────────────────────────────────────────────────
    def claims(self):
        folder = self.locks.folder.parent / 'claims'
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        return folder

    def claim_take(self, args):
        """Lock the issue, look at it again, then assign it. Whatever is not as the plan saw it ends the claim."""
        owner = session()
        if not owner:
            self.refuse('no Claude session runs this command, so nobody would own the claim')
        locks = self.locks
        handle = locks.acquire(locks.issue(args.number), run_id=args.run, stage=args.stage, owner_pid=owner)
        claim = locks.open(handle)[1]['claim']
        path = self.claims() / f'issue-{args.number}.{claim["claim_id"]}.json'
        self.lock.keep(path, {**self.board.config, 'claim': {'handle': handle, 'iid': args.number, 'claim_id': claim['claim_id'], 'run_id': args.run,
                                                              'board': os.path.abspath(self.board.config_file)}})
        with self.using(handle):
            self.adapter.assigned(args.number, self.board.bot(), 'APPEND')
        return {'iid': args.number, 'config': str(path), 'claim_id': claim['claim_id'], 'run_id': args.run, 'stage': args.stage, 'column': args.column, 'change': None}
