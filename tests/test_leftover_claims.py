#!/usr/bin/env python3
"""Whose card is it, on a board of one machine: a person's name keeps a run off a card, and the bot's
name that a crashed run left does not. Offline: a fake gh and a fake glab answer the live board reads."""
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from fake_glab import issue, world  # noqa: E402
from forge_case import GITLAB, REMOTE, ROOT, ForgeCase  # noqa: E402

RUN = ROOT / 'scripts/super-board-run.sh'
PLAN = ROOT / 'scripts/super-board-wave-plan.sh'
CONTRACT = ROOT / 'skills/super-board/references/run-workflow.md'
BODY = '## Blocked by\n- None.\n'
COLUMNS = ('Ready', 'Building', 'QA', 'Review', 'Blocked', 'Done')
PAGE = {'pageInfo': {'hasNextPage': False, 'endCursor': None}}


class Claims(ForgeCase):
    def setUp(self):
        super().setUp()
        # The runner looks for processes on the whole machine and starts workers. Here it finds none and starts none.
        for name in ('pgrep', 'ps', 'pkill', 'killall', 'claude', 'sleep'):
            (self.bin / name).write_text(f'#!/bin/sh\necho {name} >> "{self.temp}/processes"\nexit 1\n')
            (self.bin / name).chmod(0o755)
        self.run_cmd('git', 'remote', 'set-url', 'origin', self.root, check=True)  # the branch lookup stays here
        self.settings = {'repo': {'path': str(self.root), 'remote': REMOTE}, 'base_branch': 'staging', 'verify_commands': ['make test']}

    def on_gitlab(self, *cards):
        """cards: number, column, who is assigned."""
        self.gitlab(world(issues=[issue(number, f'Card {number}', description=BODY, labels=[f'status::{column.lower()}'], assignees=list(who))
                                  for number, column, *who in cards]))
        self.cfg = self.config('board', **self.settings, **GITLAB)

    def on_github(self, *cards):
        nodes = [{'id': f'item{number}', 'fieldValueByName': {'name': column},
                  'content': {'__typename': 'Issue', 'number': number, 'title': f'Card {number}', 'url': f'{REMOTE}/issues/{number}',
                              'repository': {'nameWithOwner': 'acme/app'}, 'labels': {'nodes': []},
                              'assignees': {'nodes': [{'login': name} for name in who]}}} for number, column, *who in cards]
        self.rules({'match': ['totalCount pageInfo', 'assignees(first:'], 'out': [{'data': {'repositoryOwner': {'projectV2': {'items': {
                       'totalCount': len(nodes), **PAGE, 'nodes': nodes}}}}}]},
                   {'match': ['issue view'], 'out': 'OPEN\n'},
                   {'match': ['field-list'], 'out': {'fields': [{'id': 'F', 'name': 'Status', 'options': [
                       {'id': f'opt_{name}', 'name': name} for name in COLUMNS]}]}},
                   {'match': ['project view 7'], 'out': {'id': 'PVT', 'number': 7}},
                   *({'match': [words]} for words in ('item-edit', 'issue comment', 'issue edit')))
        self.cfg = self.config('board', **self.settings, project={'owner': 'acme', 'number': 7})

    def runner(self, script, *cards):
        """What the runner's own functions say about these cards: {forge: output}. The config may spell the login in another case."""
        said = {}
        for put in (self.on_github, self.on_gitlab):
            put(*cards)
            result = self.run_cmd('bash', '-c', f'''CONFIG_PATH="{self.cfg}"; SB_LIB_ONLY=1 . "{RUN}"
PROJECT_OWNER=acme; PROJECT_NUMBER=7; BOT_LOGIN=Robot; INFLIGHT_DIR="{self.temp}/inflight"; mkdir -p "$INFLIGHT_DIR"
fetch_project_items
{script}''')
            self.assertExit(0, result)
            said[put.__name__] = result.stdout
        return said


