#!/usr/bin/env python3
"""The contract every forge adapter must keep, one scenario run against each: field
names and types, null for missing data, the exit codes, the halt file, --best-effort.

An adapter joins by adding a World: how its fake CLI is told to answer. What only one
forge does is tested elsewhere (tests/test_forge.py for GitHub)."""
import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
import fake_glab as gitlab  # noqa: E402
from forge_case import GITLAB, ForgeCase  # noqa: E402


SHA, MOVED = 'a' * 40, 'b' * 40
DIFF = 'diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -0,0 +1 @@\n+a\n'


class GitHubWorld:
    raw, notes = 'https://github.com/acme/app/raw', 'github.md'
    config = {'repo': {'path': '.', 'remote': 'https://github.com/acme/app'}, 'project': {'owner': 'acme', 'number': 7}}
    ref = '#12'
    card_id, column_ids = 'item5', {'field': 'F', 'options': {'Backlog': 'o1', 'Ready': 'o2'}}
    outdated, note_url, reviews = False, 'u8', []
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
                        'repository': {'nameWithOwner': 'acme/app'}, 'labels': {'nodes': [{'name': 'bug'}]},
                        'assignees': {'nodes': [{'login': 'ann'}]}}}]}}}}}]},
            {'match': ['project item-list'], 'out': {'items': [{'id': 'item5', 'status': 'Ready', 'title': 'Export', 'labels': ['bug'], 'assignees': ['ann'],
                                                               'content': {'type': 'Issue', 'number': 5, 'title': 'Export'}}], 'totalCount': 1}},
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

    def change(self):
        """Change 12 closes issue 5, touches a.txt, and has one open thread."""
        def one_page(field, value):
            return [{'data': {'repository': {'defaultBranchRef': {'name': 'main'}, 'pullRequest': {
                'headRefOid': SHA, 'state': 'OPEN', 'baseRefName': 'main', 'body': 'Closes #5',
                field: {'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': [value]}}}}}]
        ann = {'login': 'ann', '__typename': 'User'}
        comment = {'id': 1, 'body': 'done', 'user': {'login': 'ann', 'type': 'User'}, 'created_at': '2026-10-01T00:00:00Z',
                   'updated_at': '2026-10-01T00:00:00Z', 'node_id': 'x'}
        note = {'author': ann, 'body': 'why?', 'createdAt': '2026-10-01T00:00:00Z'}
        self.case.rules(
            {'match': ['pr view 12', '-q'], 'out': f'issue-5-x {SHA}\n'},
            {'match': ['pr view 12', 'changedFiles'], 'out': {'labels': [], 'files': [{'path': 'a.txt'}], 'additions': 1, 'deletions': 0,
                                                             'changedFiles': 1, 'body': 'Closes #5'}},
            {'match': ['pr view 12', 'number,title'], 'out': {'number': 12, 'title': 'Add export'}},
            {'match': ['pr view 99'], 'rc': 1, 'err': 'GraphQL: Could not resolve to a PullRequest with the number of 99.'},
            {'match': ['pr diff 12'], 'out': DIFF},
            {'match': ['pulls/12', '--jq'], 'out': {'headRefOid': SHA, 'body': 'Closes #5'}},
            {'match': ['PATCH', 'pulls/12']}, {'match': ['pr comment 12']},
            {'match': ['reviewThreads(first:100'], 'out': one_page('reviewThreads', {
                'id': 'T1', 'path': 'a.txt', 'line': 1, 'startLine': None, 'diffSide': 'RIGHT', 'subjectType': 'LINE', 'isOutdated': False,
                'isResolved': False, 'comments': {'nodes': [{**note, 'databaseId': 8, 'url': 'u8'}]}})},
            {'match': ['closingIssuesReferences'], 'out': one_page('closingIssuesReferences', {'number': 5, 'repository': {'nameWithOwner': 'Acme/App'}})},
            {'match': ['issues/5/comments'], 'out': [[comment]]},
            {'match': ['collaborators/ann/permission'], 'out': {'permission': 'write', 'user': {}}},
            {'match': ['search(query'], 'out': {'data': {'search': {'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': [
                {'number': 12, 'title': 'Add export', 'url': 'u', 'mergedAt': '2026-10-02T00:00:00Z', 'author': ann,
                 'comments': {'nodes': [note]}, 'reviews': {'nodes': []},
                 'reviewThreads': {'nodes': [{'path': 'a.txt', 'isResolved': True, 'comments': {'nodes': [note]}}]}}]}}}})

    def merged(self):
        """The same change, now merged and its thread resolved."""

    def merge_answers(self, ok, state='OPEN', head=SHA):
        self.case.rules({'match': ['pr merge'], **({} if ok else {'rc': 1, 'err': 'unexpected EOF'})},
                        {'match': ['pr view'], 'out': {'state': state, 'mergeCommit': {'oid': MOVED} if state == 'MERGED' else None, 'headRefOid': head}})

    def merges(self):
        """The SHA of every merge asked for since the last look."""
        return [call[call.index('--match-head-commit') + 1] for call in self.case.calls() if call[:2] == ['pr', 'merge']]

    def writes(self, *first):
        """Every write works; `first` answers before the rest."""
        self.case.rules(*first, {'match': ['issue create'], 'out': 'https://github.com/acme/app/issues/77\n'},
                        {'match': ['item-add'], 'out': 'item77\n'}, {'match': ['project view'], 'out': 'P\n'},
                        {'match': ['field-list'], 'out': {'fields': [{'id': 'F', 'name': 'Status', 'options': [
                            {'id': 'o1', 'name': 'Backlog'}, {'id': 'o2', 'name': 'Ready'}]}]}},
                        *({'match': [words]} for words in ('issue comment', 'issue edit', 'item-edit', 'label create')),
                        {'match': ['pr create'], 'out': 'https://github.com/acme/app/pull/12\n'}, {'match': ['pr ready 12']},
                        {'match': ['resolveReviewThread'], 'out': {'data': {}}},
                        {'match': ['{id, url: .html_url}'], 'out': {'id': 9, 'url': 'https://github.com/acme/app/issues/77#issuecomment-9'}})

    def opened(self):
        """Change 12 is a draft with thread T1 and note 9."""

    def writes_are_refused(self):
        self.writes({'match': [' '], 'rc': 1, 'err': 'gh: Validation Failed (HTTP 422)'})

    def logged_in(self, login):
        self.case.rules({'match': ['auth status'], 'out': f'github.com\n  ✓ Logged in to github.com account other (keyring)\n  - Active account: false\n'
                         f'\n  ✓ Logged in to github.com account {login} (keyring)\n  - Active account: true\n'} if login
                        else {'match': ['auth status'], 'rc': 1, 'err': 'You are not logged into any GitHub hosts.'})

    def writes_are_lost(self):
        self.writes({'match': [' '], 'rc': 1, 'err': 'unexpected EOF'})

    def assigned(self, *people):
        self.writes({'match': ['--json assignees'], 'out': {'assignees': [{'login': name} for name in people]}})

    def written(self):
        """The calls since the last look; GitLab reads before it writes, and those do not count."""
        return self.case.calls()

    def claims(self):
        """The claims taken (+) and given back (-) since the last look."""
        flags = {'--add-assignee': '+', '--remove-assignee': '-'}
        return [flags[call[-2]] + call[-1] for call in self.case.calls() if call[-2] in flags]

    def down(self):
        self.case.rules({'match': [], 'rc': 1, 'err': 'HTTP 503 unavailable'})

    def bad_login(self):
        self.case.rules({'match': [], 'rc': 1, 'err': 'HTTP 401: Bad credentials'})


