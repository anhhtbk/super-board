#!/usr/bin/env python3
"""The GitLab adapter against a real GitLab. By hand only: see README.md."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gitlab_case import COLUMNS, ROOT, URL, LiveCase, api  # noqa: E402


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


class Checkout(LiveCase):
    """A clone on a machine set up to log in as someone else, which the bot must not do."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rival, _, rival_token = cls.make_bot('rival', 40)
        parts = urlsplit(URL)
        login = b64encode(f'oauth2:{rival_token}'.encode()).decode()
        (cls.home / '.netrc').write_text(f'machine {parts.hostname} login oauth2 password {rival_token}\n')
        (cls.home / '.gitconfig').write_text(f'''[user]
\tname = t
\temail = t@example.com
[credential "{URL}"]
\thelper = "!f() {{ echo username=oauth2; echo password={rival_token}; }}; f"
[http "{URL}/"]
\textraHeader = "Authorization: Basic {login}"
''')
        cls.origin = f'ssh://git@{parts.hostname}:2224/{cls.name}.git'
        cls.git('remote', 'add', 'origin', cls.origin)
        cls.git('fetch', '-q', f'{URL}/{cls.name}.git', 'main:refs/remotes/origin/main')
        cls.git('symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
        cls.git('reset', '-q', '--hard', 'origin/main')
        cls.lines = [f'line {number}' for number in range(1, 61)]
        cls.save('a.txt', cls.lines)
        cls.save('old.txt', cls.lines)
        cls.commit('base')
        cls.git('push', '-q', f'{URL}/{cls.name}.git', 'main')

    @classmethod
    def git(cls, *args):
        result = subprocess.run(['git', *map(str, args)], cwd=cls.root, env=cls.env, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f'git {args[0]}: {result.stderr}')
        return result.stdout.strip()

    @classmethod
    def save(cls, name, lines):
        (cls.root / name).parent.mkdir(exist_ok=True)
        (cls.root / name).write_text(''.join(f'{line}\n' for line in lines), encoding='utf-8')

    @classmethod
    def commit(cls, message):
        cls.git('add', '-A', '--', ':!.claude', ':!b.md')
        cls.git('commit', '-q', '-m', message)
        return cls.git('rev-parse', 'HEAD')

    def file(self, text):
        (self.root / 'b.md').write_text(text)
        return '--body-file', 'b.md'

    def commit_file(self, name):
        self.save(f'{name}.txt', ['x'])
        return self.commit(name)


class Changes(Checkout):
    """A branch, pushed by the bot and turned into a change."""

    def pushers(self):
        """{branch: who pushed it last}"""
        return {event['push_data']['ref']: event['author_username'] for event in reversed(api('GET', f'{self.path}/events?action=pushed'))}

    def test_the_life_of_a_change(self):
        self.git('switch', '-q', '-c', 'issue-5-x', 'main')
        self.save('a.txt', [*self.lines[:29], 'CHANGED', *self.lines[30:40], 'ADDED', *self.lines[40:]])
        self.git('mv', 'old.txt', 'new.txt')
        self.save('new.txt', [*self.lines[:-1], 'END'])
        self.save('a b/é.txt', ['one'])
        sha = self.commit('work')
        self.assertEqual(self.data('change', 'push'), {'branch': 'issue-5-x', 'sha': sha})
        self.assertEqual(self.pushers()['issue-5-x'], self.bot)
        self.assertEqual(self.pushers()['main'], self.rival)
        saved = (self.root / '.git/config').read_text()
        self.assertIn(self.origin, saved)
        for word in ('glpat', 'helper', 'sslCA', 'http', 'insteadOf'):
            self.assertNotIn(word, saved)

        made = self.data('change', 'create', '--draft', '--title', 'Add export', *self.file('/close\ntext'))
        number, page = made['number'], f'{self.path}/merge_requests/{made["number"]}'
        self.assertEqual(made, {'number': number, 'ref': f'!{number}', 'url': f'{URL}/{self.name}/-/merge_requests/{number}'})
        self.assertExit(69, self.forge('change', 'create', '--title', 'again', *self.file('x')))
        self.assertExit(69, self.forge('change', 'create', '--title', 'none', '--head', 'nope', *self.file('x')))
        change = api('GET', page)
        self.assertEqual((change['state'], change['draft'], change['author']['username'], change['target_branch']), ('opened', True, self.bot, 'main'))

        where = {'whole file': (['a.txt'], (None, None, None)), 'added': (['a.txt', '--line', 30], (30, None, 'new')),
                 'removed': (['a.txt', '--line', 30, '--side', 'old'], (30, None, 'old')), 'context': (['a.txt', '--line', 29], (29, None, 'new')),
                 'before': (['a.txt', '--line', 5], (5, None, 'new')), 'after': (['a.txt', '--line', 60], (60, None, 'new')),
                 'lines': (['a.txt', '--line', 32, '--start-line', 30], (32, 30, 'new')), 'renamed': (['new.txt', '--line', 60], (60, None, 'new')),
                 'odd name': (['a b/é.txt'], (None, None, None))}
        for body, (place, _) in where.items():
            self.data('change', 'note', number, '--sha', sha, *self.file(body), '--path', *place)
        threads = {thread['comments'][0]['body']: thread for thread in self.data('change', 'threads', number)}
        self.assertEqual({body: (thread['path'], thread['line'], thread['startLine'], thread['side']) for body, thread in threads.items()},
                         {body: (place[0], *found) for body, (place, found) in where.items()})
        for place in (['none.txt'], ['a.txt', '--line', 900], ['a b/é.txt', '--line', 1]):
            self.assertExit(69, self.forge('change', 'note', number, '--sha', sha, *self.file('x'), '--path', *place))
        first = threads['added']
        self.assertEqual(self.data('change', 'note', number, *self.file('/close'), '--edit', first['comments'][0]['id'])['url'], first['comments'][0]['url'])
        self.assertExit(0, self.forge('change', 'resolve', number, first['id']))
        self.assertExit(3, self.forge('change', 'resolve', number, 'f' * 40))
        self.assertEqual([thread['id'] for thread in self.data('change', 'threads', number) if thread['resolved']], [first['id']])

        self.assertExit(0, self.forge('change', 'ready', number))
        self.assertExit(0, self.forge('change', 'ready', number))
        said = self.data('change', 'comment', number, *self.file('/close'))
        self.assertEqual(self.data('change', 'comment', number, *self.file('hello'), '--edit', said['url']), said)
        self.assertExit(0, self.forge('change', 'body', number, *self.file('/close\nnew')))
        change = api('GET', page)
        self.assertEqual((change['state'], change['draft'], change['title'], change['description'].strip()), ('opened', False, 'Add export', '/close\nnew'))
        self.assertEqual([note['body'] for note in api('GET', f'{page}/notes') if not note['system'] and not note['resolvable']], ['hello'])

        # A note right after a push waits for GitLab to work the diff out.
        self.save('a.txt', ['FIRST', *self.lines])
        sha = self.commit('more')
        self.data('change', 'push')
        self.data('change', 'note', number, '--sha', sha, '--path', 'a.txt', '--line', 1, *self.file('late'))
        self.assertEqual(self.data('change', 'body', number)['headRefOid'], sha)

        self.assertEqual(self.data('change', 'prune', 'issue-5-x'), {'deleted': ['issue-5-x']})
        self.assertEqual([branch['name'] for branch in api('GET', f'{self.path}/repository/branches')], ['main'])
        self.assertFalse(self.halt.exists())

    def test_pushes_that_cannot_work(self):
        self.git('switch', '-q', '-c', 'locked-1', 'main')
        self.commit_file('locked')
        api('POST', f'{self.path}/protected_branches', name='locked-*', push_access_level=0)
        self.assertExit(69, self.forge('change', 'push'))
        self.git('switch', '-q', 'main')
        self.assertExit(64, self.forge('change', 'push'))
        self.git('switch', '-q', '-c', 'issue-6-x')
        self.commit_file('six')
        [token] = (self.home / '.config/super-board').iterdir()
        for text in ('glpat-aaaaaaaaaaaaaaaaaaaa', ''):
            token.write_text(text)
            self.addCleanup(token.write_text, self.token)
            self.assertExit(66, self.forge('change', 'push'))
        self.assertNotIn('issue-6-x', self.pushers())
        self.assertFalse(self.halt.exists())


class Gate(Checkout):
    """super-board-merge-gate.sh, merging with the token of the bot."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.git('remote', 'set-url', 'origin', f'{URL}/{cls.name}.git')
        cls.owner = api('GET', 'user')['username']
        cls.env['SB_UNFINISHED_GITLAB'] = '1'

    def setUp(self):
        self.policy('auto')
        self.project_is(only_allow_merge_if_all_discussions_are_resolved=False, only_allow_merge_if_pipeline_succeeds=False, squash_option='default_off')
        self.allow(30)

    def policy(self, default):
        config = json.loads(self.config.read_text())
        config.update(base_branch='main', repo={'path': str(self.root)}, verify_commands=['test -f a.txt'], merge_policy={'default': default})
        self.config.write_text(json.dumps(config))

    def project_is(self, **settings):
        api('PUT', self.path, **settings)

    def allow(self, level):
        """Who may merge into main."""
        api('DELETE', f'{self.path}/protected_branches/main')
        api('POST', f'{self.path}/protected_branches', name='main', push_access_level=40, merge_access_level=level)

    def opened(self, name, lines=None, draft=False):
        """(number, sha) of a new change that adds a file, or rewrites a.txt."""
        self.git('fetch', '-q', 'origin')
        self.git('switch', '-q', '-c', f'issue-{name}', 'origin/main')
        if lines:
            self.save('a.txt', lines)
        else:
            self.save(f'{name}.txt', ['x'])
        sha = self.commit(name)
        self.data('change', 'push')
        issue = self.data('issue', 'create', '--title', name, *self.file('x'))['number']
        number = self.data('change', 'create', '--title', f'Add {name}', *self.file(f'Closes #{issue}'), *(['--draft'] if draft else []))['number']
        return number, sha, issue

    def gate(self, number, sha, *args):
        return subprocess.run([ROOT / 'scripts/super-board-merge-gate.sh', '--config', self.config, '--pr', str(number), '--expect-head', sha, *args],
                              capture_output=True, text=True, cwd=self.root, env=self.env)

    def refuses(self, code, text, number, sha, *args):
        result = self.gate(number, sha, *args)
        self.assertExit(code, result)
        self.assertIn(text, result.stdout + result.stderr)
        self.assertEqual(api('GET', f'{self.path}/merge_requests/{number}')['state'], 'opened')
        self.assertFalse(self.halt.exists())
        return result

    def merges(self, number, sha, *args):
        self.assertExit(0, self.gate(number, sha, *args))
        change = api('GET', f'{self.path}/merge_requests/{number}')
        self.assertEqual((change['state'], change['sha'], change['merge_user']['username']), ('merged', sha, self.bot))
        self.assertTrue(change['squash_commit_sha'])
        self.assertFalse(self.halt.exists())
        return change

    def test_what_stands_in_the_way(self):
        number, sha, issue = self.opened('one', draft=True)
        self.refuses(10, 'forge-refused: draft', number, sha)
        self.assertExit(0, self.forge('change', 'ready', number))
        self.allow(40)
        self.refuses(9, 'may not merge into main', number, sha)
        self.allow(30)
        self.project_is(squash_option='never')
        self.refuses(9, 'forbids squashing', number, sha)
        self.project_is(squash_option='default_off', only_allow_merge_if_pipeline_succeeds=True)
        self.refuses(10, 'forge-refused: pipeline ', number, sha)
        for state, text in (('running', 'pipeline_running'), ('failed', 'pipeline ')):
            api('POST', f'{self.path}/statuses/{sha}', state=state, name='ci', ref='issue-one')
            self.refuses(10, f'forge-refused: {text}', number, sha, '--dry-run')
        self.project_is(only_allow_merge_if_pipeline_succeeds=False)
        self.refuses(6, 'head moved', number, 'b' * 40)
        change = self.merges(number, sha, '--subject', '✨ [feat] one: add it', '--body-file', self.root / 'b.md')
        self.git('fetch', '-q', 'origin')
        self.assertTrue(self.git('log', '-1', '--format=%B', change['squash_commit_sha']).startswith('✨ [feat] one: add it\n\nCloses #'))
        self.assertEqual(self.git('rev-list', '--count', f'{change["squash_commit_sha"]}^..{change["squash_commit_sha"]}'), '1')
        self.assertExit(0, self.gate(number, sha))
        self.assertNotIn('issue-one', [branch['name'] for branch in api('GET', f'{self.path}/repository/branches')])
        for _ in range(20):
            if api('GET', f'{self.path}/issues/{issue}')['state'] == 'closed':
                break
            time.sleep(0.5)
        else:
            self.fail('GitLab did not close the issue')

    def test_a_conflict_is_a_rebase_pass(self):
        first, first_sha, _ = self.opened('left', ['LEFT', *self.lines])
        second, second_sha, _ = self.opened('right', ['RIGHT', *self.lines])
        self.merges(first, first_sha)
        self.refuses(5, 'conflict', second, second_sha)

    def test_threads_and_author_notes(self):
        self.project_is(only_allow_merge_if_all_discussions_are_resolved=True, only_allow_merge_if_pipeline_succeeds=True)
        number, sha, _ = self.opened('two')
        self.data('change', 'note', number, '--sha', sha, '--path', 'two.txt', '--line', 1, *self.file('<!-- super-board:author-note v1 -->\nPurpose: x'))
        page = f'{self.path}/merge_requests/{number}'
        self.refuses(10, 'forge-refused: pipeline ', number, sha)  # behind the note
        self.project_is(only_allow_merge_if_pipeline_succeeds=False)
        thread = api('POST', f'{page}/discussions', body='why?')
        self.refuses(10, 'forge-refused: threads', number, sha)
        self.assertFalse(any(found['resolved'] for found in self.data('change', 'threads', number)))
        api('PUT', f'{page}/discussions/{thread["id"]}', resolved=True)
        self.merges(number, sha)
        self.assertTrue(all(found['resolved'] for found in self.data('change', 'threads', number)))

    def test_a_person_approves_with_a_comment(self):
        self.policy('human')
        number, sha, issue = self.opened('three')
        page = f'{self.path}/merge_requests/{number}'
        waits = self.refuses(7, 'human-gate: default', number, sha)
        [request] = [line for line in waits.stdout.splitlines() if line.startswith('approval-request: ')]
        self.data('issue', 'comment', issue, *self.file(f'Reason tag: 🙋 needs you\n{request}'))
        [asked] = self.data('issue', 'comments', issue)
        self.assertNotIn('reply_to', asked)
        api('POST', f'{page}/approve')
        self.assertIn(f'{self.owner} pressed Approve', self.refuses(7, 'human-gate', number, sha).stderr)
        time.sleep(1.1)
        self.data('issue', 'comment', issue, *self.file('done'))  # the bot says so
        self.refuses(7, 'human-gate', number, sha)
        said = api('POST', f'{self.path}/issues/{issue}/notes', body='done?')
        said = api('PUT', f'{self.path}/issues/{issue}/notes/{said["id"]}', body='done')
        self.refuses(7, 'human-gate', number, sha)
        thread = next(found for found in api('GET', f'{self.path}/issues/{issue}/discussions') if found['notes'][0]['id'] == asked['id'])
        reply = api('POST', f'{self.path}/issues/{issue}/discussions/{thread["id"]}/notes', body='done')
        api('POST', f'{self.path}/issues/{issue}/notes/{reply["id"]}/award_emoji', name='thumbsup')
        self.merges(number, sha)


class Onboard(LiveCase):
    """Steps 2, 3, 4 and 8 of onboard, on a project that has nothing yet, by a person who is logged in to glab."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for label in api('GET', f'{cls.path}/labels?per_page=100'):
            api('DELETE', f'{cls.path}/labels/{label["id"]}')
        subprocess.run(['git', 'remote', 'add', 'origin', f'{URL}/{cls.name}.git'], cwd=cls.root, check=True)
        folders = (os.environ.get('GLAB_CONFIG_DIR'), Path.home() / '.config/glab-cli', Path.home() / 'Library/Application Support/glab-cli')
        cls.env['GLAB_CONFIG_DIR'] = str(next(folder for folder in folders if folder and Path(folder).is_dir()))
        if (Path.home() / 'Library').is_dir():  # macOS looks for the keychain with glab's token here
            (cls.home / 'Library').symlink_to(Path.home() / 'Library')
        cls.me, cls.robot = api('GET', 'user')['username'], f'{cls.project["path"]}-super-board'
        cls.token_path = next((cls.home / '.config/super-board').iterdir())
        cls.addClassCleanup(cls.delete_bots)  # before the project goes: GitLab keeps its bots otherwise

    @classmethod
    def delete_bots(cls):
        for bot in cls.bots():
            api('DELETE', f'{cls.path}/service_accounts/{bot["id"]}?hard_delete=true')

    @classmethod
    def bots(cls):
        return api('GET', f'{cls.path}/service_accounts?per_page=100')

    def configure(self, **more):
        self.config.write_text(json.dumps({'forge': 'gitlab', 'gitlab': {'url': URL, 'project': self.name}, 'base_branch': 'main', **more}))

    def finds(self, *checks):
        result = self.forge('board', 'inspect')
        self.assertExit(66, result)
        self.assertFalse(self.halt.exists())
        problems = json.loads(result.stdout)['problems']
        self.assertEqual([found['check'] for found in problems], list(checks), result.stderr)
        return problems[-1]['problem']

    def give_token(self, **more):
        """Another token for the bot, straight in its file."""
        [bot] = self.bots()
        made = api('POST', f'{self.path}/service_accounts/{bot["id"]}/personal_access_tokens', **{'name': 't', 'scopes': ['api'], **more})
        self.token_path.write_text(made['token'])

    def test_twice_gives_one_board_and_one_bot(self):
        self.configure()
        report = self.data('board', 'inspect', '--access')
        self.assertEqual((report['login'], report['can_create_bot']), (self.me, True))
        self.finds('labels')
        first = self.data('board', 'setup')
        self.assertEqual(len(first['created']), 7 + 1 + 3 + 1 + 6)
        self.assertEqual(self.data('board', 'setup'), {'created': [], 'url': first['url']})
        self.assertEqual([board['name'] for board in api('GET', f'{self.path}/boards')], ['super-board'])
        report = self.data('board', 'inspect')
        self.assertEqual((report['problems'], report['merge_role']), ([], 'maintain'))

        self.configure(notifications={'bot_identity': self.robot})
        self.assertIn(self.bot, self.finds('identity'))  # the token of another bot is in the file
        made = self.forge('auth', 'bot')
        self.assertExit(0, made)
        self.assertEqual({key: json.loads(made.stdout)[key] for key in ('username', 'created', 'role')}, {'username': self.robot, 'created': True, 'role': 'write'})
        token = self.token_path.read_text().strip()
        self.assertEqual(self.token_path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(token, made.stdout + made.stderr)
        self.assertIn('takes the role Maintainer', self.finds('merge'))
        again = self.data('auth', 'bot', '--maintainer')
        self.assertEqual((again['created'], again['role']), (False, 'maintain'))
        self.assertEqual(self.token_path.read_text().strip(), token)
        self.assertEqual([bot['username'] for bot in self.bots()], [self.robot])
        report = self.data('board', 'inspect')
        self.assertEqual((report['login'], report['role'], report['warnings']), (self.robot, 'maintain', []))

        # The token: soon over, renewed, over, wrong, and one that may do too little.
        self.give_token(expires_at=(date.today() + timedelta(days=9)).isoformat())
        old = self.token_path.read_text()
        self.assertRegex(self.data('board', 'inspect')['warnings'][0], 'in (8|9|10) days')
        self.assertGreater(self.data('auth', 'renew')['expires_at'], (date.today() + timedelta(days=360)).isoformat())
        self.assertNotEqual(self.token_path.read_text(), old)
        self.assertEqual(self.data('board', 'inspect')['warnings'], [])
        self.give_token(expires_at=(date.today() - timedelta(days=2)).isoformat())
        self.assertIn('has expired', self.finds('login'))
        self.token_path.write_text('glpat-wrong')
        self.assertIn('missing, wrong or revoked', self.finds('login'))
        self.give_token(scopes=['read_user'], expires_at=(date.today() + timedelta(days=90)).isoformat())
        self.finds('scope')
        self.assertEqual(self.data('auth', 'bot')['created'], False)
        self.data('board', 'inspect')

        api('PUT', self.path, squash_option='never')
        self.finds('squash')
        api('PUT', self.path, squash_option='default_off', merge_method='ff')
        self.assertIn('merge method is ff', self.data('board', 'inspect')['advice'][0])


class Collect(LiveCase):
    """super-collect, as the bot."""
    KEY = 'prs|dates|local-getters'

    def run_script(self, name, *args):
        return subprocess.run([ROOT / 'skills/super-collect/scripts' / name, '--config', str(self.config), *map(str, args)],
                              capture_output=True, text=True, cwd=self.root, env={**self.env, 'SUPER_BOARD_BIN': str(ROOT / 'scripts')})

    def filed(self, *args):
        result = self.run_script('super-collect-file.sh', *args)
        self.assertExit(0, result)
        self.assertFalse(self.halt.exists())
        return result.stdout.strip()

    def test_from_an_issue_to_a_card_to_dropped(self):
        ours = api('POST', f'{self.path}/issues', title='Somebody wrote this')['iid']
        shut = api('POST', f'{self.path}/issues', title='Over')['iid']
        api('PUT', f'{self.path}/issues/{shut}', state_event='close')
        read = ('--config', self.config)
        self.assertEqual([entry['number'] for entry in self.data('issue', 'list', *read)], [ours])
        self.assertEqual(self.data('card', 'list', *read), [])
        adopt = ('--adopt', ours, '--type', 'bug')
        self.assertEqual(self.filed(*adopt), f'would-adopt|#{ours}|bug|Backlog')
        self.assertEqual(self.filed(*adopt, '--yes'), str(ours))
        self.assertEqual(set(api('GET', f'{self.path}/issues/{ours}')['labels']), {'bug', 'source:collect', 'status::backlog'})
        self.assertExit(64, self.run_script('super-collect-file.sh', '--adopt', shut, '--type', 'bug', '--yes'))

        finding = ('--type', 'fix', '--source', 'prs', '--title', 'Dates are a day off', '--body-file',
                   ROOT / 'tests/fixtures/collect/tickets/fix-prs-date-only-parsing.md', '--fingerprint', self.KEY)
        self.assertIn('would-file|', self.filed(*finding))
        card = self.filed(*finding, '--yes')
        made = api('GET', f'{self.path}/issues/{card}')
        self.assertEqual((made['author']['username'], {'status::backlog', 'source:collect', 'collect:prs'} - set(made['labels'])), (self.bot, set()))
        self.assertIn(f'duplicate|#{card}', self.filed(*finding))
        api('PUT', f'{self.path}/issues/{card}', state_event='close')
        self.assertIn(f'recurrence|#{card}', self.filed(*finding))
        api('PUT', f'{self.path}/issues/{card}', add_labels='dropped')
        self.assertIn(f'dropped|#{card}', self.filed(*finding))
        self.assertEqual(self.filed(*finding, '--yes'), card)
        self.assertEqual(len(api('GET', f'{self.path}/issues?per_page=100')), 3)

        result = self.run_script('collect_prs.py', 'list', '--since', '2026-01-01')
        self.assertExit(0, result)
        self.assertEqual({key: json.loads(result.stdout)[key] for key in ('repo', 'truncated', 'prs')}, {'repo': self.name, 'truncated': False, 'prs': []})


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
