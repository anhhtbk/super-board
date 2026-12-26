#!/usr/bin/env python3
"""The full list of gh commands each card and issue write sends, argument by argument.

fixtures/gh-pins/writes.json was recorded from the scripts before they moved to
super-board-forge.py. GitHub must not notice the move, so never edit it to make a
test pass (docs/gitlab-forge/contract.md §11)."""
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from forge_case import REMOTE, ROOT, ForgeCase  # noqa: E402

PINS = ROOT / 'tests/fixtures/gh-pins/writes.json'
SCRIPTS = ROOT / 'scripts'
RUN = SCRIPTS / 'super-board-run.sh'
BODY = '## Problem\nx\n## Context\nx\n## Fix\nx\n## Acceptance Criteria\n- [ ] x\n## Risk\nx\n'


def fields(*names):
    return {'match': ['field-list'], 'out': {'fields': [{'id': 'F', 'name': 'Status', 'options': [
        {'id': f'opt_{name}', 'name': name} for name in names]}]}}


def history(*nodes):
    return {'match': ['states:[OPEN,CLOSED]'], 'out': [{'data': {'repository': {'issues': {
        'totalCount': len(nodes), 'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': list(nodes)}}}}]}


PROJECT = {'match': ['project view 7', '--jq .id'], 'out': 'PVT\n'}
ADD = {'match': ['item-add'], 'out': 'item77\n'}
CREATE = {'match': ['issue create'], 'out': f'{REMOTE}/issues/77\n'}
QUIET = [{'match': [words]} for words in ('label create', 'item-edit', 'issue comment', 'issue edit')]
BOARDS = {'match': ['project list'], 'out': {'projects': [{'number': 3, 'title': 'Other'}, {'number': 7, 'title': 'super ultimate qa'}]}}