class GitLabWorld:
    raw, notes, config, ref = 'https://gitlab.example.com/group/team/app/-/raw', 'gitlab.md', GITLAB, '!12'
    card_id = column_ids = outdated = reviews = None
    note_url = 'https://gitlab.example.com/group/team/app/-/merge_requests/12#note_8'
    repo = {'nameWithOwner': 'group/team/app', 'owner': {'login': 'group/team'}, 'defaultBranchRef': {'name': 'main'}}

    def __init__(self, case):
        self.case = case
        self.healthy()

    def healthy(self, **state):
        self.case.gitlab(gitlab.world(**state))

    def board(self):
        self.healthy(labels=['bug', 'status::ready', 'status::backlog'], issues=[
            gitlab.issue(5, 'Export', description='five', labels=['bug', 'status::ready'], assignees=['ann'], notes=[gitlab.note(1, 'blocked-by: 4')]),
            gitlab.issue(4, description='four', state='closed')], changes=[gitlab.change(12, 'Add export')])

    def change(self, **more):
        place = {'old_path': 'a.txt', 'new_path': 'a.txt', 'old_line': None, 'new_line': 1, 'line_range': None}
        self.healthy(issues=[gitlab.issue(5, notes=[gitlab.note(1, 'done'), gitlab.note(2, 'changed the title', system=True)])], changes=[gitlab.change(
            12, 'Add export', description='Closes #5', source_branch='issue-5-x', sha=SHA, diff=DIFF, files=[{'path': 'a.txt', 'additions': 1, 'deletions': 0}],
            notes=[gitlab.note(7, 'why?'), gitlab.note(8, 'why?', discussion='T1', resolvable=True, position=place, resolved=bool(more))], **more)])

    def merged(self):
        self.change(state='merged', merged_at='2026-10-02T00:00:00.000Z')

    def writes(self, **more):
        self.healthy(labels=['bug', 'a', 'b', 'dropped', 'status::backlog', 'status::ready'],
                     issues=[gitlab.issue(number, description='') for number in (5, 12, 76)], **{'changes': [gitlab.change(11)], 'branches': ['issue-5-x'], **more})

    def opened(self, **more):
        same = [[line, line + 1] for line in range(1, 9)]
        self.writes(changes=[gitlab.change(12, 'Draft: T', draft=True, sha=SHA, diff=DIFF, lines={'a.txt': [[None, 1], *same]}, notes=[
            gitlab.note(8, 'why?', discussion='T1', resolvable=True), gitlab.note(9, 'see', 'robot', resolvable=True)])], **more)

    def writes_are_refused(self):
        self.opened(faults=[{'writes': True, 'status': 422}])

    def writes_are_lost(self):
        self.writes(faults=[{'writes': True, 'down': True}])

    def assigned(self, *people):
        """Who is assigned once GitLab has taken the claim."""
        self.writes(faults=[{'match': '"mode": "APPEND"', 'after': True, 'set': {'issue': 5, 'assignees': people}}])

    def written(self):
        return [call for call in self.case.calls() if '-X' in call or 'mutation(' in call[-1]['stdin']]

    def claims(self):
        sent = [json.loads(call[-1]['stdin'])['variables'] for call in self.written()]
        return [{'APPEND': '+', 'REMOVE': '-'}[given['mode']] + ','.join(given['names']) for given in sent]

    def merge_answers(self, ok, state='OPEN', head=SHA):
        """A merge whose answer is lost, and how the change reads afterwards."""
        now = {'change': 12, 'state': {'OPEN': 'opened', 'MERGED': 'merged'}[state], 'sha': head, 'squash_commit_sha': MOVED if state == 'MERGED' else None}
        self.healthy(changes=[gitlab.change(12, 'Add export', sha=SHA)], faults=[] if ok else [{'match': '/merge ', 'writes': True, 'set': now, 'down': True}])

    def merges(self):
        """The SHA of every merge asked for since the last look."""
        return [json.loads(call[-1]['stdin'])['sha'] for call in self.case.calls() if call[-1]['stdin'] and call[4:5] and call[4].endswith('/merge')]

    def logged_in(self, login):
        self.healthy(me=login)

    def down(self):
        self.healthy(faults=[{'status': 503}])

    def bad_login(self):
        self.healthy(me=None)


