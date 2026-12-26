#!/usr/bin/env python3
"""What only the GitLab adapter does: columns from labels, paging, rate limits, the
address and login of a call, and the halt reasons. The shared contract is tested in
test_forge_contract.py. Offline: tests/fixtures/fake_glab.py is the GitLab."""
import json
from pathlib import Path
import shutil
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from fake_glab import change, issue, note, world  # noqa: E402
from forge_case import GITLAB, ROOT, ForgeCase  # noqa: E402

SHA, MERGE, SQUASH = 'a' * 40, 'b' * 40, 'c' * 40
URL, PROJECT = GITLAB['gitlab']['url'], GITLAB['gitlab']['project']


def board(**gitlab):
    return {'forge': 'gitlab', 'gitlab': {**GITLAB['gitlab'], **gitlab}}


class GitLabCase(ForgeCase):
    def setUp(self):
        super().setUp()
        self.config('lab', **GITLAB)
        self.gitlab(world())

    def has(self, **state):
        self.gitlab(world(**state))

    def sent(self):
        """The path or 'graphql' of every call since the last look."""
        return [call[2] for call in self.calls()]

    def halts(self, *command, calls, text=''):
        self.calls()
        self.assertExit(79, self.forge(*command), text)
        self.assertEqual(len(self.calls()), calls)
        saved = json.loads(self.halt.read_text())
        self.halt.unlink()
        return saved


class Columns(GitLabCase):
    def column(self, *labels, state='opened', events=()):
        """(status, stderr) of one issue, the same in card status and card list."""
        self.has(issues=[issue(5, 'X', labels=list(labels), state=state, events=list(events))])
        listed = self.data('card', 'list', '--fields', 'status')
        one = self.forge('card', 'status', '5')
        self.assertEqual([json.loads(one.stdout)] if one.returncode == 0 else [], listed)
        self.assertIn(one.returncode, (0, 3))
        return (listed[0]['status'] if listed else None), one.stderr

    def test_one_label_is_the_column(self):
        for label, name in (('backlog', 'Backlog'), ('ready', 'Ready'), ('building', 'Building'), ('qa', 'QA'), ('review', 'Review'), ('blocked', 'Blocked')):
            self.assertEqual(self.column('bug', f'status::{label}'), (name, ''))

    def test_a_closed_issue_is_done_whatever_its_label(self):
        self.assertEqual(self.column('status::done', state='closed'), ('Done', ''))
        self.assertEqual(self.column('status::review', state='closed'), ('Done', ''))

    def test_an_issue_without_a_column_label_is_not_on_the_board(self):
        self.assertEqual(self.column('bug')[0], None)
        self.assertEqual(self.column('status::other', state='closed')[0], None)

    def test_an_open_issue_marked_done_counts_as_backlog_and_warns(self):
        status, said = self.column('status::done')
        self.assertEqual(status, 'Backlog')
        self.assertIn('#5', said)

    def test_of_two_labels_the_one_added_last_counts(self):
        events = [[7, 'add', 'status::qa'], [9, 'add', 'status::ready'], [8, 'add', 'status::review'], [10, 'remove', 'status::review'], [11, 'add', None],
                  [12, 'add', 'bug']]
        self.assertEqual(self.column('status::qa', 'status::ready', events=events)[0], 'Ready')
        self.assertEqual(self.column('status::qa', 'status::done', events=events)[0], 'QA')

    def test_two_labels_and_no_event_is_not_guessed(self):
        self.has(issues=[issue(5, labels=['status::qa', 'status::ready'])])
        self.halts('card', 'status', '5', calls=6, text='newest')

    def test_callers_do_not_see_columns_as_labels(self):
        self.has(issues=[issue(5, labels=['status::qa', 'bug', 'status::other'])], changes=[change(6, labels=['status::qa', 'x'])])
        kept = [{'name': 'bug'}, {'name': 'status::other'}]
        self.assertEqual(self.data('card', 'list', '--fields', 'labels'), [{'labels': kept}])
        self.assertEqual(self.data('issue', 'get', '5', '--fields', 'labels'), {'labels': kept})
        self.assertEqual(self.data('issue', 'list', '--fields', 'labels'), [{'labels': kept}])
        self.assertEqual(self.data('change', 'get', '6', '--fields', 'labels'), {'labels': [{'name': 'x'}]})

    def test_dropped_is_the_reason_only_once_closed(self):
        self.has(issues=[issue(5, labels=['dropped'], state='closed'), issue(6, labels=['dropped']), issue(7, state='closed')])
        self.assertEqual([entry['stateReason'] for entry in self.data('issue', 'history')], [None, None, 'NOT_PLANNED'])
        self.assertEqual(self.data('issue', 'get', '5', '--fields', 'stateReason,closed'), {'stateReason': 'NOT_PLANNED', 'closed': True})

    def test_a_board_has_no_id_and_no_title(self):
        self.assertEqual(self.data('board', 'inspect', '--id'), {'id': None})
        self.assertEqual(self.data('board', 'inspect', '--title', 'My board'), {'project': None})
        self.assertEqual(self.sent(), [])


