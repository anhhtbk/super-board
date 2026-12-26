#!/usr/bin/env python3
"""The full list of gh commands each reading script sends, argument by argument.

fixtures/gh-pins/reads.json was recorded from the scripts before they moved to
super-board-forge.py. GitHub must not notice the move, so never edit it to make a
test pass (docs/gitlab-forge/contract.md §11)."""
import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from forge_case import REMOTE, ROOT, ForgeCase  # noqa: E402

PINS = ROOT / 'tests/fixtures/gh-pins/reads.json'
SCRIPTS = ROOT / 'scripts'
QUOTA = {'resources': {'graphql': {'remaining': 5000, 'reset': 0}, 'core': {'remaining': 5000, 'reset': 0}}}
ISSUE = {'number': 5, 'title': 'Export', 'body': '## Acceptance Criteria\n- [ ] works\n## Blocked by\n- None.\n',
         'state': 'OPEN', 'labels': {'nodes': [{'name': 'feature'}]}, 'comments': {'nodes': []}}
FIELDS = {'fields': [{'id': 'F', 'name': 'Status', 'options': [{'id': 'o1', 'name': 'Backlog'}, {'id': 'o2', 'name': 'Ready'}]}]}
URL = 'https://github.com/acme/app/issues/5'


def board(*cards):
    """super-board-card.sh's board read, one page."""
    nodes = [{'id': f'item{number}', 'fieldValueByName': {'name': status},
              'content': {'__typename': 'Issue', 'number': number, 'title': f'Card {number}', 'url': f'{REMOTE}/issues/{number}',
                          'repository': {'nameWithOwner': 'acme/app'}, 'labels': {'nodes': [{'name': 'feature'}]}}}
             for number, status in cards]
    return [{'data': {'repositoryOwner': {'projectV2': {'items': {
        'totalCount': len(nodes), 'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': nodes}}}}}]


def kanban(number, status, cursor=None):
    """One page of super-board-status.py's own board read."""
    return {'data': {'repositoryOwner': {'projectV2': {'items': {
        'pageInfo': {'hasNextPage': bool(cursor), 'endCursor': cursor},
        'nodes': [{'content': {'number': number, 'title': f'Card {number}', 'labels': {'nodes': [{'name': 'bug'}]}},
                   'fieldValues': {'nodes': [{'name': status, 'field': {'name': 'Status'}}]}}]}}}}}