class Reads:
    """Who, where, and every read. The base of the other parts."""

    def setUp(self):
        super().setUp()
        self.world = self.World(self)
        self.cfg = self.config('board', **self.world.config)
        (self.root / 'b.md').write_text('hi', encoding='utf-8')

    def test_repo_fields(self):
        self.world.healthy()
        self.assertEqual(self.data('repo', 'get'), self.world.repo)
        self.assertEqual(list(self.data('repo', 'get', '--fields', 'owner')), ['owner'])

    def test_cards_and_columns(self):
        self.world.board()
        self.assertEqual(self.data('card', 'list', '--fields', 'number,title,labels,status,type,id'), [
            {'number': 5, 'title': 'Export', 'labels': [{'name': 'bug'}], 'status': 'Ready', 'type': 'Issue', 'id': self.world.card_id}])
        for read in ((), ('--item-list',)):
            with self.subTest(read=read):
                self.assertEqual(self.data('card', 'list', *read, '--fields', 'assignees'), [{'assignees': [{'login': 'ann'}]}])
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

    def test_one_change(self):
        self.world.change()
        self.assertEqual(self.data('change', 'get', '12', '--fields', 'headRefName,headRefOid'), {'headRefName': 'issue-5-x', 'headRefOid': SHA})
        self.assertEqual(self.data('change', 'get', '12', '--fields', 'ref,title'), {'ref': self.world.ref, 'title': 'Add export'})
        self.assertEqual(self.forge('change', 'diff', '12').stdout, DIFF)
        self.assertEqual(self.data('change', 'body', '12'), {'headRefOid': SHA, 'body': 'Closes #5'})
        self.assertExit(3, self.forge('change', 'get', '99', '--fields', 'number,title'))
        self.assertFalse(self.halt.exists())

    def test_what_people_said_about_a_change(self):
        self.world.change()
        note = {'author': {'login': 'ann', 'bot': False}, 'body': 'why?'}
        self.assertEqual(self.data('change', 'threads', '12'), [{
            'id': 'T1', 'path': 'a.txt', 'line': 1, 'startLine': None, 'side': 'new', 'outdated': self.world.outdated, 'resolved': False,
            'comments': [{**note, 'id': 8, 'url': self.world.note_url}]}])
        comments = self.data('issue', 'comments', '5')
        self.assertEqual([(comment['id'], comment['body'], comment['user']['login']) for comment in comments], [(1, 'done', 'ann')])
        self.assertEqual(set(comments[0]), {'id', 'body', 'user', 'created_at', 'updated_at'})
        self.assertEqual(self.data('user', 'permission', 'ann'), {'permission': 'write'})
        self.world.merged()
        history = self.data('change', 'history', '--since', '2026-09-01')
        self.assertFalse(history['truncated'])
        change = history['changes'][0]
        self.assertEqual((change['number'], change['author'], change['comments'], change['reviews']), (12, note['author'], [note], self.world.reviews))
        self.assertEqual(change['threads'], [{'path': 'a.txt', 'resolved': True, 'comments': [note]}])

    def origin(self):
        """A local origin with main, and a git that can lose or refuse a push."""
        real, self.pushes = shutil.which('git'), self.temp / 'pushes'
        self.git = lambda *args: self.run_cmd(real, '-c', 'user.name=t', '-c', 'user.email=t@t', *args, check=True).stdout.strip()
        self.git('init', '-q', '--bare', '-b', 'main', self.temp / 'origin.git')
        self.git('remote', 'set-url', 'origin', self.temp / 'origin.git')
        self.git('commit', '-q', '--allow-empty', '-m', 'one')
        self.git('push', '-q', 'origin', 'main', 'main:release', 'main:old')
        self.git('switch', '-q', '-c', 'issue-5-x')
        shim = self.bin / 'git'
        shim.write_text(f'''#!/bin/sh
[ "$1" = push ] || exec {real} "$@"
echo "$*" >> {self.pushes}
[ -z "$PUSH_ARRIVES" ] || {real} "$@" >/dev/null 2>&1
[ -z "$PUSH_SAYS" ] || {{ echo "$PUSH_SAYS" >&2; exit 1; }}
exec {real} "$@"
''')
        shim.chmod(0o755)

    def test_raw_urls_are_pinned_to_a_commit_that_has_the_file(self):
        self.origin()
        (self.root / 'a b.png').write_text('x')
        self.git('add', 'a b.png')
        self.git('commit', '-q', '-m', 'shot')
        sha = self.git('rev-parse', 'HEAD')
        self.assertEqual(self.forge('repo', 'raw-url', '--sha', 'HEAD', 'a b.png').stdout, f'{self.world.raw}/{sha}/a%20b.png\n')
        for revision, path in ((SHA, 'a b.png'), ('HEAD', 'none.png'), ('HEAD~1', 'a b.png')):
            self.assertExit(64, self.forge('repo', 'raw-url', '--sha', revision, path))
        self.assertEqual(self.calls(), [])

    def test_who_is_logged_in(self):
        self.world.logged_in('robot')
        self.assertEqual(self.data('auth', 'status'), {'login': 'robot'})
        self.world.logged_in(None)
        self.assertExit(66, self.forge('auth', 'status'))
        self.assertFalse(self.halt.exists())

    def test_what_a_lane_is_told(self):
        config = self.config('app', **self.world.config)
        for lane in ('classify', 'preflight', 'build', 'qa', 'review'):
            said = self.data_text('help', '--lane', lane, '--config', str(config))
            self.assertIn(f'Write a PR as {self.world.ref} ', said)
            self.assertIn(f'super-board-forge.py <verb> <arguments> --config {config}', said)
            self.assertIn(f'references/forge/{self.world.notes}', said)
            self.assertNotIn('change merge ', said)
            for code in ('  64 ', '  3 ', '  69 ', '  79 '):
                self.assertIn(code, said)
        self.assertEqual(self.calls(), [])
        self.assertExit(64, self.forge('help', '--lane', 'cook'))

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


