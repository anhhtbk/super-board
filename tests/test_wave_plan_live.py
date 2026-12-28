#!/usr/bin/env python3
"""The planner on a live board read, without --items: a card with an assignee is somebody's,
so no list of the plan names it. Offline: a fake gh and a fake glab answer."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from fake_glab import issue, world  # noqa: E402
from forge_case import GITLAB, REMOTE, ROOT, ForgeCase  # noqa: E402

PLAN = ROOT / 'scripts/super-board-wave-plan.sh'
BODY = '## Blocked by\n- None.\n'
CARDS = [  # number, column, assignee
    (1, 'Ready', 'ann'), (2, 'Ready', 'robot'), (3, 'Ready', None),
    (4, 'QA', 'robot'), (5, 'QA', None),
    (6, 'Building', 'ann'), (7, 'Building', 'robot'), (8, 'Building', None),
    (9, 'Blocked', 'ann'), (10, 'Blocked', 'robot'), (11, 'Blocked', None)]


class LivePlan(ForgeCase):
    def plan(self, **forge):
        config = self.config('board', repo={'path': str(self.root), 'remote': REMOTE}, base_branch='main',
                             verify_commands=['make test'], **forge)
        result = self.run_cmd(PLAN, '--config', config)
        self.assertExit(0, result)
        return {name: [card['number'] for card in cards] for name, cards in json.loads(result.stdout).items()}

    def assertOnlyUnassigned(self, plan):
        self.assertEqual(plan, {'cards': [5, 3], 'stranded': [8], 'sweep': [11], 'resume': [], 'refreshApproval': [], 'flag': [], 'lacking': []})

    def test_gitlab(self):
        self.gitlab(world(issues=[issue(number, f'Card {number}', description=BODY, labels=[f'status::{column.lower()}'],
                                        assignees=[who] if who else []) for number, column, who in CARDS]))
        self.assertOnlyUnassigned(self.plan(**GITLAB))

    def test_github(self):
        cards = [{'id': f'item{number}', 'fieldValueByName': {'name': column},
                  'content': {'__typename': 'Issue', 'number': number, 'title': f'Card {number}', 'url': f'{REMOTE}/issues/{number}',
                              'repository': {'nameWithOwner': 'acme/app'}, 'labels': {'nodes': []},
                              'assignees': {'nodes': [{'login': who}] if who else []}}} for number, column, who in CARDS]
        page = {'pageInfo': {'hasNextPage': False, 'endCursor': None}}
        issues = [{'number': number, 'title': f'Card {number}', 'body': BODY, 'state': 'OPEN', 'labels': {'nodes': []},
                   'comments': {'nodes': []}} for number, _, _ in CARDS]
        # The first rule answers only a board read that asks for assignees.
        self.rules({'match': ['totalCount pageInfo', 'assignees(first:'], 'out': [{'data': {'repositoryOwner': {'projectV2': {'items': {
                       'totalCount': len(cards), **page, 'nodes': cards}}}}}]},
                   {'match': ['states:OPEN'], 'out': [{'data': {'repository': {'issues': {**page, 'nodes': issues}}}}]})
        self.assertOnlyUnassigned(self.plan(project={'owner': 'acme', 'number': 7}))


if __name__ == '__main__':
    unittest.main()