class Complete(GitLabCase):
    """A list is whole or it is an error."""

    def test_lists_longer_than_a_page(self):
        many = [issue(number, labels=['status::ready']) for number in range(230, 0, -1)]
        self.has(issues=many, changes=[change(number) for number in range(1, 131)])
        self.assertEqual([card['number'] for card in self.data('card', 'list', '--fields', 'number')], list(range(230, 0, -1)), 'in board order')
        self.assertEqual(self.sent(), ['graphql'] * 3)
        self.assertEqual(len(self.data('issue', 'history')), 230)
        self.assertEqual(len(self.data('issue', 'list', '--fields', 'number,comments')), 230)
        self.calls()
        self.assertEqual([entry['number'] for entry in self.data('issue', 'list', '--limit', '150')], list(range(230, 80, -1)))
        self.assertEqual(len(self.sent()), 2)
        self.assertEqual(len(self.data('issue', 'list')), 100)
        self.assertEqual(len(self.data('change', 'list', '--limit', '300', '--fields', 'number,files')), 130)

    def test_the_last_eight_comments_oldest_first(self):
        self.has(issues=[issue(5, notes=[note(number, f'n{number}') for number in range(12)] + [note(99, 'closed', system=True)])])
        self.assertEqual([comment['body'] for comment in self.data('issue', 'list', '--fields', 'comments')[0]['comments']], [f'n{number}' for number in range(4, 12)])

    def test_an_incomplete_answer_is_read_again_and_then_halts(self):
        def page(**more):
            return {'data': {'project': {'issues': {'count': 2, 'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': [], **more}}}}
        for body in (page(), page(count=0, nodes=None), page(pageInfo={'hasNextPage': True, 'endCursor': None}), {'data': None}, 'half a', ''):
            self.has(faults=[{'match': 'graphql', 'status': 200, 'body': body}])
            self.halts('card', 'list', calls=3)
        self.has(issues=[issue(1)], faults=[{'match': 'issues', 'status': 200, 'body': [], 'headers': {}}])
        self.halts('issue', 'list', calls=3, text='incomplete')
        self.has(issues=[issue(5, labels=['status::qa'])], faults=[{'match': 'graphql', 'times': 2, 'status': 200, 'body': page()}])
        self.assertEqual(self.data('card', 'list', '--fields', 'number'), [{'number': 5}])
        self.assertFalse(self.halt.exists())

    def test_a_column_is_never_read_from_a_cut_label_list(self):
        self.has(issues=[issue(5, labels=['status::qa', *(f'l{number}' for number in range(120))])])
        self.halts('card', 'list', calls=1, text='#5')

    def test_a_diff_must_match_the_file_list_of_its_head(self):
        files = [{'path': 'a.txt', 'additions': 1, 'deletions': 0}]
        diff = 'diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -0,0 +1 @@\n+a\n'
        self.has(changes=[change(6, sha=SHA, files=files, diff='')])
        self.halts('change', 'diff', '6', calls=9)
        self.has(changes=[change(6, sha=SHA, files=files, diff=diff)])
        (self.root / 'meta.json').write_text(json.dumps({'files': files, 'additions': 1, 'deletions': 0}))
        self.calls()
        self.assertEqual(self.data_text('change', 'diff', '6', '--meta', 'meta.json'), diff)
        self.assertEqual(self.sent(), ['projects/group%2Fteam%2Fapp/merge_requests/6/raw_diffs'])
        self.assertExit(64, self.forge('change', 'diff', '6', '--meta', 'none.json'))