class CardWrites:
    """Issues, cards and claims."""

    def test_writes(self):
        self.world.writes()
        issue = self.data('issue', 'create', '--title', 'T', '--body-file', 'b.md', '--label', 'bug')
        self.assertEqual(issue['number'], 77)
        card = self.data('card', 'add', '77', '--url', issue['url'])
        self.assertEqual(list(card), ['id'])
        self.assertEqual(self.data('card', 'move', '77', 'Bug', 'Ready', 'Backlog', '--id', str(card['id'])), {'status': 'Ready'})
        for command in (['issue', 'comment', '77', '--body', 'hi'], ['issue', 'edit', '77', '--title', 'U', '--body-file', 'b.md'],
                        ['issue', 'close', '77'], ['issue', 'close', '77', '--dropped'],
                        ['issue', 'label', '77', '--add', 'a', '--remove', 'b'], ['issue', 'release', '77', '--bot', 'robot'],
                        ['label', 'ensure', 'bug', '--color', 'D93F0B']):
            result = self.forge(*command)
            self.assertExit(0, result)
            self.assertEqual(result.stdout, '')

    def test_a_comment_on_an_issue_can_be_edited_later(self):
        self.world.writes()
        made = self.data('issue', 'comment', '12', '--body-file', 'b.md')
        self.assertEqual(set(made), {'id', 'url'})
        for name in (str(made['id']), made['url']):
            self.assertEqual(self.data('issue', 'comment', '12', '--body-file', 'b.md', '--edit', name), made)
        self.assertExit(64, self.forge('issue', 'comment', '12', '--body', 'x', '--edit', 'mine'))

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
                self.assertEqual(len(self.world.written()), 1)
                self.assertExit(79, self.forge(*command))
                self.assertEqual(self.calls(), [], 'a halted run writes nothing')

    def test_a_best_effort_write_works_while_halted_and_never_halts(self):
        self.world.writes_are_lost()
        self.assertExit(69, self.forge('issue', 'release', '5', '--bot', 'robot', '--best-effort'))
        self.assertEqual(len(self.world.written()), 1)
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
        self.token('robot')
        self.world.assigned('robot')
        self.assertExit(0, self.forge('issue', 'claim', '5'))
        self.assertEqual(self.world.claims(), ['+robot'])

    def test_a_write_called_wrongly_sends_nothing(self):
        for command in (['issue', 'comment', '5'], ['issue', 'comment', '5', '--body', 'x', '--body-file', 'y'], ['issue', 'label', '5'],
                        ['issue', 'create', '--title', 'T'], ['card', 'move', '5', 'A', 'B'], ['issue', 'claim', 'five']):
            self.assertExit(64, self.forge(*command))
        self.assertEqual(self.calls(), [])


