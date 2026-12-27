#!/usr/bin/env python3
"""A machine on a board that several machines share: what must be in order before it may claim a card.
Loaded by the forge CLI (board inspect) and by onboard's checks, never run by hand. It reads and
changes nothing. The lock itself is super-board-forge-lock.py; the claim, super-board-forge-claim.py.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

HOOK = 'guard-shared-board.py'
GIT = (2, 31)  # rev-parse --path-format, and refspecs that leave something out
SKIP = '^refs/heads/sb-lock/*'


def enabled(config):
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
