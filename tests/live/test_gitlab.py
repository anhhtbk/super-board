#!/usr/bin/env python3
"""The GitLab adapter against a real GitLab. By hand only: see README.md."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gitlab_case import COLUMNS, URL, LiveCase, api  # noqa: E402


class Reads(LiveCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.issues = {}
        for column in COLUMNS:
            cls.issues[column] = api('POST', f'{cls.path}/issues', title=f'card {column}', description=f'body {column}', labels=f'status::{column},bug')['iid']
        cls.issues['plain'] = api('POST', f'{cls.path}/issues', title='not on the board')['iid']
        api('PUT', f'{cls.path}/issues/{cls.issues["done"]}', state_event='close')
        # Two columns at once: the one added last counts.
        two = cls.issues['two'] = api('POST', f'{cls.path}/issues', title='two', labels='status::review')['iid']
        api('PUT', f'{cls.path}/issues/{two}', add_labels='status::qa')
        for number in range(10):
            api('POST', f'{cls.path}/issues/{cls.issues["ready"]}/notes', body=f'n{number}')
        api('POST', f'{cls.path}/repository/commits', branch='work', start_branch='main', commit_message='work', actions=[
            {'action': 'create', 'file_path': 'a b/é.txt', 'content': 'one\ntwo\n'}, {'action': 'create', 'file_path': 'empty.txt', 'content': ''},
            {'action': 'create', 'file_path': 'x.bin', 'encoding': 'base64', 'content': 'AAEC/w=='}, {'action': 'create', 'file_path': 'a.txt', 'content': 'one\ntwo\nthree\n'}])
        cls.change = api('POST', f'{cls.path}/merge_requests', source_branch='work', target_branch='main', title='Slow export', description=f'Closes #{cls.issues["qa"]}')
        cls.change_path = f'{cls.path}/merge_requests/{cls.change["iid"]}'
        api('POST', f'{cls.change_path}/notes', body='plain')
        # Its own change: with an odd file name in the diff, GitLab answers 500 to an inline note it did save.
        api('POST', f'{cls.path}/repository/commits', branch='noted', start_branch='main', commit_message='noted', actions=[
            {'action': 'create', 'file_path': 'b.txt', 'content': 'one\ntwo\n'}])
        cls.noted = api('POST', f'{cls.path}/merge_requests', source_branch='noted', target_branch='main', title='Noted')['iid']
        for _ in range(60):  # GitLab works the diff out in the background
            refs = api('GET', f'{cls.path}/merge_requests/{cls.noted}')['diff_refs']
            if refs and refs['base_sha']:
                break
            time.sleep(1)
        api('POST', f'{cls.path}/merge_requests/{cls.noted}/discussions', body='why?', position={**refs, 'position_type': 'text', 'new_path': 'b.txt', 'old_path': 'b.txt', 'new_line': 2})

    def test_who_and_where(self):
        self.assertEqual(self.data('auth', 'status'), {'login': self.bot})
        self.assertEqual(self.data('repo', 'get'), {'nameWithOwner': self.name, 'owner': {'login': self.name.rsplit('/', 1)[0]}, 'defaultBranchRef': {'name': 'main'}})
        self.assertEqual(self.data('user', 'permission', self.bot), {'permission': 'write'})
        self.assertExit(3, self.forge('user', 'permission', 'nobody-at-all'))

    def test_the_board(self):
        columns = ['Backlog', 'Ready', 'Building', 'QA', 'Review', 'Blocked', 'Done']
        self.assertEqual(self.data('board', 'inspect', '--columns'), {'columns': columns, 'ids': None})
        cards = {card['number']: card for card in self.data('card', 'list')}
        self.assertEqual({number: card['status'] for number, card in cards.items()},
                         {**{self.issues[column.lower()]: column for column in columns}, self.issues['two']: 'QA'})
        self.assertEqual(cards[self.issues['ready']]['labels'], [{'name': 'bug'}])
        self.assertEqual(self.data('card', 'status', self.issues['two']), {'status': 'QA'})
        self.assertExit(3, self.forge('card', 'status', self.issues['plain']))

    def test_issues(self):
        ready = self.issues['ready']
        issue = self.data('issue', 'get', ready, '--fields', 'number,title,body,state,comments')
        self.assertEqual((issue['title'], issue['body'], issue['state'], len(issue['comments'])), ('card ready', 'body ready', 'OPEN', 10))
        self.assertExit(3, self.forge('issue', 'get', 9999))
        opened = {entry['number']: entry for entry in self.data('issue', 'list', '--fields', 'number,comments')}
        self.assertEqual([comment['body'] for comment in opened[ready]['comments']], [f'n{number}' for number in range(2, 10)])
        self.assertEqual(len(self.data('issue', 'history')), 9)
        self.assertEqual(len(self.data('issue', 'list', '--state', 'all', '--label', 'bug')), 7)
        self.assertEqual([comment['body'] for comment in self.data('issue', 'comments', ready)], [f'n{number}' for number in range(10)])

    def test_a_change(self):
        number = self.change['iid']
        change = self.data('change', 'get', number, '--fields', 'ref,state,headRefName,headRefOid,files,changedFiles,comments')
        self.assertEqual((change['ref'], change['state'], change['headRefName'], change['changedFiles']), (f'!{number}', 'OPEN', 'work', 4))
        self.assertEqual({entry['path'] for entry in change['files']}, {'a b/é.txt', 'empty.txt', 'x.bin', 'a.txt'})
        self.assertEqual([comment['body'] for comment in change['comments']], ['plain'])
        diff = self.forge('change', 'diff', number)
        self.assertExit(0, diff)
        self.assertEqual(diff.stdout.count('diff --git '), 4)
        self.assertIn('+three', diff.stdout)
        [thread] = self.data('change', 'threads', self.noted)
        self.assertEqual([thread[name] for name in ('path', 'line', 'side', 'resolved')], ['b.txt', 2, 'new', False])
        self.assertEqual(thread['comments'][0]['author']['bot'], False)
        self.assertEqual([entry['number'] for entry in self.data('change', 'list', '--search', 'export slow')], [number])
        self.assertEqual([entry['number'] for entry in self.data('change', 'list', '--head-prefix', 'wo')], [number])
        self.assertEqual(self.data('change', 'list', '--state', 'merged', '--search', 'x'), [])
        self.assertExit(3, self.forge('change', 'get', 9999))

    def test_a_merged_change_in_the_history(self):
        api('POST', f'{self.path}/repository/commits', branch='done', start_branch='main', commit_message='d', actions=[{'action': 'create', 'file_path': 'd', 'content': 'd'}])
        number = api('POST', f'{self.path}/merge_requests', source_branch='done', target_branch='main', title='Done one')['iid']
        api('POST', f'{self.path}/merge_requests/{number}/notes', body='good')
        for _ in range(30):
            try:
                commit = api('PUT', f'{self.path}/merge_requests/{number}/merge', squash=True)['merge_commit_sha']
                break
            except RuntimeError as error:  # GitLab still checks whether it can be merged
                last = error
                time.sleep(1)
        else:
            raise last
        self.assertEqual(self.data('change', 'get', number, '--fields', 'state,mergeCommit'), {'state': 'MERGED', 'mergeCommit': {'oid': commit}})
        history = self.data('change', 'history', '--since', '2026-01-01')
        self.assertEqual([(entry['number'], [comment['body'] for comment in entry['comments']]) for entry in history['changes']], [(number, ['good'])])

    def test_a_lost_login_halts_and_resume_clears_it(self):
        [token] = (self.home / '.config/super-board').iterdir()
        good = token.read_text()
        try:
            token.write_text('glpat-wrong')
            self.assertExit(79, self.forge('card', 'list'))
            self.assertExit(79, self.forge('run', 'resume'))
            token.write_text(good)
            self.assertExit(0, self.forge('run', 'resume'))
        finally:
            token.write_text(good)
            self.halt.unlink(missing_ok=True)



class ManyAndMoved(LiveCase):
    def test_more_than_one_page_then_a_new_name(self):
        for number in range(101):
            api('POST', f'{self.path}/issues', title=f'n{number}', labels='status::ready')
        self.assertEqual(len(self.data('card', 'list')), 101)
        self.assertEqual(len(self.data('issue', 'history')), 101)
        self.assertEqual(len(self.data('issue', 'list', '--limit', 101)), 101)
        self.assertEqual(self.data('issue', 'get', 101)['title'], 'n100')
        new = api('PUT', self.path, path=self.project['path'] + '-new')['path_with_namespace']
        result = self.forge('card', 'list')
        self.assertExit(66, result)
        self.assertIn(new, result.stderr)


class Writes(LiveCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rival, cls.rival_home, _ = cls.make_bot('rival')

    def issue(self, *labels, **more):
        return api('POST', f'{self.path}/issues', title='card', labels=','.join(labels), **more)['iid']

    def read(self, number):
        return api('GET', f'{self.path}/issues/{number}')

    def file(self, text):
        (self.root / 'b.md').write_text(text)
        return '--body-file', 'b.md'

    def test_the_life_of_a_card(self):
        self.data('board', 'setup')
        self.assertEqual(self.data('board', 'setup')['created'], [])
        [board] = api('GET', f'{self.path}/boards')
        self.assertEqual([entry['label']['name'] for entry in board['lists']], [f'status::{name}' for name in COLUMNS[:-1]])
        self.assertExit(0, self.forge('label', 'ensure', 'bug', '--color', 'D93F0B'))
        self.assertExit(0, self.forge('label', 'ensure', 'bug', '--color', 'D93F0B'))
        self.assertExit(3, self.forge('issue', 'create', '--title', 'T', *self.file('x'), '--label', 'bgu'))
        number = self.data('issue', 'create', '--title', 'T', *self.file('/close\ntext'), '--label', 'bug')['number']
        self.assertEqual((self.read(number)['state'], self.read(number)['author']['username']), ('opened', self.bot))
        self.assertIn('/close', self.read(number)['description'])
        self.assertExit(3, self.forge('card', 'move', number, 'QA'))
        self.assertEqual(self.data('card', 'add', number), {'id': None})
        self.assertEqual(self.data('card', 'move', number, 'QA'), {'status': 'QA'})
        self.assertExit(0, self.forge('issue', 'label', number, '--remove', 'bug'))
        self.assertEqual(self.read(number)['labels'], ['status::qa'])
        made = self.data('issue', 'comment', number, *self.file('/close\n/label ~bug'))
        self.assertEqual(self.data('issue', 'comment', number, *self.file('/close'), '--edit', made['url']), made)
        self.assertExit(0, self.forge('issue', 'comment', number, '--body', '/close'))
        self.assertExit(0, self.forge('issue', 'edit', number, '--title', 'U', *self.file('/close')))
        self.assertEqual((self.read(number)['state'], self.read(number)['title']), ('opened', 'U'))
        self.assertExit(69, self.forge('issue', 'edit', number, '--title', ' '))
        self.assertExit(3, self.forge('issue', 'comment', 9999, '--body', 'x'))
        self.assertEqual(self.data('card', 'move', number, 'Done'), {'status': 'Done'})
        self.assertExit(64, self.forge('card', 'move', number, 'Ready'))
        self.assertExit(0, self.forge('issue', 'close', number, '--dropped'))
        self.assertEqual(self.data('issue', 'get', number, '--fields', 'state,stateReason'), {'state': 'CLOSED', 'stateReason': 'NOT_PLANNED'})
        self.assertFalse(self.halt.exists())

    def test_a_claim_race_never_has_two_winners(self):
        won = []
        for turn in range(20):
            number = self.issue('status::ready')
            with ThreadPoolExecutor(2) as pool:
                runs = []
                for name, home in ((self.bot, self.home), (self.rival, self.rival_home)):
                    runs.append(pool.submit(self.forge, 'issue', 'claim', number, '--bot', name, home=home))
                    time.sleep(turn % 5 * 0.04)  # at the very same moment both give way
            codes = [run.result().returncode for run in runs]
            self.assertLessEqual(set(codes), {0, 11}, [run.result().stderr for run in runs])
            self.assertLessEqual(codes.count(0), 1)
            if 0 in codes:
                winner, loser = (self.bot, self.rival) if codes[0] == 0 else (self.rival, self.bot)
                self.assertEqual([user['username'] for user in self.read(number)['assignees']], [winner])
                self.assertExit(0, self.forge('issue', 'release', number, '--bot', loser))
                self.assertEqual([user['username'] for user in self.read(number)['assignees']], [winner])
            won.append(codes.count(0))
        self.assertIn(1, won)
        print(f'claims: {sum(won)} of {len(won)} races had one winner, none had two')

    def test_a_race_of_moves_ends_in_one_column(self):
        for _ in range(10):
            number = self.issue('status::ready')
            with ThreadPoolExecutor(2) as pool:
                runs = [pool.submit(self.forge, 'card', 'move', number, column, home=home) for column, home in (('QA', self.home), ('Blocked', self.rival_home))]
            for run in runs:
                self.assertExit(0, run.result())
            self.assertEqual(len([label for label in self.read(number)['labels'] if label.startswith('status::')]), 1)


class Limits(LiveCase):
    def test_creating_too_many_issues(self):
        """GitLab counts the calls, so an issue without a title uses the limit up and creates nothing."""
        def create(_):
            request = Request(f'{URL}/api/v4/{self.path}/issues', json.dumps({'title': ''}).encode(), {'PRIVATE-TOKEN': self.token, 'Content-Type': 'application/json'})
            try:
                urlopen(request)
            except HTTPError as error:
                with error:
                    return error.code
        with ThreadPoolExecutor(20) as pool:
            codes = list(pool.map(create, range(320)))
        self.assertEqual(set(codes), {400, 429}, 'is the limit for creating issues still 300 a minute?')
        (self.root / 'b.md').write_text('x')
        result = self.forge('issue', 'create', '--title', 'late', '--body-file', 'b.md')
        self.assertExit(0, result)
        self.assertIn('[forge] rate limit', result.stderr)
        self.assertEqual([issue['title'] for issue in api('GET', f'{self.path}/issues')], ['late'])


if __name__ == '__main__':
    print(f'GitLab: {URL}')
    unittest.main()