class Changes(GitLabCase):
    def test_the_commit_a_merge_left_behind(self):
        for more, commit in (({'merge_commit_sha': MERGE, 'squash_commit_sha': SQUASH}, MERGE), ({'squash_commit_sha': SQUASH, 'merge_commit_sha': ''}, SQUASH), ({}, SHA)):
            self.has(changes=[change(6, sha=SHA, state='merged', **more)])
            self.assertEqual(self.data('change', 'get', '6', '--fields', 'state,mergeCommit'), {'state': 'MERGED', 'mergeCommit': {'oid': commit}})
        self.has(changes=[change(6, sha=SHA, merge_commit_sha=MERGE)])
        self.assertEqual(self.data('change', 'get', '6', '--fields', 'state,mergeCommit'), {'state': 'OPEN', 'mergeCommit': None})

    def test_a_merge_in_progress_is_read_again(self):
        self.has(changes=[change(6, state='locked')])
        self.halts('change', 'get', '6', '--fields', 'state', calls=3, text='locked')

    def test_comments_are_what_people_wrote(self):
        self.has(changes=[change(6, notes=[note(1, 'hi'), note(2, 'pushed', system=True), note(3, 'on a line', resolvable=True)])])
        [comment] = self.data('change', 'get', '6', '--fields', 'comments')['comments']
        self.assertEqual((comment['id'], comment['author'], comment['url']), (1, {'login': 'ann'}, f'{URL}/{PROJECT}/-/merge_requests/6#note_1'))
        self.assertExit(64, self.forge('change', 'list', '--fields', 'comments'))

    def test_finding_changes(self):
        self.has(changes=[change(1, 'Fix Slow export', source_branch='issue-1-a'), change(2, 'Other', description='slow, the EXPORT', source_branch='issue-2-b'),
                          change(3, 'slow', source_branch='x'), change(4, 'slow export', state='merged', merged_at='2026-01-01')])
        self.assertEqual([entry['number'] for entry in self.data('change', 'list', '--search', 'export slow')], [2, 1])
        self.assertEqual(self.data('change', 'list', '--state', 'merged', '--search', 'slow', '--fields', 'number,additions'), [{'number': 4, 'additions': 0}])
        self.assertEqual([entry['number'] for entry in self.data('change', 'list', '--head-prefix', 'issue-')], [2, 1])
        self.assertExit(64, self.forge('change', 'list', '--state', 'all', '--head-prefix', 'issue-'))

    def test_a_search_says_when_it_did_not_see_everything(self):
        self.has(changes=[change(number, 'old' if number == 1 else 'new') for number in range(1, 502)])
        found = self.forge('change', 'list', '--search', 'old')
        self.assertEqual((found.stdout, 'last 500' in found.stderr), ('[]\n', True))

    def test_where_a_thread_hangs(self):
        def at(number, **place):
            return note(number, 'x', resolvable=True, position={'old_path': 'o', 'new_path': 'n', 'old_line': None, 'new_line': None, 'line_range': None, **place})
        self.has(changes=[change(6, notes=[
            at(1, new_line=4, line_range={'start': {'new_line': 2}, 'end': {'new_line': 4}}), at(2, old_line=3), at(3), at(4, new_line=5, old_line=5),
            note(5, 'general', resolvable=True, resolved=True), note(6, 'reply', 'robot', resolvable=True, resolved=True, discussion='d5'), note(7, 'plain')])])
        threads = self.data('change', 'threads', '6')
        self.assertEqual([[thread[name] for name in ('path', 'line', 'startLine', 'side', 'resolved')] for thread in threads], [
            ['n', 4, 2, 'new', False], ['n', 3, None, 'old', False], ['n', None, None, None, False], ['n', 5, None, 'new', False], [None, None, None, None, True]])
        self.assertEqual([comment['author'] for comment in threads[-1]['comments']], [{'login': 'ann', 'bot': False}, {'login': 'robot', 'bot': True}])

    def test_history_says_what_it_left_out(self):
        merged = [change(number, state='merged', merged_at=f'2026-10-{number:02}T10:00:00.000Z') for number in range(1, 31)]
        merged[29]['notes'] = [note(number, 'x') for number in range(101)]
        self.has(changes=merged)
        history = self.data('change', 'history', '--since', '2026-10-02')
        self.assertEqual([entry['number'] for entry in history['changes']], list(range(30, 1, -1)))
        self.assertEqual((history['truncated'], history['changes'][0]['partial'], history['changes'][1]['partial']), (False, True, None))
        self.assertEqual(self.sent(), ['graphql'] * 2)
        history = self.data('change', 'history', '--since', '2026-10-02', '--max', '3')
        self.assertEqual((len(history['changes']), history['truncated']), (3, True))

    def test_what_a_user_may_do(self):
        for level, name in ((50, 'admin'), (40, 'maintain'), (30, 'write'), (20, 'triage'), (15, 'read'), (10, 'read'), (5, 'none'), (0, 'none')):
            self.has(users={'robot': {'id': 2, 'bot': True, 'level': 30}, 'ann': {'id': 1, 'bot': False, 'level': level}})
            self.assertEqual(self.data('user', 'permission', 'ann'), {'permission': name})
        self.assertExit(3, self.forge('user', 'permission', 'nobody'))
        self.assertFalse(self.halt.exists())


class RateLimits(GitLabCase):
    def rest(self, seconds=30, **more):
        return {'match': 'issues', 'status': 429, 'headers': {'Retry-After': seconds, 'Ratelimit-Name': 'throttle_authenticated_api'}, 'body': 'Retry later', **more}

    def graphql(self, seconds=30, **more):
        return {'match': 'graphql', 'status': 200, 'body': {'errors': [{'message': 'This endpoint has been requested too many times.', 'extensions': {
            'error_type': 'rate_limited', 'limit': 'graphql_limit', 'retry_after_seconds': seconds}}]}, **more}

    def test_it_waits_once_and_goes_on(self):
        for command, fault in ((('issue', 'list'), self.rest(times=1)), (('card', 'list'), self.graphql(times=1))):
            self.has(faults=[fault])
            result = self.forge(*command)
            self.assertExit(0, result, 'waiting 3')
            self.assertEqual(len(self.calls()), 2)
            self.assertFalse(self.halt.exists())

    def test_a_second_refusal_halts(self):
        for command, fault, name in ((('issue', 'list'), self.rest(), 'throttle_authenticated_api'), (('card', 'list'), self.graphql(), 'graphql_limit')):
            self.has(faults=[fault])
            saved = self.halts(*command, calls=2, text='max_workers')
            self.assertEqual(saved['limit'], name)
            self.assertIn('allowlist', saved['reason'])
            self.assertAlmostEqual(saved['retry_at'], time.time() + 30, delta=10)

    def test_a_long_wait_halts_at_once(self):
        self.has(faults=[self.rest(91)])
        self.halts('issue', 'list', calls=1)
        self.has(faults=[self.graphql(3600)])
        self.halts('card', 'list', calls=1)

    def test_a_best_effort_call_does_not_wait(self):
        self.has(faults=[self.rest()])
        self.assertExit(69, self.forge('issue', 'list', '--best-effort'))
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse(self.halt.exists())

    def test_resume_waits_for_the_time_gitlab_gave(self):
        self.has(faults=[self.rest(91)])
        self.assertExit(79, self.forge('issue', 'list'))
        self.has()
        self.calls()
        self.assertExit(79, self.forge('run', 'resume'), 'the next try is allowed at')
        self.assertEqual(self.sent(), [])
        self.halt.write_text(json.dumps({**json.loads(self.halt.read_text()), 'retry_at': int(time.time()) - 1}))
        self.assertExit(0, self.forge('run', 'resume'))
        self.assertFalse(self.halt.exists())


