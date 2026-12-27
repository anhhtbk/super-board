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


def attach(adapter):
    """Put the check in front of an adapter's writes, when its board is shared."""
    lock = adapter.forge.load('super-board-forge-lock.py')
    if lock.settings(adapter.forge, adapter.board.config).enabled:
        adapter.owner = Owner(adapter, lock)
        adapter.board.sending = adapter.owner.refuse_all


class Owner:
    def __init__(self, adapter, lock):
        self.adapter, self.board, self.forge, self.lock = adapter, adapter.board, adapter.forge, lock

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