class WritePins(ForgeCase):
    maxDiff = None

    def setUp(self):
        super().setUp()
        self.run_cmd('git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-q', '--allow-empty', '-m', 'x', check=True)
        self.settings = dict(repo={'path': str(self.root), 'remote': REMOTE}, project={'owner': 'acme', 'number': 7, 'title': 'super ultimate qa'},
                             notifications={'bot_identity': 'robot'})
        self.cfg = self.config('board', **self.settings)
        self.body = self.temp / 'body.md'
        self.body.write_text(BODY)

    def assertPinned(self, name):
        # The composed body goes through a temp file whose name changes.
        calls = [[re.sub(r'.*/tmp\.\w+$', 'BODY', part) if isinstance(part, str) else part for part in call] for call in self.calls()]
        self.assertEqual(calls, json.loads(PINS.read_text(encoding='utf-8'))[name])

    def assertHalted(self, halted=True):
        self.assertEqual(self.halt.exists(), halted)

    # ── the QA filer ────────────────────────────────────────────────────
    def file_bug(self, *args, **env):
        return self.run_cmd(SCRIPTS / 'super-qa-file-bug.sh', '--title', 'Upload fails', '--body-file', self.body, *args,
                            env={**self.env, 'SUPER_QA_ALLOW_WEAK_BODY': '1', **env})

    def test_file_bug(self):
        self.rules({'match': ['repo view', 'nameWithOwner'], 'out': 'acme/app\n'}, {'match': ['repo view'], 'out': 'acme\n'},
                   BOARDS, history(), CREATE, ADD, PROJECT, fields('Bug', 'Ready'), *QUIET)
        result = self.file_bug('--area', 'imports', '--category', 'data')
        self.assertExit(0, result)
        self.assertEqual(result.stdout, '77\n')
        self.assertPinned('file-bug')

    def test_file_bug_with_everything_named_and_no_bug_column(self):
        self.rules(BOARDS, history(), CREATE, ADD, PROJECT, fields('Backlog', 'Ready'), *QUIET)
        result = self.file_bug(SUPER_QA_PROJECT_OWNER='acme', SUPER_QA_REPO='acme/app')
        self.assertExit(0, result, "filed the bug into 'Ready'")
        self.assertPinned('file-bug-named')

    def test_file_bug_seen_again(self):
        self.rules(BOARDS, history({'number': 3, 'state': 'OPEN', 'body': 'fp: a|b|c'}), *QUIET)
        result = self.file_bug('--fingerprint', 'a|b|c', '--iter', '2', SUPER_QA_PROJECT_OWNER='acme', SUPER_QA_REPO='acme/app')
        self.assertExit(0, result)
        self.assertEqual(result.stdout, '3\n')
        self.assertPinned('file-bug-again')

    def test_file_bug_without_a_column_is_71(self):
        self.rules(BOARDS, history(), CREATE, ADD, PROJECT, fields('Doing'), *QUIET)
        result = self.file_bug(SUPER_QA_PROJECT_OWNER='acme', SUPER_QA_REPO='acme/app')
        self.assertExit(71, result, 'manual move required')
        self.assertEqual(result.stdout, '77\n')
        self.assertHalted(False)
        self.assertPinned('file-bug-no-column')

    def test_file_bug_never_resends_an_unclear_write(self):
        lost = {'rc': 1, 'err': 'EOF'}
        for name, rules, printed in (
                ('create', [{'match': ['issue create'], **lost}], ''),
                ('add', [CREATE, {'match': ['item-add'], **lost}], '77\n'),
                ('move', [CREATE, ADD, PROJECT, fields('Bug'), {'match': ['item-edit'], **lost}], '77\n')):
            with self.subTest(name):
                self.halt.unlink(missing_ok=True)
                self.rules(BOARDS, history(), *rules, *QUIET)
                result = self.file_bug(SUPER_QA_PROJECT_OWNER='acme', SUPER_QA_REPO='acme/app')
                self.assertExit(79, result)
                self.assertEqual(result.stdout, printed)
                self.assertHalted()
                self.assertPinned(f'file-bug-lost-{name}')

    # ── the Reviewer's filer ────────────────────────────────────────────
    def file_refactor(self, *args):
        return self.run_cmd(SCRIPTS / 'super-review-file-refactor.sh', '--config', self.cfg, '--title', 'Two parsers',
                            '--body-file', self.body, '--fingerprint', 'parse|twice', *args)

    def test_file_refactor(self):
        self.rules(history(), CREATE, ADD, PROJECT, fields('Todo', 'Ready'), *QUIET)
        result = self.file_refactor('--area', 'parse', '--column', 'Backlog')
        self.assertExit(0, result, "filed #77 into 'Todo'")
        self.assertEqual(result.stdout, '77\n')
        self.assertPinned('file-refactor')

    def test_file_refactor_without_a_remote_or_a_column(self):
        self.cfg = self.config('board', project=self.settings['project'])
        self.rules({'match': ['repo view'], 'out': 'acme/app\n'}, history(), CREATE, ADD, PROJECT, fields('Doing'), *QUIET)
        result = self.file_refactor()
        self.assertExit(0, result, 'NO status')
        self.assertPinned('file-refactor-no-remote')

    def test_file_refactor_seen_again(self):
        self.rules(history({'number': 3, 'state': 'OPEN', 'body': 'x parse|twice x'}), *QUIET)
        result = self.file_refactor('--pr', '12')
        self.assertExit(0, result)
        self.assertEqual(result.stdout, '3\n')
        self.assertPinned('file-refactor-again')

    # ── super-collect ───────────────────────────────────────────────────
    def collect(self, *args):
        return self.run_cmd(ROOT / 'skills/super-collect/scripts/super-collect-file.sh', '--config', self.cfg, *args, '--yes',
                            env={**self.env, 'SUPER_BOARD_BIN': str(SCRIPTS), 'SB_COLLECT_STATE_DIR': str(self.temp / 'collect')})

    def finding(self):
        return self.collect('--type', 'feature', '--source', 'custom', '--title', 'T', '--body-file', self.body,
                            '--fingerprint', 'custom|a|b')

    def test_collect_adopt(self):
        def rules(*more, number=5):
            self.rules(*more, fields('Backlog', 'Ready'), {'match': [f'issue view {number}'], 'out': f'{REMOTE}/issues/{number}\n'},
                       {'match': ['item-list'], 'out': {'totalCount': 0, 'items': []}}, ADD, PROJECT, *QUIET)
        rules()
        result = self.collect('--type', 'feature', '--adopt', '5')
        self.assertExit(0, result)
        self.assertEqual(result.stdout, '5\n')
        self.assertPinned('collect-adopt')
        self.cfg = self.config('board', project=self.settings['project'])
        rules({'match': ['repo view'], 'out': 'acme/app\n'}, number=6)
        self.assertExit(0, self.collect('--type', 'feature', '--adopt', '6'))
        self.assertPinned('collect-adopt-no-remote')

    def test_collect_adopt_that_cannot_be_placed_is_71(self):
        self.rules(fields('Backlog'), {'match': ['issue view 5'], 'out': f'{REMOTE}/issues/5\n'},
                   {'match': ['item-list'], 'out': {'totalCount': 0, 'items': []}}, {'match': ['item-add'], 'rc': 1}, *QUIET)
        result = self.collect('--type', 'feature', '--adopt', '5')
        self.assertExit(71, result, 'not placed')
        self.assertEqual(result.stdout, '5\n')
        self.assertHalted(False)
        self.assertPinned('collect-adopt-71')

    def test_collect_files_a_finding(self):
        self.rules(fields('Backlog', 'Ready'), BOARDS, history(), CREATE, ADD, PROJECT, *QUIET)
        result = self.finding()
        self.assertExit(0, result)
        self.assertEqual(result.stdout, '77\n')
        self.assertPinned('collect-file')

    def test_collect_seen_again(self):
        seen = history({'number': 3, 'state': 'OPEN', 'body': 'custom|a|b'})
        self.rules(fields('Backlog'), seen, *QUIET)
        result = self.finding()
        self.assertExit(0, result)
        self.assertEqual(result.stdout, '3\n')
        self.assertPinned('collect-again')
        self.rules(fields('Backlog'), seen, {'match': ['issue comment'], 'rc': 1})
        self.body.write_text(BODY + 'more\n')
        self.assertExit(79, self.finding())
        self.assertHalted()
        self.assertPinned('collect-again-lost')

    # ── the runner ──────────────────────────────────────────────────────
    def runner(self, script):
        return self.run_cmd('bash', '-c', f'''SB_LIB_ONLY=1 . "{RUN}"
PROJECT_OWNER=acme; PROJECT_NUMBER=7; BOT_LOGIN=robot; INFLIGHT_DIR="{self.temp}/inflight"; mkdir -p "$INFLIGHT_DIR"
{script}''')

    def test_run_moves_closed_cards_and_reads_the_board_ids_once(self):
        self.rules({'match': ['issue view'], 'out': 'CLOSED\n'}, fields('Ready', 'Done'),
                   {'match': ['project view 7'], 'out': {'id': 'PVT', 'number': 7}}, *QUIET)
        cards = {'items': [{'id': f'item{n}', 'status': 'Review', 'content': {'type': 'Issue', 'number': n}} for n in (5, 6)]}
        self.assertExit(1, self.runner(f"PROJECT_ITEMS_JSON='{json.dumps(cards)}'; top_card_in_column Review"))
        self.assertPinned('run-closed')

    def test_run_leaves_a_card_when_the_column_is_missing(self):
        self.rules(fields('Ready'))
        self.assertExit(1, self.runner('set_card_status item5 Done'), 'not present on the board')
        self.assertPinned('run-no-column')

    def test_run_claims_without_reading_back(self):
        self.rules(*QUIET)
        self.assertExit(0, self.runner('try_claim_assignee 5'))
        self.assertPinned('run-claim')

    def test_run_returns_a_stranded_card(self):
        self.rules(fields('Ready', 'Done'), {'match': ['project view 7'], 'out': {'id': 'PVT', 'number': 7}}, *QUIET)
        cards = {'items': [{'id': 'item5', 'status': 'Building', 'content': {'type': 'Issue', 'number': 5}}]}
        self.assertExit(0, self.runner(f"git remote set-url origin \"$PWD\"; PROJECT_ITEMS_JSON='{json.dumps(cards)}'; reclaim_stranded_building"))
        self.assertPinned('run-stranded')

    def test_run_halts_on_an_unclear_release(self):
        self.rules({'match': ['issue edit'], 'rc': 1})
        self.assertExit(79, self.runner('printf "PID=\\nLANE=qa\\n" > "$INFLIGHT_DIR/7"; reap_finished_locks'))
        self.assertHalted()
        self.assertPinned('run-release-lost')

    # ── stop ────────────────────────────────────────────────────────────
    def test_stop_releases_while_halted(self):
        for name in ('pgrep', 'ps'):
            (self.bin / name).write_text('#!/bin/sh\nexit 1\n')
            (self.bin / name).chmod(0o755)
        self.halt.write_text('{"reason": "x"}')
        self.rules({'match': ['pr list'], 'out': '12\n'}, {'match': ['pr comment']}, *QUIET)
        lock = self.root / '.claude/super-board/inflight/5'
        lock.parent.mkdir(parents=True)
        lock.write_text('PID=\nLANE=qa\n')
        self.assertExit(0, self.run_cmd(SCRIPTS / 'super-board-stop.sh', 'board'), 'released assignee')
        self.assertFalse(lock.exists())
        calls = self.calls()
        for call in calls:
            call[:] = [re.sub(r'at \d{4}-\S+Z', 'at TIME', part) for part in call]
            call[:] = [re.sub(r'commit — .*', 'commit — COMMIT', part) for part in call]
        self.calls = lambda: calls
        self.assertPinned('stop')


if __name__ == '__main__':
    unittest.main()