class Resume(GitLabCase):
    def test_nothing_to_resume(self):
        self.assertExit(0, self.forge('run', 'resume'))
        self.assertEqual(self.sent(), [])

    def test_it_repeats_the_read_that_failed(self):
        self.has(faults=[{'match': 'merge_requests', 'status': 502}])
        self.assertExit(79, self.forge('change', 'list', '--head-prefix', 'issue-'))
        asked = self.sent()
        self.assertExit(79, self.forge('run', 'resume'), 'still failing')
        self.assertEqual(self.sent(), asked)
        self.assertTrue(self.halt.exists())
        self.has()
        self.assertExit(0, self.forge('run', 'resume'))
        self.assertEqual(self.sent(), asked[:1])
        self.assertFalse(self.halt.exists())
        self.assertEqual(len(list(self.temp.glob('github-halt-*.json'))), 1, 'the reason is kept for later')
        self.assertExit(0, self.forge('run', 'check'))

    def test_a_lost_login_and_a_lost_project_halt_at_once(self):
        self.has(me=None)
        self.assertExit(79, self.forge('card', 'list'), '401')
        self.assertEqual(len(self.calls()), 1)
        self.has()
        self.assertExit(0, self.forge('run', 'resume'))
        self.config('lab', **board(project='group/gone'))
        self.halts('issue', 'get', '5', calls=1, text='Project Not Found')

    def test_an_unclear_write_needs_a_person(self):
        self.assertExit(79, self.forge('run', 'halt', 'comment outcome unknown'))
        self.assertExit(79, self.forge('run', 'resume'), 'by hand')
        self.assertEqual(self.sent(), [])
        self.halt.write_text('{')
        self.assertExit(79, self.forge('run', 'resume'))
        self.assertExit(79, self.forge('run', 'check'))

    def test_another_read_cannot_stand_in(self):
        self.assertExit(79, self.forge('run', 'halt', 'x'))
        self.assertExit(64, self.forge('run', 'resume', '--kind', 'json', '--', 'issue', 'view', '1'))

    def test_a_repo_given_by_hand_is_remembered(self):
        self.config('two', **board(project='group/two'))
        self.has(faults=[{'status': 500}])
        self.assertExit(79, self.forge('issue', 'get', '5', '--repo', PROJECT))
        self.has(issues=[issue(5)])
        self.assertExit(0, self.forge('run', 'resume'))


class Errors(GitLabCase):
    def test_a_wrong_query_is_not_tried_again(self):
        self.has(faults=[{'match': 'graphql', 'status': 200, 'body': {'errors': [{'message': "Field 'x' doesn't exist on type 'Issue'"}]}}])
        self.halts('card', 'list', calls=1)
        self.has(faults=[{'match': 'graphql', 'status': 200, 'body': {'errors': [{'message': 'Internal server error'}]}}])
        self.halts('card', 'list', calls=3)

    def test_a_lost_connection_gets_three_tries(self):
        self.has(faults=[{'down': True, 'times': 2}])
        self.assertExit(0, self.forge('card', 'list'), 'retry 3/3')
        self.has(faults=[{'down': True}])
        self.halts('card', 'list', calls=3, text='connection refused')

    def test_a_renamed_project_is_a_config_error(self):
        self.has(project={'path': 'group/new', 'renamed_from': PROJECT, 'default_branch': 'main'})
        for command in (('card', 'list'), ('repo', 'get')):
            self.assertExit(66, self.forge(*command), 'group/new')
        self.assertFalse(self.halt.exists())

    def test_the_case_of_a_path_does_not_matter(self):
        self.has(project={'path': 'Group/Team/App', 'default_branch': 'main'}, issues=[issue(5, labels=['status::qa'])])
        self.assertEqual(self.data('repo', 'get', '--live', '--fields', 'nameWithOwner'), {'nameWithOwner': 'Group/Team/App'})
        self.assertEqual(self.data('card', 'list', '--fields', 'number'), [{'number': 5}])

    def test_an_unknown_certificate_names_the_setting(self):
        self.has(faults=[{'down': True, 'stderr': 'Get "https://x": tls: failed to verify certificate: x509: certificate signed by unknown authority'}])
        self.assertExit(66, self.forge('card', 'list'), f'git config --global http.{URL}/.sslCAInfo')
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse(self.halt.exists())

    def test_without_glab(self):
        (self.bin / 'glab').unlink()
        for tool in ('git', 'python3'):
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.assertExit(66, self.forge('card', 'list', env={**self.env, 'PATH': str(self.bin)}), 'Install glab')

    def test_an_address_that_is_not_a_gitlab(self):
        self.has(faults=[{'status': 404, 'body': '<html>'}])
        self.assertExit(66, self.forge('auth', 'status'), 'gitlab.url')