class ReadPins(ForgeCase):
    maxDiff = None

    def setUp(self):
        super().setUp()
        self.run_cmd('git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-q', '--allow-empty', '-m', 'x', check=True)
        self.settings = dict(repo={'path': str(self.root), 'remote': REMOTE}, project={'owner': 'acme', 'number': 7, 'title': 'Board'},
                             base_branch='staging', worker_backend='claude-p', verify_commands=['make test'])
        self.cfg = self.config('board', **self.settings)

    def assertPinned(self, name):
        self.assertEqual(self.calls(), json.loads(PINS.read_text(encoding='utf-8'))[name])

    def test_deps(self):
        self.rules({'match': ['states:OPEN'], 'out': [{'data': {'repository': {'issues': {
            'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': [ISSUE]}}}}]})
        result = self.run_cmd(SCRIPTS / 'super-board-deps.sh', '--repo', 'acme/app')
        self.assertExit(0, result)
        self.assertEqual((json.loads(result.stdout)['5']['runnable'], json.loads(result.stdout)['5']['state']), (True, 'OPEN'))
        self.assertPinned('deps')

    def test_wave_plan(self):
        self.rules({'match': ['totalCount pageInfo'], 'out': board((5, 'Ready'), (6, 'QA'))},
                   {'match': ['states:OPEN'], 'out': [{'data': {'repository': {'issues': {
                       'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': [ISSUE]}}}}]})
        result = self.run_cmd(SCRIPTS / 'super-board-wave-plan.sh', '--config', self.cfg)
        self.assertExit(0, result)
        self.assertEqual([(card['number'], card['lane'], card['title'], card['labels']) for card in json.loads(result.stdout)['cards']],
                         [(6, 'qa', 'Card 6', ['feature']), (5, 'build', 'Card 5', ['feature'])])
        self.assertPinned('wave-plan')

    def test_preflight(self):
        card = {key: ISSUE[key] for key in ('number', 'title', 'body')}
        self.rules({'match': ['api rate_limit'], 'out': QUOTA}, {'match': ['rateLimit{'], 'rc': 1},
                   {'match': ['pr list'], 'out': '[]'}, {'match': ['issue list'], 'out': '[]'},
                   {'match': ['issue view 5'], 'out': card}, {'match': ['issue view 6'], 'out': {**card, 'number': 6, 'title': 'Other'}})
        result = self.run_cmd(SCRIPTS / 'super-board-preflight.sh', '--repo', 'acme/app', '--issues', '5,6')
        self.assertExit(0, result)
        self.assertEqual({key: value['verdict'] for key, value in json.loads(result.stdout).items()}, {'5': 'proceed', '6': 'proceed'})
        self.assertPinned('preflight')

    def test_skills_ready_reads_only_what_a_card_lacks(self):
        self.rules({'match': ['number,title,body'], 'out': {'number': 5, 'title': 'Export', 'body': 'x'}},
                   {'match': ['--json labels'], 'out': {'labels': [{'name': 'docs'}]}})
        cards = json.dumps([{'number': 5, 'status': 'Ready'}, {'number': 6, 'status': 'Ready', 'body': '', 'labels': []}])
        result = self.run_cmd(sys.executable, SCRIPTS / 'super-board-skills-ready.py', '--root', self.root, '--host', 'claude',
                              '--cards', '-', '--hydrate', '--home', self.temp, input=cards)
        self.assertExit(10, result, 'skills-readiness: missing')
        self.assertPinned('skills-ready')

    def test_build_dispatch(self):
        shutil.copytree(SCRIPTS, self.root / '.claude/bin')
        self.rules({'match': ['number,title,body'], 'out': {'number': 5, 'title': 'Export', 'body': 'x'}},
                   {'match': ['--json labels'], 'out': {'labels': [{'name': 'docs'}]}})
        env = {**self.env, 'BASE_BRANCH': 'main', 'SUPER_BOARD_SKILLS_HOME': str(self.temp)}
        result = self.run_cmd(ROOT / 'skills/super-build/scripts/super-build-dispatch.sh', '5', env=env)
        self.assertExit(10, result, 'skills-readiness: missing')
        self.assertPinned('build-dispatch')

    def test_status(self):
        self.rules({'match': ['after=c1'], 'out': kanban(6, 'Ready')}, {'match': ['fieldValues'], 'out': kanban(5, 'Blocked', 'c1')},
                   {'match': ['issue view 5'], 'out': {'comments': [{'body': 'Reason tag: \U0001f511 creds', 'createdAt': '2026-01-01'}]}})
        result = self.run_cmd(sys.executable, SCRIPTS / 'super-board-status.py', 'board')
        self.assertExit(0, result, 'Card 6')
        self.assertIn('Card 5', result.stdout)
        self.assertPinned('status')

    def test_status_says_67_when_a_read_fails(self):
        self.rules({'match': [], 'rc': 1, 'err': 'HTTP 503'})
        self.assertExit(67, self.run_cmd(sys.executable, SCRIPTS / 'super-board-status.py', 'board'), 'HTTP 503')
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse(self.halt.exists())

    def test_run_from_start_to_an_empty_board(self):
        self.rules({'match': ['api rate_limit'], 'out': QUOTA}, {'match': ['rateLimit{'], 'rc': 1},
                   {'match': ['totalCount pageInfo'], 'out': board((9, 'Done'))})
        self.assertExit(0, self.run_cmd(SCRIPTS / 'super-board-run.sh', 'board'), 'exiting cleanly')
        self.assertPinned('run')

    def test_run_reads_the_state_of_the_card_it_picks(self):
        self.rules({'match': ['issue view 5'], 'out': 'OPEN\n'}, {'match': ['totalCount pageInfo'], 'out': board((5, 'Ready'))})
        script = f'''SB_LIB_ONLY=1 . "{SCRIPTS}/super-board-run.sh"
PROJECT_OWNER=acme; PROJECT_NUMBER=7; INFLIGHT_DIR="{self.temp}"
fetch_project_items; top_card_in_column Ready; echo "top=$TOP_ISSUE/$TOP_ITEM_ID"'''
        self.assertExit(0, self.run_cmd('bash', '-c', script), 'top=5/item5')
        self.assertPinned('run-top-card')

    def collect(self, *args):
        return self.run_cmd(ROOT / 'skills/super-collect/scripts/super-collect-file.sh', '--config', self.cfg, *args,
                            env={**self.env, 'SUPER_BOARD_BIN': str(SCRIPTS), 'SB_COLLECT_STATE_DIR': str(self.temp / 'collect')})

    def test_collect_adopt_of_a_card_already_on_the_board(self):
        item = {'id': 'item5', 'title': 'Export', 'content': {'type': 'Issue', 'number': 5, 'title': 'Export', 'url': URL}}
        self.rules({'match': ['field-list'], 'out': FIELDS}, {'match': ['issue view 5'], 'out': URL + '\n'},
                   {'match': ['item-list'], 'out': {'totalCount': 1, 'items': [item]}})
        result = self.collect('--type', 'feature', '--adopt', '5', '--yes')
        self.assertExit(0, result)
        self.assertEqual(result.stdout.strip(), '5')
        self.assertPinned('collect-adopt')

    def test_collect_finds_a_duplicate(self):
        body = self.temp / 'body.md'
        body.write_text('## Problem\nx\n## Context\nx\n## Fix\nx\n## Acceptance Criteria\n- [ ] x\n## Risk\nx\n')
        history = [{'data': {'repository': {'issues': {'totalCount': 1, 'pageInfo': {'hasNextPage': False, 'endCursor': None},
                                                       'nodes': [{'number': 3, 'state': 'OPEN', 'body': 'fp: custom|a|b'}]}}}}]
        self.rules({'match': ['field-list'], 'out': FIELDS}, {'match': ['states:[OPEN,CLOSED]'], 'out': history},
                   {'match': ['repo view'], 'out': 'acme/app\n'})
        args = ('--type', 'feature', '--source', 'custom', '--title', 'T', '--body-file', body, '--fingerprint', 'custom|a|b')
        result = self.collect(*args)
        self.assertExit(0, result)
        self.assertEqual(result.stdout.strip(), 'duplicate|#3|feature|T')
        self.assertPinned('collect-duplicate')
        self.cfg = self.config('board', project=self.settings['project'])
        self.assertExit(0, self.collect(*args), 'duplicate|#3')
        self.assertPinned('collect-no-remote')


if __name__ == '__main__':
    unittest.main()
