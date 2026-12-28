#!/usr/bin/env python3
"""A machine on a board that several machines share: what must be in order before it may claim a card,
and what a person does about the claim of a machine that died. Loaded by the forge CLI (board inspect,
lock recover) and by onboard's checks, never run by hand. The lock itself is super-board-forge-lock.py;
the claim, super-board-forge-claim.py.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
import uuid

HOOK = 'guard-shared-board.py'
GIT = (2, 31)  # rev-parse --path-format, and refspecs that leave something out
SKIP = '^refs/heads/sb-lock/*'


def enabled(config):
    """Do several machines share this board? The scripts that load no forge module ask the config the same way."""
    block = config.get('distributed')
    return isinstance(block, dict) and block.get('enabled') is True


def backend(config):
    """What in the config cannot hold a claim: (problem, fix), or None. Only lanes of the Claude workflow run under a claim."""
    worker, host = config.get('worker_backend') or 'workflow', config.get('host') or 'claude'
    if worker != 'workflow':
        return f'worker_backend {worker} cannot work on a board that several machines share', 'set worker_backend to "workflow"'
    if host != 'claude':
        return f'the host {host} cannot work on a board that several machines share', 'set host to "claude" and run the board from Claude Code'
    return None


def hook_trouble(folders):
    """Why the guard against raw pushes is not at work here, or ''. folders: the .claude folders that may hold it."""
    seen = []
    for folder in folders:
        for name in ('settings.json', 'settings.local.json'):
            try:
                found = json.loads((folder / name).read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            seen.append(found if isinstance(found, dict) else {})
    if any(found.get('disableAllHooks') is True for found in seen):
        return 'disableAllHooks is on in the settings of Claude Code'
    if not any((folder / 'hooks' / HOOK).is_file() for folder in folders):
        return 'it is not installed'
    wired = [hook.get('command', '') for found in seen for entry in (found.get('hooks') or {}).get('PreToolUse') or [] for hook in entry.get('hooks') or []]
    return '' if any(HOOK in command for command in wired) else '.claude/settings.json does not name it'


def local(adapter, report, bad):
    """What this clone and its config say. False when the rest cannot be looked at."""
    forge, board = adapter.forge, adapter.board
    git, repo = forge.git, board.repo()
    said = git('--version')
    found = re.search(r'(\d+)\.(\d+)', said)
    if not found or (int(found[1]), int(found[2])) < GIT:
        return bad('git', f'a shared board needs git {GIT[0]}.{GIT[1]} or newer, and this is {said or "none"}', 'update git')
    trouble = backend(board.config)
    if trouble:
        bad('backend', *trouble)
    trouble = hook_trouble([folder.parent for folder in adapter.state_folders()])
    if trouble:
        bad('hook', f'the guard {HOOK}, which stops writes that skip the claim, is not at work: {trouble}', 'run /super-board onboard, which installs the guard hooks and switches them on')
    if git('config', '--get', '--type=bool', 'remote.origin.mirror') == 'true':
        bad('mirror', 'origin is a mirror in this clone: a push would delete the locks of other machines', 'git config --unset remote.origin.mirror')
    if SKIP not in git('config', '--get-all', 'remote.origin.fetch').splitlines():
        report['advice'].append(f"a plain git fetch copies the lock branches of every machine into this clone. To leave them out: git config --add remote.origin.fetch '{SKIP}'")
    urls = git('remote', 'get-url', '--push', '--all', 'origin').splitlines()
    ours = f'{board.gitlab()["url"]}/{repo}.git'
    if len(urls) != 1 or not re.search(rf'[/:]{re.escape(repo)}(?:\.git)?/?$', urls[0], re.I):
        if len(urls) > 1:
            return bad('remote', f'origin has {len(urls)} push addresses, and a lock can only be in one place', 'keep one: git config --unset-all remote.origin.pushurl')
        return bad('remote', f'origin is not {repo}, the project of this board', f'git remote set-url origin {ours}')
    if not board.machine:
        bots = ', '.join(board.config['distributed'].get('bots') or []) or 'none yet'
        return bad('identity', 'this machine has no identity for this project yet',
                   f'signed in as yourself, a Maintainer: {adapter.verb("auth bot --as <bot>")}, where <bot> is the one of distributed.bots that only this machine uses (listed: {bots})')
    return True


def remote(adapter, bad):
    """What GitLab says about this machine's bot, the project and the locks that are there."""
    mine, listed = adapter.board.machine, adapter.board.config['distributed'].get('bots') or []
    if mine['bot'].lower() not in (bot.lower() for bot in listed):
        bad('bots', f'{mine["bot"]}, the bot of this machine, is not in distributed.bots, so the other machines do not trust its checkpoints', f'add {mine["bot"]} to distributed.bots on every machine')
    if adapter.look('mirrored'):
        bad('mirror', f'{adapter.board.repo()} is a pull mirror of another repository, and its updates can overwrite the locks', 'use the project that is mirrored, or turn off the pull mirror')
    _, _, number, name = adapter.look('lock_account')
    if adapter.look('robot', number) is False:
        return bad('bot', f"{name} is a person's account: that person could not approve what this machine builds, and may use it elsewhere at the same time", f'give this machine a bot of its own: delete {adapter.identity_file()}, then {adapter.verb("auth bot --as <bot>")}')
    others = sorted({row['name'] for row in adapter.locks().list() if row['claim'] and row['claim']['bot_id'] == number and row['claim']['worker_id'] != mine['worker_id']})
    if others:
        bad('bot', f'another machine holds {", ".join(others)} as {name}: two machines may not share a bot',
            f'give this machine another one: add it to distributed.bots, delete {adapter.identity_file()} and the token beside it here, then {adapter.verb("auth bot --as <bot>")}. '
            'If those locks are from an earlier identity of this machine, a person recovers them: super-board-forge.py lock recover')