class Address(GitLabCase):
    def env_of(self, *command, **extra):
        self.calls()
        result = self.forge(*(command or ('card', 'list')), env={**self.env, **extra})
        self.assertExit(0, result)
        return self.calls()[0][-1]['env']

    def test_the_config_decides_where_a_call_goes(self):
        for url, host, protocol, sub in (('https://gitlab.example.com/', 'gitlab.example.com', 'https', None), ('http://localhost:8929', 'localhost:8929', 'http', None),
                                         ('https://10.0.0.7:8443/tools/gitlab/', '10.0.0.7:8443', 'https', 'tools/gitlab')):
            self.config('lab', **board(url=url))
            env = self.env_of(GITLAB_HOST='gitlab.com', GL_HOST='gitlab.com', GITLAB_REPO='x/y', GITLAB_SUBFOLDER='wrong', GLAB_SKIP_TLS_VERIFY='true', GITLAB_TOKEN='mine')
            self.assertEqual((env['GITLAB_HOST'], env['GLAB_API_PROTOCOL'], env.get('GITLAB_SUBFOLDER')), (host, protocol, sub))
            self.assertFalse({'GL_HOST', 'GITLAB_REPO', 'GLAB_SKIP_TLS_VERIFY', 'GLAB_CA_CERT'} & set(env))
            self.assertEqual(env['GITLAB_TOKEN'], 'mine', 'without a bot the user is who calls')

    def test_the_bot_calls_with_its_own_token(self):
        self.config('lab', **board(url='http://localhost:8929/sub'), notifications={'bot_identity': 'robot'})
        self.assertExit(66, self.forge('card', 'list'), 'onboard')
        path = self.home / '.config/super-board/localhost%3A8929%2Fsub%2Fgroup%2Fteam%2Fapp.token'
        path.parent.mkdir(parents=True)
        path.write_text('glpat-bot\n')
        env = self.env_of(GITLAB_TOKEN='mine', OAUTH_TOKEN='mine', GITLAB_ACCESS_TOKEN='mine')
        self.assertEqual((env['GITLAB_TOKEN'], 'OAUTH_TOKEN' in env, 'GITLAB_ACCESS_TOKEN' in env), ('glpat-bot', False, False))
        path.write_text('two words')
        result = self.forge('card', 'list')
        self.assertExit(66, result, str(path))
        self.assertNotIn('two words', result.stderr)

    def test_the_certificate_git_uses(self):
        self.run_cmd('git', 'config', 'http.https://gitlab.example.com/.sslCAInfo', '~/ca.pem', check=True)
        self.assertEqual(self.env_of()['GLAB_CA_CERT'], str(self.home / 'ca.pem'))
        self.config('lab', **board(url='https://other.example.com'))
        self.assertNotIn('GLAB_CA_CERT', self.env_of())

    def test_addresses_that_are_refused(self):
        for url in ('gitlab.example.com', 'ssh://git@gitlab.example.com', 'https://user@gitlab.example.com', 'https://oauth2:glpat-x@gitlab.example.com',
                    'https://gitlab.example.com?private_token=glpat-x', 'https://gitlab.example.com/#x', 'https://', 'https://gitlab.example.com:99999', '', None, 7):
            result = self.forge('card', 'list', '--config', self.config('bad', **board(url=url)))
            self.assertExit(66, result, 'gitlab.url')
            self.assertNotIn('glpat-x', result.stderr)
        for project in ('app', '42', 42, None, '/group/app', 'group//app', 'group/app/', 'group/app?x', 'https://gitlab.example.com/group/app'):
            self.assertExit(66, self.forge('card', 'list', '--config', self.config('bad', **board(project=project))), 'gitlab.project')
        self.assertExit(66, self.forge('card', 'list', '--config', self.config('bad', forge='gitlab')), 'gitlab.url')
        self.assertEqual(self.sent(), [])

    def test_repo_picks_between_two_boards(self):
        self.config('two', **board(url='https://two.example.com', project='group/two'))
        self.assertExit(66, self.forge('card', 'list'), '--config')
        self.assertExit(0, self.forge('run', 'check'))
        self.assertExit(0, self.forge('run', 'guard'))
        self.has(project={'path': 'group/two', 'default_branch': 'main'})
        self.assertEqual(self.env_of('issue', 'list', '--repo', 'group/two')['GITLAB_HOST'], 'two.example.com')
        self.assertExit(66, self.forge('issue', 'list', '--repo', 'group/three'), '--config')

    def test_origin_is_not_asked(self):
        self.run_cmd('git', 'remote', 'remove', 'origin', check=True)
        self.assertEqual(self.data('repo', 'get', '--fields', 'nameWithOwner,owner'), {'nameWithOwner': PROJECT, 'owner': {'login': 'group/team'}})
        self.assertEqual(self.sent(), [])

    def test_a_halted_run_reads_nothing(self):
        self.assertExit(79, self.forge('run', 'halt', 'x'))
        self.assertExit(79, self.forge('card', 'list'))
        self.assertExit(79, self.forge('run', 'guard'))
        self.assertExit(0, self.forge('run', 'guard', '--best-effort'))
        self.assertEqual(self.sent(), [])

    def test_verbs_that_are_still_to_come(self):
        self.assertExit(66, self.forge('change', 'merge', '6', '--sha', SHA), 'not fully supported yet')


