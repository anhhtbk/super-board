#!/usr/bin/env python3
"""Who may write, when several machines share a GitLab board: the claim verbs, and the check in front
of every write. The lock is super-board-forge-lock.py; the plan is docs/gitlab-forge/distributed-plan.md.
Imported by super-board-forge.py when the config turns distributed on, never run alone.

A claim is a lock, the bot as the assignee, and a config file: a copy of the board's config plus
claim {handle, iid, claim_id, run_id, board}, in <git common dir>/super-board/claims/. A lane gets
that file as its --config, and with it may write to that issue, its branch and its change. Any other
card is written under a lock of its own, taken for that one write. A merge needs a second lock, that of
the target branch: always taken after the issue's, and given back before it.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import json
import os
import re
import subprocess
import sys
from types import SimpleNamespace
import uuid


MARK = '<!-- super-board:checkpoint v1 -->'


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
        self.known, self.sent = None, False

    @staticmethod
    def issue_of(branch):
        """The issue a branch belongs to by its name, or None."""
        found = re.fullmatch(r'issue-([1-9]\d*)-.+|loop/issue-([1-9]\d*)', branch or '')
        return int(found[1] or found[2]) if found else None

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
        # The same verb reads a description and writes it.
        what = None if verb == 'change body' and args.body_file is None else self.forge.WRITES[verb]
        if what and what != 'operator' and self.board.config_file is None:
            self.refuse(f'{verb} needs --config with the config of a claim; several machines share this board, so none is picked for you. Nothing was sent')
        if self.board.config.get('claim') and (what == 'operator' or verb == 'claim take'):
            self.refuse(f'{verb} works on the board, not on one claim; give it the config of the board. Nothing was sent')
        if what in (None, 'claim'):
            yield
            return
        if what == 'operator':
            with self.using():
                yield
            return
        claim = self.claim()
        if claim:
            with self.locks.owned(claim['handle']):
                pass  # a verb that finds nothing to write tells its lane too that the claim is over
        number = None if what == 'new' else self.touches(verb, args)
        if claim and number in (None, claim['iid']):
            around = self.merging(claim, args) if verb == 'change merge' else self.using(claim['handle'])
        elif what == 'new':
            self.lock.worker(self.forge, self.adapter.identity_file())
            self.locks.account  # looks who this machine is, and that its login is that bot
            around = self.using()
        elif verb in ('change create', 'change push', 'change merge'):
            self.refuse(f'{verb} is for #{number} and needs the claim of that issue. Nothing was sent')
        else:
            seen = getattr(args, 'seen', None)
            if verb == 'card move' and not seen:
                self.refuse(f'#{number} is not claimed here, so card move needs --from <column>, where you saw it: another machine may have moved it since. Nothing was sent')
            around = self.visiting(number, claim, seen)
        with around:
            yield

    @contextmanager
    def visiting(self, number, claim, seen=None):
        """Write once to a card nobody here has claimed, under its own lock: one try, no wait, and given back at once.
        seen: the column the caller found it in; nothing is sent when it has left that one.
        When nobody knows what became of the write the lock stays, for a person to look at."""
        locks = self.locks
        stage = locks.open(claim['handle'])[1]['stage'] if claim else 'build'
        handle = locks.acquire(locks.issue(number), run_id=claim['run_id'] if claim else str(uuid.uuid4()), stage=stage, owner_pid=os.getpid())
        try:
            with self.using(handle):
                now = self.adapter.read('now', number)['column'] if seen else None
                if now != seen:
                    self.changed(f'#{number} is in {now or "no column"}, not in {seen}. Nothing was sent')
                yield
        except BaseException as problem:
            if self.board.unsettled or self.sent and getattr(problem, 'code', None) in (None, self.forge.HALTED):
                print(f'[forge] the lock of #{number} is kept: nobody knows what became of the write ({handle})', file=sys.stderr)
            else:
                locks.release(handle)
            raise
        try:
            locks.release(handle)
        except self.forge.ForgeError as problem:
            print(f'[forge] #{number} was written, but its lock is not given back: {problem}', file=sys.stderr)

    def touches(self, verb, args):
        """The issue a verb writes to. A change and a branch belong to the one their branch is named for."""
        what = self.forge.WRITES[verb]
        if what == 'issue':
            return args.number
        if what == 'change':
            number = self.adapter.read('tie', args.number)
            if number is None:
                self.refuse(f'!{args.number} is not a change of an issue: its branch is not issue-<N>-... of this project, or it is not linked to that issue. Nothing was sent')
            if verb == 'change body':
                self.linked(args.body_file, number)
            return number
        branches = args.branches if verb == 'change prune' else [getattr(args, 'head', None) or self.forge.git('symbolic-ref', '-q', '--short', 'HEAD', cwd=getattr(args, 'worktree', None))]
        numbers = {self.issue_of(re.sub(r'^(?:refs/)?heads/', '', branch)) for branch in branches}
        if len(numbers) > 1 or None in numbers:
            self.refuse(f'{", ".join(branches) or "a detached HEAD"}: not the branch of one issue, issue-<N>-... Nothing was sent')
        [number] = numbers
        if verb == 'change create':
            self.linked(args.body_file, number)
            if there := self.change_of(number):
                self.refuse(f'#{number} has !{there["number"]} already; work on that one. Nothing was sent')
        return number

    def linked(self, path, number):
        if number not in self.adapter.links(self.adapter.text_of(path)):
            self.refuse(f'the description has to name #{number}: Closes #{number}, or Refs #{number} for a part of it. Nothing was sent')

    def claim(self):
        """The claim of the config this command was given, or None. It has to be the one its lock was taken for."""
        claim = self.board.config.get('claim')
        if claim is None:
            return None
        try:
            taken = self.locks.open(claim['handle'])[1]['claim']
            if any(claim[name] != taken[name] for name in ('iid', 'claim_id', 'run_id')):
                raise KeyError('it names another claim than its lock')
        except (KeyError, TypeError) as error:
            self.refuse(f'the claim in {self.board.config_file} is not usable: {error}. Nothing was sent')
        return claim

    @contextmanager
    def using(self, *handles):
        """Check these locks, in this order, around every single write of the block."""
        @contextmanager
        def one_write():
            with ExitStack() as held:
                for handle in handles:
                    held.enter_context(self.locks.owned(handle))
                self.sent = True
                yield
        before, self.board.sending, self.sent = self.board.sending, one_write, False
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
        for old in self.claims().glob(f'issue-{args.number}.*.json'):
            old.unlink()  # the lock is ours now, so these claims are over
        path = self.claims() / f'issue-{args.number}.{claim["claim_id"]}.json'
        self.lock.keep(path, {**self.board.config, 'claim': {'handle': handle, 'iid': args.number, 'claim_id': claim['claim_id'], 'run_id': args.run,
                                                              'board': os.path.abspath(self.board.config_file)}})
        try:
            change, checkpoint = self.compare(args), self.checkpoint(args.number)
            if checkpoint:
                branch = checkpoint['branch']
                checkpoint['current'] = not change if branch is None else (self.adapter.git.remote_branches([branch]) or {}).get(branch) == checkpoint['sha']
        except self.forge.ForgeError:
            # Nothing was written yet.
            locks.release(handle)
            path.unlink()
            raise
        with self.using(handle):
            try:
                now = self.adapter.assigned(args.number, self.board.bot(), 'APPEND')
                if now != {'state': 'OPEN', 'column': args.column, 'assignees': [self.board.bot()]}:
                    self.changed(f'#{args.number} changed while it was assigned: {now["state"]} in {now["column"]}, assigned to {", ".join(now["assignees"]) or "nobody"}')
            except self.forge.ForgeError:
                if self.board.unsettled:  # the assign may still arrive, so the claim stays
                    raise
                self.leave(args.number)
                locks.release(handle)
                path.unlink()
                raise
        return {'iid': args.number, 'config': str(path), 'claim_id': claim['claim_id'], 'run_id': args.run, 'stage': args.stage, 'column': args.column, 'change': change, 'checkpoint': checkpoint}

    def mine(self):
        claim = self.claim()
        if claim is None:
            self.refuse('this needs --config with the config of a claim, as claim take printed it')
        return claim

    def claim_stage(self, args):
        self.locks.set_stage(self.mine()['handle'], args.stage)
        return {'stage': args.stage}

    # ── merging ─────────────────────────────────────────────────────────
    def merge_lock(self, claim):
        """(handle, journal) of the merge lock taken under this claim and not given back, or None."""
        for handle, saved in self.locks.journals():
            if saved['claim'].get('issue_claim_id') == claim['claim_id'] and saved['state'] != 'RELEASED':
                return handle, saved
        return None

    def claim_merge(self, args):
        """Lock the target branch of a change, for the merge gate. One try; the issue's lock is held already."""
        claim, locks = self.mine(), self.locks
        with locks.owned(claim['handle']):
            pass
        if self.touches('change merge', args) != claim['iid']:
            self.refuse(f'!{args.number} is not the change of #{claim["iid"]}. Nothing was locked')
        self.aims(args.number, self.board.config.get('base_branch') or 'main', args.head)
        handle = locks.acquire(locks.target(self.board.config.get('base_branch') or 'main'), run_id=claim['run_id'], stage='merge', owner_pid=args.owner,
                               iid=claim['iid'], mr_iid=args.number, reviewed_head=args.head, issue_claim_id=claim['claim_id'])
        try:
            locks.set_stage(claim['handle'], 'merge')
        except self.forge.ForgeError:
            locks.release(handle)  # nothing was merged under it
            raise
        taken = locks.open(handle)[1]['claim']
        return {name: taken[name] for name in ('target', 'mr_iid', 'reviewed_head', 'claim_id')}

    def claim_merge_end(self, args):
        claim = self.mine()
        held = self.merge_lock(claim)
        if held:
            if held[1].get('merging'):
                self.merge_settled(claim)
            self.locks.release(held[0])
            self.locks.set_stage(claim['handle'], 'review')
        return {'state': 'RELEASED' if held else 'ABSENT'}

    def merge_settled(self, claim):
        """The issue is given back after the target. One whose merge nobody knows the end of stays locked."""
        held = self.merge_lock(claim)
        if held and self.locks.inspect(self.locks.open(held[0])[0])['handle'] == held[0]:
            self.unverified(f'the merge lock of {held[1]["claim"]["target"]} is still held ({held[0]}): !{held[1]["claim"]["mr_iid"]} may have been merged')

    def aims(self, number, target, sha):
        """69 unless the change still goes into this branch, at this head."""
        change = self.adapter.read('aim', number)
        if change['target_branch'] != target:
            raise self.forge.ForgeError(self.forge.REFUSED, f'!{number} goes into {change["target_branch"]}, not into {target}', {'reason': 'not_ready', 'cause': 'target'})
        if change['sha'] != sha:
            raise self.forge.ForgeError(self.forge.REFUSED, f'the head is now {change["sha"]}', {'reason': 'head_moved'})

    @contextmanager
    def merging(self, claim, args):
        """Around change merge: the lock of the issue and that of the target are both ours when it is sent."""
        held = self.merge_lock(claim)
        taken = held[1]['claim'] if held else {}
        if (taken.get('mr_iid'), taken.get('reviewed_head')) != (args.number, args.sha):
            self.refuse(f'!{args.number} at {args.sha} has no merge lock: only super-board-merge-gate.sh merges. Nothing was sent')
        with self.locks.owned(held[0]):
            pass
        self.aims(args.number, taken['target'], args.sha)
        with self.using(claim['handle'], held[0]):
            one_write = self.board.sending

            @contextmanager
            def journaled():
                with one_write():
                    self.locks.note(held[0], merging=True)  # before it is sent: whatever ends this process, the target stays locked
                    yield
            self.board.sending = journaled
            try:
                yield
            except self.forge.ForgeError as problem:
                if not self.sent:  # the gate may give the merge lock back then
                    problem.data = {**(problem.data or {}), 'sent': False}
                elif problem.code != self.forge.HALTED or (problem.data or {}).get('state'):  # refused, by GitLab or by a lock
                    self.merge_known(held[0])
                raise
            self.merge_known(held[0])

    def merge_known(self, handle):
        with self.locks.mutex(self.locks.open(handle)[0]):
            self.locks.note(handle, merging=False)

    # ── what the next machine needs ─────────────────────────────────────
    def claim_checkpoint(self, args):
        claim = self.mine()
        with self.using(claim['handle']):
            return {'checkpoint': self.save_checkpoint(claim, args)}

    def save_checkpoint(self, claim, args):
        """One note, looked up again on GitLab: what is not read back is not saved."""
        locks, change = self.locks, self.change_of(claim['iid'])
        branch, sha = self.pushed(claim['iid'], change)
        saved = {'v': 1, 'iid': claim['iid'], 'claim_id': claim['claim_id'], 'run_id': claim['run_id'], 'worker_id': locks.account['worker_id'], 'branch': branch, 'sha': sha,
                 'change': change and change['number'], 'stage': locks.open(claim['handle'])[1]['stage'], 'tests': args.tests, 'next': args.next, 'at': locks.stamp()}
        self.adapter.leave_note(claim['iid'], f'{MARK}\n[orchestrator] [report] checkpoint · {saved["stage"]}: another machine can go on from here\n\n```json\n{json.dumps(saved, ensure_ascii=False)}\n```')
        if self.checkpoint(claim['iid']) != saved:
            self.unverified(f'the checkpoint of #{claim["iid"]} is not on GitLab as it was written')
        return saved

    def pushed(self, number, change):
        """The branch of an issue and the SHA the remote has for it. A commit that is only here is an error."""
        rows = [row.split() for row in self.forge.git('for-each-ref', '--format=%(refname:lstrip=2) %(objectname)', 'refs/heads/').splitlines()]
        here = {branch: sha for branch, sha in rows if self.issue_of(branch) == number}
        branches = sorted({*here, *([change['branch']] if change else [])})
        if not branches:
            return None, None
        there = self.adapter.git.remote_branches(branches)
        if there is None:
            raise self.forge.ForgeError(self.forge.REFUSED, 'the remote cannot be asked which branches it has')
        for branch, sha in here.items():
            if sha != there.get(branch) and (branch not in there or not self.contains(there[branch], sha)):
                raise self.forge.ForgeError(self.forge.REFUSED, f'{branch} is not pushed: {sha[:12]} is only on this machine')
        branch = change['branch'] if change else branches[0]
        if len(branches) > 1 and not change or branch not in there:
            self.refuse(f'#{number} has the branches {", ".join(branches)} and no change says which one counts')
        return branch, there[branch]

    def contains(self, new, old):
        return self.adapter.git.run('merge-base', '--is-ancestor', old, new).returncode == 0

    def checkpoint(self, number):
        """The newest checkpoint of an issue that one of our bots wrote and nobody edited, or None."""
        lock, words = self.lock, lambda value: isinstance(value, str)
        says = {**{name: lock.SAYS[name] for name in ('v', 'claim_id', 'run_id', 'worker_id', 'stage')}, 'iid': lambda value: value == number, 'tests': words, 'next': words, 'at': lock.moment,
                'branch': lambda value: value is None or self.issue_of(value) == number, 'sha': lambda value: value is None or lock.text(lock.OID)(value),
                'change': lambda value: value is None or lock.number(value)}
        for note in reversed(self.adapter.read('evidence', 'issues', number)):
            found = re.fullmatch(re.escape(MARK) + r'\n.*?```json\n(.*)\n```', note['body'].strip(), re.S)
            if found and note['user']['login'] in self.bots() and note['updated_at'] == note['created_at']:
                try:
                    saved = lock.strict(found[1])
                    if set(saved) == set(says) and all(good(saved[name]) for name, good in says.items()):
                        return saved
                except (ValueError, TypeError, AttributeError):
                    pass  # not one of ours, whoever wrote it
        return None

    def bots(self):
        """The bots of every machine on this board."""
        return {self.board.bot(), *self.board.config['distributed'].get('bots', [])}

    def claim_release(self, args):
        claim = self.mine()
        if self.locks.open(claim['handle'])[1]['state'] != 'RELEASED':
            self.merge_settled(claim)
            with self.using(claim['handle']):
                self.leave(claim['iid'])
        return self.locks.release(claim['handle'])

    def claim_yield(self, args):
        claim = self.mine()
        if self.locks.open(claim['handle'])[1]['state'] == 'RELEASED':
            return self.locks.release(claim['handle'])
        self.merge_settled(claim)
        if args.column not in self.adapter.read('columns'):
            self.refuse(f'this board has no column named {args.column}')
        with self.using(claim['handle']):
            checkpoint = self.save_checkpoint(claim, args)
            self.move(claim['iid'], args.column)
            self.leave(claim['iid'])
        return {**self.locks.release(claim['handle']), 'column': args.column, 'checkpoint': checkpoint}

    def move(self, number, column):
        """Move a card and look where it is: a doubt about it keeps the lock, and does not end the run."""
        before, self.board.best_effort = self.board.best_effort, True
        try:
            self.adapter.card_move(SimpleNamespace(number=number, columns=[column], id=None))
        except self.forge.ForgeError as problem:
            if (problem.data or {}).get('state'):
                raise
            print(f'[forge] moving #{number}: {problem}', file=sys.stderr)
        finally:
            self.board.best_effort = before
        now = self.adapter.read('now', number)['column']
        if now != column:
            self.unverified(f'#{number} is in {now}, not in {column}')

    def compare(self, args):
        """Is the issue still what the plan saw, and free? Its one open change, or None."""
        now = self.adapter.read('now', args.number)
        others = sorted(set(now['assignees']) - {self.board.bot()})
        if now['state'] != 'OPEN' or now['column'] != args.column:
            self.changed(f'#{args.number} is {now["state"]} in {now["column"]}, not open in {args.column}')
        if others:
            self.changed(f'#{args.number} is assigned to {", ".join(others)}')
        if args.column == 'Ready':
            waits = self.waits(args.number)
            if waits:
                self.changed(f'#{args.number} cannot start: {waits}')
        change = self.change_of(args.number)
        if args.head and args.head != (change or {}).get('sha'):
            self.changed(f'#{args.number} has ' + (f'!{change["number"]} at {change["sha"]}' if change else 'no open change') + f', not a change at {args.head}')
        return change

    def change_of(self, number):
        """The open change of an issue, or None. In doubt a person has to look."""
        found = self.adapter.read('tied', number)
        if len(found) > 1:
            self.refuse(f'#{number} has several open changes, {", ".join(f"!{change["number"]}" for change in found)}: a person has to close all but one', card=number)
        for change in found:
            if change.pop('issues').count(number) == 0:
                self.refuse(f'!{change["number"]} has a branch of #{number} but is not linked to it: a person has to look', card=number)
        return found[0] if found else None

    def leave(self, number):
        """Take this machine's bot off an issue, and nobody else."""
        bot = self.board.bot()
        if bot in self.adapter.read('now', number)['assignees'] and bot in self.adapter.assigned(number, bot, 'REMOVE')['assignees']:
            self.unverified(f'{bot} is still assigned to #{number}')

    def unverified(self, message):
        raise self.forge.ForgeError(self.forge.HALTED, f'{message}; the lock is kept', {'state': 'UNKNOWN', 'reason': message})

    def changed(self, message):
        raise self.forge.ForgeError(self.forge.CLAIM_LOST, message, {'state': 'CHANGED', 'reason': message})

    def waits(self, number):
        """What still blocks an issue, by the planner's own reading; '' when it can start."""
        script = os.path.join(os.path.dirname(os.path.abspath(self.forge.__file__)), 'super-board-deps.sh')
        done = subprocess.run(['bash', script, '--config', self.board.config_file, '--repo', self.board.repo(), '--issues', str(number)], capture_output=True, text=True)
        try:
            found = json.loads(done.stdout)[str(number)] if done.returncode == 0 else None
        except (ValueError, KeyError):
            found = None
        if not found:
            raise self.forge.ForgeError(self.forge.REFUSED, f'what #{number} waits for could not be read: {done.stderr.strip()[-300:]}')
        if found['runnable']:
            return ''
        return 'a person has to act first' if found['humanGated'] else found['why'] or ', '.join(f'#{blocker} is open' for blocker in found['openBlockers'])