class ChangeWrites:
    """Opening a change, talking about it, pushing its branch."""

    def test_a_change_gets_a_new_body_and_a_comment(self):
        self.world.change()
        (self.root / 'b.md').write_text('new body')
        self.assertExit(0, self.forge('change', 'body', '12', '--body-file', 'b.md'))
        self.assertExit(0, self.forge('change', 'comment', '12', '--body', 'hi'))
        self.assertFalse(self.halt.exists())

    def test_a_comment_on_a_change_can_be_edited_later(self):
        self.world.writes()
        self.world.opened()
        made = self.data('change', 'comment', '12', '--body-file', 'b.md')
        self.assertEqual(set(made), {'id', 'url'})
        for name in (str(made['id']), made['url']):
            self.assertEqual(self.data('change', 'comment', '12', '--body-file', 'b.md', '--edit', name), made)
        self.assertExit(64, self.forge('change', 'comment', '12', '--body', 'x', '--edit', 'mine'))

    def test_a_change_is_opened_and_annotated(self):
        self.world.writes()
        made = self.data('change', 'create', '--draft', '--title', 'T', '--body-file', 'b.md', '--label', 'bug', '--head', 'issue-5-x')
        self.assertEqual((made['number'], made['ref']), (12, self.world.ref))
        self.assertIn('url', made)
        self.world.opened()
        for place in ([], ['--line', '4'], ['--line', '4', '--start-line', '2', '--side', 'old']):
            self.assertEqual(set(self.data('change', 'note', '12', '--path', 'a.txt', '--sha', SHA, '--body-file', 'b.md', *place)), {'id', 'url'})
        self.assertEqual(set(self.data('change', 'note', '12', '--edit', '9', '--body-file', 'b.md')), {'id', 'url'})
        for command in (['change', 'ready', '12'], ['change', 'resolve', '12', 'T1']):
            result = self.forge(*command)
            self.assertExit(0, result)
            self.assertEqual(result.stdout, '')
        self.calls()
        for wrong in (['--path', 'a.txt'], ['--path', 'a.txt', '--sha', 'abc'], ['--path', 'a.txt', '--sha', SHA, '--start-line', '2']):
            self.assertExit(64, self.forge('change', 'note', '12', '--body-file', 'b.md', *wrong))
        self.assertExit(64, self.forge('change', 'note', '12', '--path', 'a.txt', '--sha', SHA, '--body-file', 'missing.md'))
        self.assertEqual(self.calls(), [])

    def test_a_refused_write_is_69_and_does_not_halt(self):
        self.world.writes_are_refused()
        self.assertExit(69, self.forge('change', 'create', '--title', 'T', '--body-file', 'b.md'))
        self.assertExit(69, self.forge('change', 'ready', '12'))
        self.assertFalse(self.halt.exists())

    def pushed(self, says='', arrives='', *command):
        """(exit code, pushes sent) of one push or prune."""
        self.pushes.unlink(missing_ok=True)
        self.halt.unlink(missing_ok=True)
        result = self.forge(*(command or ('change', 'push')), env={**self.env, 'PUSH_SAYS': says, 'PUSH_ARRIVES': arrives})
        self.output = result.stdout + result.stderr
        return result.returncode, len(self.pushes.read_text().splitlines()) if self.pushes.exists() else 0

    def test_push_and_prune(self):
        self.origin()
        self.assertEqual(self.data('change', 'push'), {'branch': 'issue-5-x', 'sha': self.git('rev-parse', 'HEAD')})
        self.assertEqual(self.data('change', 'prune', 'old', 'issue-5-x'), {'deleted': ['old', 'issue-5-x']})
        self.assertEqual(self.git('ls-remote', '--heads', 'origin').count('refs/heads/'), 2)

    def test_protected_branches_and_a_detached_head_are_refused_before_sending(self):
        self.origin()
        self.config('other', **self.world.config, base_branch='release')
        for name in ('main', 'master', 'release', 'heads/main', 'refs/heads/main', '+main', ':main', '--all'):
            self.assertEqual(self.pushed('', '', 'change', 'prune', '--', 'old', name), (64, 0), name)
        for switch in (('switch', '-q', 'main'), ('switch', '-q', '-c', 'release'), ('switch', '-q', '--detach')):
            self.git(*switch)
            self.assertEqual(self.pushed(), (64, 0), switch)

    def test_a_lost_push_is_compared_before_it_is_sent_again(self):
        self.origin()
        lost = 'fatal: the remote end hung up unexpectedly\nerror: failed to push some refs'
        self.assertEqual(self.pushed(lost), (79, 2))
        self.assertEqual(self.pushed(lost, '', 'change', 'push', '--best-effort'), (69, 1))
        self.assertFalse(self.halt.exists())
        self.assertEqual(self.pushed(lost, '1'), (0, 1))
        self.assertEqual(self.pushed(lost, '', 'change', 'prune', 'old'), (79, 1))
        self.assertEqual(self.pushed(lost, '1', 'change', 'prune', 'old'), (0, 1))

    def test_a_refused_push_does_not_halt(self):
        self.origin()
        for says, code in ((' ! [rejected] x -> x (non-fast-forward)', 69), (' ! [remote rejected] x -> x (protected branch hook declined)', 69),
                           ("fatal: Authentication failed for 'https://x'", 66), ('git@x: Permission denied (publickey).', 66)):
            self.assertEqual(self.pushed(says), (code, 1), says)
            self.assertFalse(self.halt.exists())