# ── after a machine died ────────────────────────────────────────────────

class Recovery:
    """A person gives back one lock whose owner is gone. Age proves nothing, so the person says that the old
    machine has stopped; what can be seen of it being alive refuses. The old claim is replaced by one of ours in
    a single step, and only when it is still the one the person looked at."""

    def __init__(self, adapter, args):
        self.adapter, self.args, self.forge, self.board, self.owner = adapter, args, adapter.forge, adapter.board, adapter.owner
        if not self.board.machine:
            self.owner.refuse('this machine has no identity for this project yet: run /super-board onboard')
        adapter.need_bot()
        self.person = self.operator()
        self.locks = self.owner.locks
        self.key = self.locks.issue(args.issue) if args.issue is not None else self.locks.target(args.target)
        self.on = f'--issue {args.issue}' if args.issue is not None else f'--target {args.target}'
        self.attention = []

    def operator(self):
        """The person at the keyboard, by their own login."""
        self.adapter.act_as(user=True)
        try:
            name, level = self.adapter.read('me')
        finally:
            self.adapter.act_as(user=False)
        if name.lower() in (bot.lower() for bot in self.owner.bots()):
            self.owner.refuse(f'the login kept on this machine is {name}, a bot. A person recovers a lock: sign in as yourself')
        if level < 40:
            self.owner.refuse(f'only a Maintainer of {self.board.repo()} may recover a lock, and {name} is none')
        return name

    def run(self):
        row = self.found()
        claim, issue = row['claim'], self.key.kind == 'issue'
        seen = self.look_at_issue(claim) if issue else self.look_at_merge(claim)
        said = {'applied': False, 'name': self.key.name, 'oid': row['oid'], 'claim': claim, **seen, 'attention': self.attention}
        old = claim['worker_id']
        if not self.args.apply:
            again = f'lock recover {self.on} --expected-oid {row["oid"]} --reason <text> --old-worker-stopped {old} --apply'
            return {**said, 'next': f'When worker {old} is switched off or cut off from GitLab, and nothing it sent is still under way: {self.adapter.verb(again)}'}
        if self.args.old_worker_stopped != old:
            self.owner.refuse(f'--apply needs --old-worker-stopped {old}: your word that this worker is switched off or cut off, and that nothing it sent is still under way. Nothing was changed')
        return {**said, **self.apply(row, seen), 'applied': True}

    def found(self):
        """The lock as the person saw it, with nothing that says its owner lives."""
        locks, name = self.locks, self.key.name
        rows = {row['name']: row for row in locks.list()}
        row = rows.get(name)
        if not row or row['oid'] != self.args.expected_oid:
            locks.fail('BUSY', f'{name} is ' + (f'at {row["oid"]} now' if row else 'gone') + f', not at {self.args.expected_oid}: look again. Nothing was changed', name=name, oid=row and row['oid'])
        claim = row['claim']
        if not claim:
            locks.fail('UNKNOWN', f'{name} holds no claim this version can read: {row["reason"]}. It stays as it is', name=name, oid=row['oid'])
        here = next((mine for mine in locks.local() if mine['handle'] == row['handle']), None)
        if here:
            lives = self.lock.started(here['owner']['pid']) in ('', here['owner']['started'])
            for _ in range(0 if lives else 20):  # its supervisor sees within seconds that the owner has ended
                if not locks.supervised(row['handle']):
                    break
                time.sleep(0.5)
            if lives or locks.supervised(row['handle']):
                locks.fail('BUSY', f'{name} is held by a run on this machine that is still there (process {here["owner"]["pid"]}): stop that run', name=name, handle=row['handle'])
        elif not row['stale']:
            locks.fail('BUSY', f'{name} was renewed at {claim["heartbeat_at"]}, so worker {claim["worker_id"]} may well be alive. Stop it; '
                       f'this works {locks.settings.stale_after_seconds} s after its last heartbeat', name=name, claim=claim)
        for other in rows.values():
            theirs = other['claim'] or {}
            if other is not row and theirs.get('run_id') == claim['run_id'] and not other['stale']:
                locks.fail('BUSY', f'the run that holds {name} renewed {other["name"]} at {theirs["heartbeat_at"]}, so it is alive: stop it first', name=name, claim=claim)
            if self.key.kind == 'issue' and theirs.get('kind') == 'merge' and theirs['iid'] == claim['iid']:
                locks.fail('BUSY', f'#{claim["iid"]} was being merged into {theirs["target"]}. Recover that lock first: '
                           + self.adapter.verb(f'lock recover --target {theirs["target"]} --expected-oid {other["oid"]} --reason <text>'), name=name, claim=claim)
        return row

    @property
    def lock(self):
        return self.owner.lock

    # ── what GitLab says about the work ─────────────────────────────────
    def look_at_issue(self, claim):
        number, column = claim['iid'], self.args.column
        if column and column not in self.adapter.read('columns'):
            self.owner.refuse(f'this board has no column named {column}')
        now, holders = self.adapter.read('now', number), self.adapter.read('holders', number)
        listed = {bot.lower() for bot in self.owner.bots()}
        # A recovery that did not finish has the claim of its own machine: then every bot of the board is left over.
        old = sorted(name for bot, name in holders.items() if name.lower() in listed and (bot == claim['bot_id'] or claim['stage'] == 'recovery'))
        stay = sorted(set(now['assignees']) - set(old))
        change, checkpoint = self.asked(lambda: self.owner.change_of(number)), self.asked(lambda: self.owner.checkpoint(number))
        if change:
            change['merge_status'] = self.asked(lambda: (lambda found: 'mergeable' if found[0] else found[1])(self.adapter.read('mergeable', change['number'])))
        branch = (change or checkpoint or {}).get('branch')
        there = self.asked(lambda: self.adapter.git.remote_branches([branch])) if branch else None
        if checkpoint and branch and (there or {}).get(branch) != checkpoint['sha']:
            self.attention.append(f'{branch} is at {(there or {}).get(branch)}, not at {checkpoint["sha"]} as the checkpoint says: look at what was pushed after it')
        if not change and not checkpoint:
            self.attention.append('there is no open change and no checkpoint: what the old machine did not push is only there')
        merged = [one['number'] for one in self.asked(lambda: self.adapter.read('changes', 'merged', 100, False, f'issue-{number}-')) or []]
        if merged and now['column'] != 'Done' and column != 'Done':
            self.attention.append(f'{", ".join(f"!{one}" for one in merged)} of this issue is merged, and the card is in {now["column"]}: is it done? --column Done moves it')
        if stay:
            self.attention.append(f'{", ".join(stay)} stays assigned, so no machine takes the card before a person changes that')
        return {'issue': now, 'change': change, 'checkpoint': checkpoint, 'branch': branch and {'name': branch, 'sha': (there or {}).get(branch)}, 'remove': old,
                'plan': [f'put a recovery claim in the place of {self.args.expected_oid}, or stop when it changed', *([f'move the card to {column}'] if column else []),
                         f'take {", ".join(old)} off #{number}' if old else f'take nobody off #{number}: the bot of the old claim is not assigned',
                         f'leave a note on #{number}', 'give the lock back. Branches and changes stay as they are']}

    def look_at_merge(self, claim):
        if self.args.column:
            self.owner.refuse('--column is for the lock of an issue')
        number = claim['mr_iid']
        found = self.adapter.read('merge_result', number)
        if found['state'] == 'locked':
            self.locks.fail('BUSY', f'GitLab is merging !{number} right now: wait for it', name=self.key.name, claim=claim)
        if found['state'] == 'merged' and found['sha'] != claim['reviewed_head']:
            self.attention.append(f'!{number} was merged at {found["sha"]}, not at the reviewed {claim["reviewed_head"]}: look at {claim["target"]}')
        if found['state'] == 'merged':
            self.attention.append(f'!{number} is merged: when you recover #{claim["iid"]}, --column Done moves its card')
        return {'change': {'number': number, **found, 'reviewed_head': claim['reviewed_head']}, 'issue': {'number': claim['iid']},
                'plan': [f'put a recovery claim in the place of {self.args.expected_oid}, or stop when it changed', f'look at !{number} again',
                         f'give the lock of {claim["target"]} back. #{claim["iid"]} keeps its own lock: recover it afterwards']}

    def asked(self, look):
        """A look that must not end the recovery: what it cannot tell goes to the person."""
        try:
            return look()
        except self.forge.ForgeError as error:
            self.attention.append(str(error))
            return None

    # ── putting it right ────────────────────────────────────────────────
    def apply(self, row, seen):
        locks, old, began = self.locks, row['claim'], time.monotonic()
        facts = {name: old[name] for name in ('iid', 'mr_iid', 'reviewed_head', 'issue_claim_id')} if self.key.kind == 'merge' else {}
        handle = locks.replace(self.key, row['oid'], str(uuid.uuid4()), os.getpid(), **facts)
        locks.log('RECOVERED', old, began, row['oid'], f'{self.person}: {self.args.reason}')
        try:
            with self.owner.using(handle):
                if self.key.kind == 'issue':
                    self.settle(handle, old, seen)
                elif self.look_at_merge(old)['change'] != seen['change']:
                    self.owner.unverified(f'!{old["mr_iid"]} changed meanwhile')
            locks.release(handle)
        except self.forge.ForgeError as error:
            raise self.forge.ForgeError(error.code, f'{error}. {self.key.name} is under a recovery claim of this machine now; see it with '
                                        f'{self.adapter.verb("lock inspect " + self.on)}, then recover that one', error.data) from None
        return {'removed': seen['remove'], 'lock': 'RELEASED'} if self.key.kind == 'issue' else {'lock': 'RELEASED'}

    def settle(self, handle, old, seen):
        number, mine = old['iid'], self.locks.open(handle)[1]['claim']['claim_id']
        if self.args.column:
            self.owner.move(number, self.args.column)
        for bot in seen['remove']:
            if bot in self.adapter.assigned(number, bot, 'REMOVE')['assignees']:
                self.owner.unverified(f'{bot} is still assigned to #{number}')
        self.adapter.leave_note(number, f'[orchestrator] [report] ✅ recovered · {old["stage"]}\n'
                                f'Did: {self.person} gave back the lock of worker {old["worker_id"]}, which has stopped. Why: {" ".join(self.args.reason.split())}\n'
                                f'✅ Done: old claim {self.args.expected_oid}, last heartbeat {old["heartbeat_at"]}. Taken off: {", ".join(seen["remove"]) or "nobody"}. Recovery claim {mine}\n'
                                'Next: none')
        if not any(mine in note['body'] for note in self.adapter.read('evidence', 'issues', number)):
            self.owner.unverified(f'the note about the recovery is not on #{number}')
