#!/usr/bin/env python3
"""The contract every forge adapter must keep, one scenario run against each: field
names and types, null for missing data, the exit codes, the halt file, --best-effort.

An adapter joins by adding a World: how its fake CLI is told to answer. What only one
forge does is tested elsewhere (tests/test_forge.py for GitHub)."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from forge_case import ForgeCase  # noqa: E402


class GitHubWorld:
    config = {'repo': {'path': '.', 'remote': 'https://github.com/acme/app'}, 'project': {'owner': 'acme', 'number': 7}}
    ref = '#12'
    card_id, column_ids = 'item5', {'field': 'F', 'options': {'Backlog': 'o1', 'Ready': 'o2'}}
    repo = {'nameWithOwner': 'acme/app', 'owner': {'login': 'acme'}, 'defaultBranchRef': {'name': 'main'}}

    def __init__(self, case):
        self.case = case

    def healthy(self):
        self.case.rules({'match': ['repo view'], 'out': self.repo})

    def board(self):
        """Issue 5 in Ready, change 12 open, issue 4 closed."""
        self.case.rules(
            {'match': ['field-list'], 'out': {'fields': [{'id': 'F', 'name': 'Status', 'options': [
                {'id': 'o1', 'name': 'Backlog'}, {'id': 'o2', 'name': 'Ready'}]}]}},
            {'match': ['totalCount pageInfo{ hasNextPage endCursor }\n'], 'out': [{'data': {'repositoryOwner': {'projectV2': {'items': {
                'totalCount': 1, 'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': [{
                    'id': 'item5', 'fieldValueByName': {'name': 'Ready'}, 'content': {
                        '__typename': 'Issue', 'number': 5, 'title': 'Export', 'url': 'https://github.com/acme/app/issues/5',
                        'repository': {'nameWithOwner': 'acme/app'}, 'labels': {'nodes': [{'name': 'bug'}]}}}]}}}}}]},
            {'match': ['states:[OPEN,CLOSED]'], 'out': [{'data': {'repository': {'issues': {
                'totalCount': 2, 'pageInfo': {'hasNextPage': False, 'endCursor': None},
                'nodes': [{'number': 5, 'state': 'OPEN', 'body': 'five'}, {'number': 4, 'state': 'CLOSED', 'body': 'four'}]}}}}]},
            {'match': ['states:OPEN'], 'out': [{'data': {'repository': {'issues': {
                'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': [{
                    'number': 5, 'title': 'Export', 'body': 'five', 'state': 'OPEN', 'labels': {'nodes': [{'name': 'bug'}]},
                    'comments': {'nodes': [{'body': 'blocked-by: 4'}]}}]}}}}]},
            {'match': ['issue view 5', '-q .state'], 'out': 'OPEN\n'},
            {'match': ['issue view 5'], 'out': {'number': 5, 'title': 'Export', 'body': 'five'}},
            {'match': ['issue view 99'], 'rc': 1, 'err': 'GraphQL: Could not resolve to an issue or pull request with the number of 99.'},
            {'match': ['pr list'], 'out': [{'number': 12, 'title': 'Add export'}]})

    def writes(self, *first):
        """Every write works; `first` answers before the rest."""
        self.case.rules(*first, {'match': ['issue create'], 'out': 'https://github.com/acme/app/issues/77\n'},
                        {'match': ['item-add'], 'out': 'item77\n'}, {'match': ['project view'], 'out': 'P\n'},
                        {'match': ['field-list'], 'out': {'fields': [{'id': 'F', 'name': 'Status', 'options': [
                            {'id': 'o1', 'name': 'Backlog'}, {'id': 'o2', 'name': 'Ready'}]}]}},
                        *({'match': [words]} for words in ('issue comment', 'issue edit', 'item-edit', 'label create')))

    def writes_are_lost(self):
        self.writes({'match': [' '], 'rc': 1, 'err': 'unexpected EOF'})

    def assigned(self, *people):
        self.writes({'match': ['--json assignees'], 'out': {'assignees': [{'login': name} for name in people]}})

    def claims(self):
        """The claims taken (+) and given back (-) since the last look."""
        flags = {'--add-assignee': '+', '--remove-assignee': '-'}
        return [flags[call[-2]] + call[-1] for call in self.case.calls() if call[-2] in flags]

    def down(self):
        self.case.rules({'match': [], 'rc': 1, 'err': 'HTTP 503 unavailable'})

    def bad_login(self):
        self.case.rules({'match': [], 'rc': 1, 'err': 'HTTP 401: Bad credentials'})


class Contract:
    def setUp(self):
        super().setUp()
        self.world = self.World(self)
        self.cfg = self.config('board', **self.world.config)

    def test_repo_fields(self):
        self.world.healthy()
        self.assertEqual(self.data('repo', 'get'), self.world.repo)
        self.assertEqual(list(self.data('repo', 'get', '--fields', 'owner')), ['owner'])

    def test_cards_and_columns(self):
        self.world.board()
        self.assertEqual(self.data('card', 'list', '--fields', 'number,title,labels,status,type,id'), [
            {'number': 5, 'title': 'Export', 'labels': [{'name': 'bug'}], 'status': 'Ready', 'type': 'Issue', 'id': self.world.card_id}])
        self.assertEqual(self.data('board', 'inspect', '--columns'), {'columns': ['Backlog', 'Ready'], 'ids': self.world.column_ids})

    def test_issues(self):
        self.world.board()
        self.assertEqual(self.data('issue', 'get', '5', '--fields', 'state'), {'state': 'OPEN'})
        self.assertEqual(self.data('issue', 'get', '5', '--fields', 'number,title,body'), {'number': 5, 'title': 'Export', 'body': 'five'})
        self.assertEqual(self.data('issue', 'list', '--fields', 'number,labels,comments'),
                         [{'number': 5, 'labels': [{'name': 'bug'}], 'comments': [{'body': 'blocked-by: 4'}]}])
        self.assertEqual(self.data('issue', 'history', '--fields', 'number,state,body'),
                         [{'number': 5, 'state': 'OPEN', 'body': 'five'}, {'number': 4, 'state': 'CLOSED', 'body': 'four'}])
        self.assertExit(64, self.forge('issue', 'history', '--fields', 'title'))

    def test_a_missing_issue_is_3_and_does_not_halt(self):
        self.world.board()
        self.assertExit(3, self.forge('issue', 'get', '99', '--fields', 'number,title,body'))
        self.assertFalse(self.halt.exists())

    def test_changes_carry_the_way_a_person_writes_them(self):
        self.world.board()
        self.assertEqual(self.data('change', 'list', '--fields', 'ref,title'), [{'ref': self.world.ref, 'title': 'Add export'}])

    def test_writes(self):
        self.world.writes()
        issue = self.data('issue', 'create', '--title', 'T', '--body-file', 'b.md', '--label', 'bug')
        self.assertEqual(issue['number'], 77)
        card = self.data('card', 'add', '77', '--url', issue['url'])
        self.assertEqual(list(card), ['id'])
        self.assertEqual(self.data('card', 'move', '77', 'Bug', 'Ready', 'Backlog', '--id', str(card['id'])), {'status': 'Ready'})
        for command in (['issue', 'comment', '77', '--body', 'hi'], ['issue', 'comment', '77', '--body-file', 'b.md'],
                        ['issue', 'label', '77', '--add', 'a', '--remove', 'b'], ['issue', 'release', '77', '--bot', 'robot'],
                        ['label', 'ensure', 'bug', '--color', 'D93F0B']):
            result = self.forge(*command)
            self.assertExit(0, result)
            self.assertEqual(result.stdout, '')

    def test_a_column_the_board_does_not_have_is_3(self):
        self.world.writes()
        self.assertExit(3, self.forge('card', 'move', '5', 'Bug', '--id', 'item5'))
        self.assertFalse(self.halt.exists())

    def test_an_unclear_write_is_sent_once_and_halts(self):
        for command in (['issue', 'create', '--title', 'T', '--body-file', 'b.md'], ['issue', 'comment', '5', '--body', 'x'],
                        ['issue', 'label', '5', '--add', 'a'], ['issue', 'release', '5', '--bot', 'robot'], ['card', 'add', '5']):
            with self.subTest(command):
                self.halt.unlink(missing_ok=True)
                self.world.writes_are_lost()
                self.assertExit(79, self.forge(*command))
                self.assertEqual(len(self.calls()), 1)
                self.assertExit(79, self.forge(*command))
                self.assertEqual(self.calls(), [], 'a halted run writes nothing')

    def test_a_best_effort_write_works_while_halted_and_never_halts(self):
        self.world.writes_are_lost()
        self.assertExit(69, self.forge('issue', 'release', '5', '--bot', 'robot', '--best-effort'))
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse(self.halt.exists())
        self.forge('run', 'halt', 'x')
        self.world.writes()
        self.assertExit(0, self.forge('issue', 'release', '5', '--bot', 'robot', '--best-effort'))

    def test_a_claim_is_won_only_alone(self):
        self.world.assigned('robot')
        self.assertExit(0, self.forge('issue', 'claim', '5', '--bot', 'robot'))
        self.assertEqual(self.world.claims(), ['+robot'])
        self.world.assigned('robot', 'ann')
        self.assertExit(11, self.forge('issue', 'claim', '5', '--bot', 'robot'), 'ann')
        self.assertEqual(self.world.claims(), ['+robot', '-robot'])
        self.assertFalse(self.halt.exists())

    def test_an_unclear_claim_is_lost_and_left_alone(self):
        self.world.writes_are_lost()
        self.assertExit(11, self.forge('issue', 'claim', '5', '--bot', 'robot'))
        self.assertEqual(self.world.claims(), ['+robot'])
        self.assertFalse(self.halt.exists())

    def test_without_a_bot_nobody_claims(self):
        self.world.writes()
        self.assertExit(0, self.forge('issue', 'claim', '5'))
        self.assertExit(0, self.forge('issue', 'release', '5'))
        self.assertEqual(self.calls(), [])

    def test_the_bot_comes_from_the_config(self):
        self.config('board', **self.world.config, notifications={'bot_identity': 'robot'})
        self.world.assigned('robot')
        self.assertExit(0, self.forge('issue', 'claim', '5'))
        self.assertEqual(self.world.claims(), ['+robot'])

    def test_a_write_called_wrongly_sends_nothing(self):
        for command in (['issue', 'comment', '5'], ['issue', 'comment', '5', '--body', 'x', '--body-file', 'y'], ['issue', 'label', '5'],
                        ['issue', 'create', '--title', 'T'], ['card', 'move', '5', 'A', 'B'], ['issue', 'claim', 'five']):
            self.assertExit(64, self.forge(*command))
        self.assertEqual(self.calls(), [])

    def test_a_field_outside_the_set_sends_nothing(self):
        self.world.healthy()
        self.assertExit(64, self.forge('repo', 'get', '--fields', 'stars'))
        self.assertEqual(self.calls(), [])

    def test_a_missing_config_is_66(self):
        self.assertExit(66, self.forge('repo', 'get', '--config', 'nowhere.json'))

    def test_a_read_gets_three_tries_then_halts_everything(self):
        self.world.down()
        self.assertExit(79, self.forge('repo', 'get'), 'HALT')
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(json.loads(self.halt.read_text())['attempts'], 3)
        self.world.healthy()
        self.assertExit(79, self.forge('repo', 'get'))
        self.assertExit(79, self.forge('run', 'check'))
        self.assertEqual(self.calls(), [], 'a halted run sends nothing')

    def test_a_permanent_error_halts_on_the_first_try(self):
        self.world.bad_login()
        self.assertExit(79, self.forge('repo', 'get'))
        self.assertEqual(len(self.calls()), 1)

    def test_best_effort_tries_once_and_leaves_the_halt_file_alone(self):
        self.world.down()
        self.assertExit(69, self.forge('repo', 'get', '--best-effort'))
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse(self.halt.exists())
        self.assertExit(79, self.forge('run', 'halt', 'an unclear write'))
        saved = self.halt.read_text()
        self.world.healthy()
        self.assertEqual(self.data('repo', 'get', '--best-effort'), self.world.repo)
        self.assertEqual(self.halt.read_text(), saved)

    def test_the_first_halt_reason_is_kept(self):
        self.assertExit(0, self.forge('run', 'check'))
        self.assertExit(79, self.forge('run', 'halt', 'first'))
        self.assertExit(79, self.forge('run', 'halt', 'second'))
        self.assertEqual(json.loads(self.halt.read_text())['reason'], 'first')


class GitHubContract(Contract, ForgeCase):
    World = GitHubWorld


if __name__ == '__main__':
    unittest.main()