class Gate:
    """What the merge gate asks for."""

    def test_what_an_approval_is_checked_against(self):
        self.world.change()
        self.assertEqual(self.data('change', 'approval', '12'), {'headRefOid': SHA, 'state': 'OPEN', 'issues': [5]})

    def test_a_merge_is_pinned_and_never_repeated(self):
        merge = ('change', 'merge', '12', '--sha', SHA)
        self.world.merge_answers(True)
        self.assertExit(0, self.forge(*merge))
        self.assertEqual(self.world.merges(), [SHA])
        self.world.merge_answers(False, 'MERGED')
        self.assertExit(0, self.forge(*merge), 'response was lost')
        self.world.merge_answers(False, head=MOVED)
        moved = self.forge(*merge)
        self.assertExit(69, moved)
        self.assertEqual(json.loads(moved.stdout)['reason'], 'head_moved')
        self.assertFalse(self.halt.exists())
        self.world.merges()
        self.world.merge_answers(False)
        self.assertExit(79, self.forge(*merge))
        self.assertEqual(self.world.merges(), [SHA])
        self.assertExit(79, self.forge(*merge))
        self.assertEqual(self.world.merges(), [])

    def test_a_merge_needs_a_full_sha_and_no_shortcuts(self):
        for command in (['change', 'merge', '12'], ['change', 'merge', '12', '--sha', 'abc123'],
                        ['change', 'merge', '12', '--sha', SHA, '--best-effort'], ['change', 'approval', '12', '--best-effort']):
            self.assertExit(64, self.forge(*command))
        self.assertEqual(self.calls(), [])


class GitHubContract(CardWrites, ChangeWrites, Gate, Reads, ForgeCase):
    World = GitHubWorld

    def test_mergeable_sends_nothing(self):
        self.assertEqual(self.data('change', 'mergeable', '12'), {'mergeable': None, 'reason': None})
        self.assertEqual(self.calls(), [])


class GitLabContract(CardWrites, ChangeWrites, Gate, Reads, ForgeCase):
    World = GitLabWorld


if __name__ == '__main__':
    unittest.main()