COLUMN_LABELS = [f'status::{name}' for name in ('backlog', 'ready', 'building', 'qa', 'review', 'blocked', 'done')]


class Writes(GitLabCase):
    """One issue, #5, and what a write leaves of it."""

    def has(self, *labels, state='opened', faults=(), **more):
        super().has(labels=[*COLUMN_LABELS, 'bug', 'dropped'], faults=list(faults), issues=[issue(5, 'X', labels=list(labels), state=state, **more)])

    def now(self):
        return json.loads(self.gitlab_file.read_text())

    def card(self):
        [found] = self.now()['issues']
        return found['state'], sorted(found['labels'])

    def bodies(self):
        """What every write since the last look sent."""
        return [json.loads(call[-1]['stdin']) for call in self.calls() if '-X' in call or 'mutation(' in call[-1]['stdin']]

    def body(self, text):
        (self.root / 'b.md').write_text(text, encoding='utf-8')
        return '--body-file', 'b.md'


class Moves(Writes):
    def test_one_request_swaps_the_column(self):
        self.has('bug', 'status::ready')
        self.assertEqual(self.data('card', 'move', '5', 'QA'), {'status': 'QA'})
        self.assertEqual(self.card(), ('opened', ['bug', 'status::qa']))
        [sent] = self.bodies()
        self.assertEqual(sent['add_labels'], 'status::qa')
        self.assertNotIn('status::qa', sent['remove_labels'].split(','))
        self.assertNotIn('state_event', sent)

    def test_done_closes_in_the_same_request(self):
        self.has('status::review')
        self.assertEqual(self.data('card', 'move', '5', 'Done'), {'status': 'Done'})
        self.assertEqual(self.card(), ('closed', ['status::done']))
        self.assertEqual(len(self.bodies()), 1)

    def test_a_closed_card_stays_closed(self):
        self.has('status::done', state='closed')
        self.assertExit(64, self.forge('card', 'move', '5', 'Ready'), 'card is Done')
        self.assertEqual(self.data('card', 'move', '5', 'Done'), {'status': 'Done'})
        self.has('status::review', faults=[{'match': 'PUT', 'set': {'issue': 5, 'state': 'closed'}}])
        self.assertEqual(self.data('card', 'move', '5', 'QA'), {'status': 'Done'}, 'closed while it moved')
        self.assertEqual(self.card()[0], 'closed')

    def test_of_two_moves_at_once_the_later_one_wins(self):
        events = [[20, 'add', 'status::qa'], [21, 'add', 'status::blocked']]
        for last, kept, status in ((21, 'status::blocked', 'Blocked'), (19, 'status::qa', 'QA')):
            events[1][0] = last
            self.has('status::ready', faults=[{'match': 'PUT', 'times': 1, 'after': True, 'set': {
                'issue': 5, 'labels': ['status::qa', 'status::blocked'], 'events': events}}])
            self.assertEqual(self.data('card', 'move', '5', 'QA'), {'status': status})
            self.assertEqual(self.card(), ('opened', [kept]))
            self.assertEqual(len(self.bodies()), 2)

    def test_a_move_that_did_nothing_is_not_a_success(self):
        self.has('status::ready', faults=[{'match': 'PUT', 'after': True, 'set': {'issue': 5, 'labels': ['bug']}}])
        self.assertExit(69, self.forge('card', 'move', '5', 'QA'))

    def test_what_is_not_there_is_3(self):
        self.has('bug')
        self.assertExit(3, self.forge('card', 'move', '5', 'QA'), 'not on the board')
        self.assertExit(3, self.forge('card', 'move', '5', 'Nowhere'))
        self.assertExit(3, self.forge('card', 'move', '6', 'QA'))
        self.assertExit(3, self.forge('card', 'add', '6'))
        self.assertEqual(self.bodies(), [])

    def test_adding_a_card_twice_does_not_move_it(self):
        self.has('bug')
        self.assertEqual(self.data('card', 'add', '5'), {'id': None})
        self.assertEqual(self.card()[1], ['bug', 'status::backlog'])
        self.has('status::qa')
        self.calls()
        self.assertEqual(self.data('card', 'add', '5'), {'id': None})
        self.assertEqual((self.card()[1], self.bodies()), (['status::qa'], []))


