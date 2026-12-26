#!/usr/bin/env python3
"""GitHub side of super-board-forge.py. Imported by it, never run on its own.

Every gh command here is the one its caller sent before it moved to the module, down
to the argument order; tests/ pins them. Required reads go through
super-board-github-read.py, which owns the three tries and the halt file.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

NOT_FOUND = re.compile(r'Could not resolve to an? (?:Issue|PullRequest|issue or pull request)', re.I)


class Adapter:
    def __init__(self, board, forge):
        self.board, self.forge = board, forge
        self.reader = forge.load('super-board-github-read.py')
        # The commands are fixed, so a malformed payload is GitHub's fault and halts (#32).
        os.environ['SB_GITHUB_READ_STRICT'] = '1'
        # A missing issue or change is an answer (exit 3), not an outage.
        permanent = self.reader.permanent_error

        def permanent_error(text):
            self.not_found(text)
            return permanent(text)
        self.reader.permanent_error = permanent_error

    def fail(self, code, message, data=None):
        raise self.forge.ForgeError(code, message, data)

    def not_found(self, text):
        if NOT_FOUND.search(text):
            self.fail(self.forge.NOT_FOUND, text.strip().splitlines()[0])

    def halted(self, error):
        self.fail(self.forge.HALTED, f'HALT: {error}. Saved at {self.reader.halt_path()}')

    def read(self, args, kind='json'):
        """One required read: (text, parsed value)."""
        if self.board.best_effort:
            return self.read_once(args, kind)
        try:
            return self.reader.read(args, kind)
        except self.reader.ReadHalted as error:
            self.halted(error)
        except ValueError as error:
            self.fail(self.forge.USAGE, str(error))

    def read_once(self, args, kind):
        try:
            result = subprocess.run(['gh', *args], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as error:
            self.fail(self.forge.REFUSED, f'gh could not run: {error}')
        text = result.stdout.decode('utf-8', 'replace')
        if result.returncode:
            message = result.stderr.decode('utf-8', 'replace').strip() or text.strip()
            self.not_found(message)
            self.fail(self.forge.REFUSED, message or f'gh exited {result.returncode}')
        try:
            return text, self.reader.validate(text, kind)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            self.fail(self.forge.REFUSED, f'gh returned incomplete data: {error}')

    # ── repo ────────────────────────────────────────────────────────────
    def repo_get(self, args):
        if not args.live and 'defaultBranchRef' not in args.fields:
            name = self.board.repo()
            return {'nameWithOwner': name, 'owner': {'login': name.split('/')[0]}}
        command = ['repo', 'view']
        if self.board.repo_override or not args.live:
            command.append(self.board.repo())
        command += ['--json', ','.join(args.fields)]
        # The two lookups scripts make on their own print a bare string.
        if args.fields == ['owner']:
            return {'owner': {'login': self.read([*command, '-q', '.owner.login'], 'scalar')[0].strip()}}
        if args.fields == ['nameWithOwner']:
            return {'nameWithOwner': self.read([*command, '--jq', '.nameWithOwner'], 'scalar')[0].strip()}
        return self.read(command, 'object')[1]

    # ── run ─────────────────────────────────────────────────────────────
    def run_check(self, args):
        try:
            self.reader.check_halt()
        except self.reader.ReadHalted as error:
            self.halted(error)

    def run_halt(self, args):
        try:
            self.reader.halt(args.reason, 1)
        except self.reader.ReadHalted as error:
            self.halted(error)

    def run_resume(self, args):
        command = [sys.executable, self.reader.__file__, '--resume']
        for flag in ('kind', 'meta'):
            if getattr(args, flag):
                command += ['--' + flag, getattr(args, flag)]
        if args.replacement:
            command += ['--', *args.replacement]
        code = subprocess.run(command).returncode
        if code:
            self.fail(code, '')

    def guard(self, script, *arguments):
        """Run a function of super-board-gh-guard.sh, which stays the quota code."""
        path = Path(self.reader.__file__).with_name('super-board-gh-guard.sh')
        return subprocess.run(['bash', '-c', f'. "$1" && shift && {script}', 'forge', str(path), *arguments],
                              stdout=subprocess.PIPE, text=True)

    def run_guard(self, args):
        if self.board.best_effort:
            return
        code = self.guard('sb_gh_guard_check "$1"', str(args.min)).returncode
        if code:
            self.fail(code, '')

    def run_quota(self, args):
        line = self.guard('sb_gh_guard_summary').stdout.strip()
        return line.replace('[gh-guard]', 'gh-quota-on-exit:', 1)
