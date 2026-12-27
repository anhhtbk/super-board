#!/usr/bin/env python3
"""What every forge adapter does with git itself: push and delete the branches super-board
owns, and check the files behind an image URL. Imported by the adapters, never run alone.

The verbs refuse protected branches here, before anything is sent: the hook that guards
`git push` reads only commands an agent types.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

# What git and the servers say when a push did not go through. Anything else is unclear.
LOGIN = re.compile(r'authentication failed|could not read (?:username|password)|terminal prompts disabled|permission denied \(|'
                   r'host key verification failed|repository not found|does not appear to be a git repository|'
                   r'could not be found or you don.t have permission|certificate problem|certificate verification failed|'
                   r'HTTP 401|returned error: 401', re.I)
REFUSED = re.compile(r'\[rejected\]|\[remote rejected\]|non-fast-forward|protected branch|hook declined|'
                     r'permission to \S+ denied|not allowed to push|HTTP 403|returned error: 403|remote ref does not exist', re.I)
LOST = re.compile(r'hung up|RPC failed|disconnect|connection |could not (?:resolve|connect)|timed out|early EOF|unable to access', re.I)


class Git:
    def __init__(self, adapter):
        self.adapter, self.board, self.forge = adapter, adapter.board, adapter.forge

    # ── which branches are off limits ───────────────────────────────────
    def protected(self, cwd=None):
        """main, master, the default branch, and the base branch of every board."""
        git = self.forge.git
        default = git('symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD', cwd=cwd).removeprefix('origin/')
        if not default:
            line = re.match(r'ref: refs/heads/(\S+)', git(*self.adapter.git_login(cwd), 'ls-remote', '--symref', 'origin', 'HEAD', cwd=cwd))
            default = line[1] if line else ''
        common = git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=cwd)
        roots = {Path(git('rev-parse', '--show-toplevel', cwd=cwd) or '.'), Path(common or '.').parent}
        configs = [self.board.config, *(self.forge.read_config(path) for root in roots
                                        for path in (root / self.forge.STATE / 'configs').glob('*.json'))]
        return {'main', 'master', default, *(config.get('base_branch') for config in configs)} - {'', None}

    def refuse(self, message):
        self.adapter.fail(self.forge.USAGE, f'{message}; nothing was sent')

    def refuse_protected(self, branches, cwd=None):
        found = sorted(set(branches) & self.protected(cwd))
        if found:
            self.refuse(f'{", ".join(found)} is protected')
        if locks := [branch for branch in branches if branch.split('/')[0] == 'sb-lock']:
            self.refuse(f'{", ".join(locks)} is a lock, not a branch to work on')

    # ── sending ─────────────────────────────────────────────────────────
    def run(self, *args, cwd=None):
        env = {**os.environ, 'LC_ALL': 'C', 'GIT_TERMINAL_PROMPT': '0'}
        return subprocess.run(['git', *self.adapter.git_login(cwd), *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace')

    def send(self, *args, cwd=None):
        """Push once: None when it went through, else what git said when that is unclear."""
        with self.board.sending():
            result = self.run(*args, cwd=cwd)
        said = (result.stderr.strip() or result.stdout.strip() or f'git exited {result.returncode}')
        if result.returncode == 0:
            return None
        if LOGIN.search(said):
            self.adapter.fail(self.forge.CONFIG, f'git cannot log in to origin: {said}')
        # A local pre-push hook that says no leaves only git's last line.
        if REFUSED.search(said) or ('failed to push some refs' in said and not LOST.search(said)):
            self.adapter.fail(self.forge.REFUSED, said)
        return said

    def remote_branches(self, branches, cwd=None):
        """{branch: SHA} of those origin has, or None when it cannot be asked."""
        result = self.run('ls-remote', 'origin', *(f'refs/heads/{branch}' for branch in branches), cwd=cwd)
        if result.returncode:
            return None
        rows = (line.split('\t') for line in result.stdout.splitlines() if '\t' in line)
        return {ref.removeprefix('refs/heads/'): sha for sha, ref in rows}

    def unclear(self, said, reason):
        self.board.unsettled = True
        if self.board.best_effort:
            self.adapter.fail(self.forge.REFUSED, said)
        self.adapter.halt(f'{reason} ({said.splitlines()[-1]})')

    # ── verbs ───────────────────────────────────────────────────────────
    def push(self, cwd=None):
        git = self.forge.git
        branch = git('symbolic-ref', '-q', '--short', 'HEAD', cwd=cwd)
        if not branch:
            self.refuse('no branch is checked out here (detached HEAD)')
        self.refuse_protected([branch], cwd)
        self.adapter.check()
        head = git('rev-parse', 'HEAD', cwd=cwd)
        command = ['push'] if self.tracks_itself(branch, cwd) else ['push', '-u', 'origin', 'HEAD']
        for _ in range(1 if self.board.best_effort else 2):
            said = self.send(*command, cwd=cwd)
            # A lost answer is not a lost push: ask origin before sending it again.
            if said is None or (self.remote_branches([branch], cwd) or {}).get(branch) == head:
                return {'branch': branch, 'sha': head}
        self.unclear(said, f'Push outcome unknown for {branch}; compare it with origin before restarting')

    def tracks_itself(self, branch, cwd=None):
        """Would a bare `git push` send this branch, to its own name on origin, and nothing else?"""
        def where(name):
            return self.forge.git('rev-parse', '--abbrev-ref', f'{branch}@{{{name}}}', cwd=cwd)

        def setting(name):
            return self.forge.git('config', '--get-all', name, cwd=cwd)
        return (where('upstream') == where('push') == f'origin/{branch}'
                and setting('push.default') != 'matching' and not setting('remote.origin.push'))

    def prune(self, names):
        branches = [re.sub(r'^(?:refs/)?heads/', '', name) for name in names]
        if any(not branch or branch[0] in '-+' or ':' in branch for branch in branches):
            self.refuse('change prune takes plain branch names')
        self.refuse_protected(branches)
        self.adapter.check()
        said = self.send('push', 'origin', '--delete', *branches)
        if said is not None and self.remote_branches(branches) != {}:
            self.unclear(said, f'Delete outcome unknown for {", ".join(branches)}; compare with origin before restarting')
        return {'deleted': branches}

    def raw_urls(self, base, revision, paths):
        """One URL per path, pinned to a full SHA. Offline: the commit may not be pushed yet."""
        sha = self.forge.git('rev-parse', '--verify', '-q', f'{revision}^{{commit}}')
        if not sha:
            self.adapter.fail(self.forge.USAGE, f'{revision} is not a commit in this repo')
        missing = [path for path in paths if self.forge.git('cat-file', '-t', f'{sha}:{path}') != 'blob']
        if missing:
            self.adapter.fail(self.forge.USAGE, f'commit {sha[:12]} has no file {", ".join(missing)}')
        return '\n'.join(f'{base}/{sha}/{quote(path)}' for path in paths)