class IssueWrites(Writes):
    def test_a_mistyped_label_is_3_and_not_created(self):
        self.has()
        for command in (('issue', 'create', '--title', 'T', *self.body('x'), '--label', 'bgu'), ('issue', 'label', '5', '--add', 'Bug'), ('issue', 'label', '5', '--remove', 'bgu')):
            self.assertExit(3, self.forge(*command), 'label ensure')
        self.assertEqual(self.bodies(), [])

    def test_columns_are_not_labels(self):
        self.has('status::qa')
        for command in (('issue', 'create', '--title', 'T', *self.body('x'), '--label', 'status::qa'), ('issue', 'label', '5', '--add', 'status::done'),
                        ('issue', 'label', '5', '--remove', 'status::qa'), ('label', 'ensure', 'status::new', '--color', 'D93F0B')):
            self.assertExit(64, self.forge(*command), 'column')
        self.assertEqual(self.bodies(), [])

    def test_a_label_change_gitlab_did_not_make(self):
        self.has(faults=[{'match': 'PUT', 'status': 200, 'body': {'labels': []}}])
        self.assertExit(69, self.forge('issue', 'label', '5', '--add', 'bug'))

    def test_dropped(self):
        self.has('status::ready')
        self.assertExit(0, self.forge('issue', 'close', '5', '--dropped'))
        self.assertEqual(self.card(), ('closed', ['dropped', 'status::ready']))
        self.assertEqual(self.data('issue', 'get', '5', '--fields', 'stateReason'), {'stateReason': 'NOT_PLANNED'})
        self.assertExit(0, self.forge('issue', 'close', '5'))
        self.assertEqual(self.card(), ('closed', ['status::ready']))

    def test_no_text_is_a_command_to_gitlab(self):
        text = '/close\nsee /merge\r\n/label ~x\n\n/ alone, //twice'
        safe = ' /close\nsee /merge\r\n /label ~x\n\n/ alone, //twice'
        self.has(notes=[note(1, 'old', 'robot')])
        (self.root / 'b.md').write_bytes(text.encode())
        for command, name in ((('issue', 'create', '--title', '/close'), 'description'), (('issue', 'edit', '5'), 'description'),
                              (('issue', 'comment', '5'), 'body'), (('issue', 'comment', '5', '--edit', '1'), 'body')):
            self.assertExit(0, self.forge(*command, '--body-file', 'b.md'))
            self.assertEqual(self.bodies()[0][name].replace('\r\n', '\n'), safe.replace('\r\n', '\n'))
        self.assertExit(0, self.forge('issue', 'comment', '5', '--body', '/close'))
        self.assertEqual(self.bodies(), [{'body': ' /close'}])

    def test_called_wrongly(self):
        self.has()
        self.assertExit(64, self.forge('issue', 'edit', '5'))
        self.assertExit(64, self.forge('issue', 'edit', '5', '--body-file', 'none.md'))
        self.assertExit(69, self.forge('issue', 'edit', '5', '--title', ' '), "can't be blank")
        self.assertExit(3, self.forge('issue', 'comment', '5', '--body', 'x', '--edit', '99'))
        self.assertFalse(self.halt.exists())

    def test_ensuring_a_label(self):
        self.has()
        self.assertExit(0, self.forge('label', 'ensure', 'bug', '--color', 'D93F0B'))
        self.assertEqual(self.bodies(), [])
        self.assertExit(0, self.forge('label', 'ensure', 'priority:high', '--color', 'D93F0B'))
        self.assertEqual(self.bodies(), [{'name': 'priority:high', 'color': '#D93F0B'}])
        self.assertIn('priority:high', self.now()['labels'])
        taken = {'match': 'POST', 'status': 409, 'body': {'message': 'Label already exists'}}
        self.has(faults=[taken])
        self.assertExit(69, self.forge('label', 'ensure', 'new', '--color', 'D93F0B'), 'already exists')


class Claims(Writes):
    CLAIM = ('issue', 'claim', '5', '--bot', 'robot')

    def lost(self, faults=(), people=(), writes=(), left=()):
        self.has(assignees=list(people), faults=faults)
        self.assertExit(11, self.forge(*self.CLAIM))
        self.assertEqual([sent['variables']['mode'] for sent in self.bodies()], list(writes))
        self.assertEqual(self.now()['issues'][0]['assignees'], list(left))
        self.assertFalse(self.halt.exists())

    def test_won(self):
        self.has()
        self.assertExit(0, self.forge('issue', 'claim', '5', '--bot', 'Robot', '--no-read-back'))
        self.assertEqual(self.now()['issues'][0]['assignees'], ['robot'])
        self.assertExit(0, self.forge('issue', 'release', '5', '--bot', 'robot'))
        self.assertEqual(self.now()['issues'][0]['assignees'], [])

    def test_lost_before(self):
        self.lost(people=['ann'], left=['ann'])
        self.lost(people=['robot'], left=['robot'])

    def test_lost_during(self):
        self.lost([{'match': 'APPEND', 'set': {'issue': 5, 'assignees': ['ann']}}], writes=['APPEND'], left=['ann'])

    def test_lost_after(self):
        self.lost([{'match': 'APPEND', 'after': True, 'set': {'issue': 5, 'assignees': ['robot', 'ann']}}], writes=['APPEND', 'REMOVE'], left=['ann'])
        self.lost([{'match': 'APPEND', 'after': True, 'set': {'issue': 5, 'assignees': ['ann']}}], writes=['APPEND'], left=['ann'])

    def test_unclear(self):
        self.lost([{'match': 'APPEND', 'down': True}], writes=['APPEND'])
        self.lost([{'match': 'APPEND', 'after': True, 'down': True}], writes=['APPEND'], left=['robot'])
        self.lost([{'match': 'APPEND', 'after': True, 'status': 502}], writes=['APPEND'], left=['robot'])

    def test_a_claim_gitlab_accepts_and_ignores(self):
        self.has()
        self.assertExit(11, self.forge('issue', 'claim', '5', '--bot', 'gone'), 'did not stick')
        self.assertExit(3, self.forge('issue', 'claim', '6', '--bot', 'robot'))

    def test_releasing_takes_nobody_else_off(self):
        self.has(assignees=['ann'])
        self.assertExit(0, self.forge('issue', 'release', '5', '--bot', 'robot'))
        self.assertEqual(self.now()['issues'][0]['assignees'], ['ann'])
        self.assertExit(3, self.forge('issue', 'release', '6', '--bot', 'robot'))