class Runner(Claims):
    """super-board-run.sh, the claude-p backend."""

    def picks(self, *cards):
        return self.runner('top_card_in_column Ready || true; echo "top=$TOP_ISSUE"', *cards)

    def test_a_card_of_a_person_is_passed_over(self):
        for forge, said in self.picks((1, 'Ready', 'ann'), (2, 'Ready')).items():
            with self.subTest(forge):
                self.assertEqual(said, 'top=2\n')

    def test_a_card_only_the_bot_is_on_was_stranded(self):
        cards = [(3, 'Building', 'robot'), (4, 'Building', 'robot'), (5, 'Building'), (6, 'Building', 'ann'), (7, 'Building', 'robot', 'ann')]
        for forge, said in self.runner('reclaim_stranded_building', *cards).items():
            with self.subTest(forge):
                self.assertEqual(re.findall(r'stranded #(\d+)', said), ['3', '4', '5'])
                # On GitLab the runner cannot move a card (it wants the field id of a GitHub board) and asks for a hand.
                self.assertEqual('drag it by hand' in said, forge == 'on_gitlab')

    def test_a_bot_that_a_crashed_run_left_does_not_hide_a_card(self):
        """Its lock file is gone, so reap_finished_locks has nothing to go by."""
        cards = [(1, 'Ready', 'robot'), (2, 'QA', 'robot'), (3, 'Review', 'robot'), (4, 'Blocked', 'robot'),
                 (5, 'Ready', 'ann'), (6, 'Blocked', 'ann'), (7, 'Done', 'robot'), (8, 'Ready', 'robot')]
        for forge, said in self.runner('echo PID=$$ > "$INFLIGHT_DIR/8"; release_leftover_claims', *cards).items():
            with self.subTest(forge):
                self.assertEqual(re.findall(r'took the bot off #(\d+)', said), ['1', '2', '3', '4'])
        # GitLab keeps state: only the assignee changed.
        now = {card['iid']: card for card in json.loads(self.gitlab_file.read_text())['issues']}
        self.assertEqual({number: card['assignees'] for number, card in now.items()},
                         {1: [], 2: [], 3: [], 4: [], 5: ['ann'], 6: ['ann'], 7: ['robot'], 8: ['robot']})
        self.assertEqual((now[4]['labels'], now[4]['notes']), (['status::blocked'], []))
        self.assertEqual(self.runner('release_leftover_claims; fetch_project_items; top_card_in_column Ready || true; echo "top=$TOP_ISSUE"',
                                     (1, 'Ready', 'robot'))['on_gitlab'].splitlines()[-1], 'top=1')

    def test_a_run_starts_with_the_sweep(self):
        """The whole script, on a board where nothing is left to dispatch."""
        self.settings.update(worker_backend='claude-p', notifications={'bot_identity': 'robot'})
        self.on_github((4, 'Blocked', 'robot'), (6, 'Blocked', 'ann'))
        self.rules({'match': ['api rate_limit'], 'out': {'resources': {name: {'limit': 5000, 'remaining': 4999, 'used': 1, 'reset': 9999999999}
                                                                       for name in ('core', 'graphql')}}},
                   {'match': ['rateLimit{'], 'rc': 1}, *json.loads(self.rules_file.read_text()))
        result = self.run_cmd(RUN, 'board')
        self.assertExit(0, result, 'exiting cleanly')
        self.assertEqual(re.findall(r'took the bot off #(\d+)', result.stdout), ['4'])
        self.assertNotIn('claude', (self.temp / 'processes').read_text().split())


class Contract(Claims):
    """The workflow backend's sweep is prose an orchestrator follows: do what it says, then plan."""

    def test_a_blocked_card_the_bot_was_left_on_can_resume(self):
        sweep = re.search(r'^6\. Crash-recovery sweep.*?(?=^7\. )', CONTRACT.read_text(), re.S | re.M).group()
        columns = re.search(r'\b(\w+(?:/\w+)+)\s+card', sweep).group(1).split('/')
        self.on_gitlab((1, 'Ready', 'robot'), (2, 'Building', 'robot'), (3, 'QA', 'robot'), (4, 'Blocked', 'robot'), (5, 'Blocked', 'ann'))
        forge = [sys.executable, ROOT / 'scripts/super-board-forge.py']
        for card in json.loads(self.run_cmd(*forge, 'card', 'list', '--config', self.cfg, check=True).stdout):
            if card['status'] in columns and 'robot' in [who['login'] for who in card['assignees']]:
                self.run_cmd(*forge, 'issue', 'release', card['number'], '--bot', 'robot', '--config', self.cfg, check=True)
        plan = self.run_cmd(PLAN, '--config', self.cfg)
        self.assertExit(0, plan)
        plan = {name: [card['number'] for card in cards] for name, cards in json.loads(plan.stdout).items()}
        self.assertEqual((sorted(plan['cards']), plan['stranded'], plan['sweep']), ([1, 3], [2], [4]))


if __name__ == '__main__':
    unittest.main()