class Outcomes(Writes):
    """What a write says when GitLab did not simply do it."""
    COMMENT = ('issue', 'comment', '5', '--body', 'x')

    def limited(self, seconds=30, **more):
        return {'match': 'POST', 'status': 429, 'headers': {'Retry-After': seconds}, 'body': 'Retry later', **more}

    def test_unclear_is_sent_once_and_a_person_looks(self):
        for fault in ({'down': True}, {'status': 500}, {'status': 502, 'body': '<html>'}, {'status': 408}, {'status': 201, 'body': ''}, {'status': 201, 'body': '{"id": '}):
            self.has(faults=[{'match': 'POST', 'after': True, **fault}])
            self.calls()
            self.assertExit(79, self.forge(*self.COMMENT), 'outcome unknown')
            self.assertEqual(len(self.bodies()), 1)
            self.assertEqual(len(self.now()['issues'][0]['notes']), 1)
            self.assertExit(79, self.forge('run', 'resume'), 'by hand')
            self.halt.unlink()

    def test_refused(self):
        for status, code in ((400, 69), (403, 69), (422, 69), (404, 3), (401, 66)):
            self.has(faults=[{'match': 'POST', 'status': status}])
            self.assertExit(code, self.forge(*self.COMMENT))
            self.assertFalse(self.halt.exists())

    def test_a_rate_limit_wrote_nothing_so_it_is_sent_again_once(self):
        self.has(faults=[self.limited(times=1)])
        self.assertExit(0, self.forge(*self.COMMENT), 'waiting 3')
        self.assertEqual((len(self.bodies()), len(self.now()['issues'][0]['notes'])), (2, 1))
        self.has(faults=[self.limited()])
        saved = self.halts(*self.COMMENT, calls=2)
        self.assertAlmostEqual(saved['retry_at'], time.time() + 30, delta=10)
        self.has(faults=[self.limited()])
        self.assertExit(69, self.forge(*self.COMMENT, '--best-effort'))
        self.assertFalse(self.halt.exists())

    def test_resume_after_a_rate_limit_only_reads(self):
        self.has(faults=[self.limited(91)])
        self.assertExit(79, self.forge(*self.COMMENT))
        self.halt.write_text(json.dumps({**json.loads(self.halt.read_text()), 'retry_at': int(time.time()) - 1}))
        self.has()
        self.calls()
        self.assertExit(0, self.forge('run', 'resume'))
        self.assertEqual(self.sent(), ['user'])

    def test_a_renamed_project_is_named(self):
        GitLabCase.has(self, project={'path': 'group/new', 'renamed_from': PROJECT, 'default_branch': 'main'}, issues=[issue(5)])
        self.assertExit(66, self.forge(*self.COMMENT), 'group/new')
        self.assertFalse(self.halt.exists())


class FileBug(Writes):
    def test_a_bug_goes_on_the_board_of_the_config(self):
        """There is no QA board to look up by title, and no column named Bug."""
        self.has()
        self.body('## Problem\nIt is broken.')
        result = self.run_cmd('bash', ROOT / 'scripts/super-qa-file-bug.sh', '--title', 'Broken', '--body-file', 'b.md', '--kind', 'bug',
                              env={**self.env, 'SUPER_QA_ALLOW_WEAK_BODY': '1'})
        self.assertExit(0, result)
        self.assertEqual(result.stdout, '6\n')
        filed = self.now()['issues'][1]
        self.assertEqual((filed['title'], [label for label in filed['labels'] if ':' in label and 'status' in label]), ('🐛 [bug] app: Broken', ['status::ready']))
        self.assertIn('bug', filed['labels'])


class Setup(GitLabCase):
    def test_a_second_run_changes_nothing(self):
        self.has(labels=['bug'])
        made = self.data('board', 'setup')
        self.assertEqual(len(made['created']), 7 + 1 + 1 + 6)
        self.assertEqual(made['url'], f'{URL}/{PROJECT}/-/boards/1')
        state = self.gitlab_file.read_text()
        self.assertEqual(json.loads(state)['boards'], [{'id': 1, 'name': 'super-board', 'lists': COLUMN_LABELS[:-1]}])
        self.assertEqual(self.data('board', 'inspect', '--columns')['columns'], ['Backlog', 'Ready', 'Building', 'QA', 'Review', 'Blocked', 'Done'])
        self.assertEqual(self.data('board', 'setup'), {'created': [], 'url': made['url']})
        self.assertEqual(self.gitlab_file.read_text(), state)

    def test_only_what_is_missing(self):
        self.has(labels=[*COLUMN_LABELS, 'dropped'], boards=[{'id': 3, 'name': 'mine', 'lists': []}, {'id': 4, 'name': 'super-board', 'lists': COLUMN_LABELS[1:4]}])
        self.assertEqual(self.data('board', 'setup')['created'], ['list Backlog', 'list Review', 'list Blocked'])
        self.assertEqual(json.loads(self.gitlab_file.read_text())['boards'][0], {'id': 3, 'name': 'mine', 'lists': []})


if __name__ == '__main__':
    unittest.main()
