#!/usr/bin/env python3
"""The merge gate against GitLab: every reason not to merge, each proved to send no merge,
and what counts as approval. Offline: a real git origin, tests/fixtures/fake_glab.py is
the GitLab. The gate on GitHub is tested in test-merge-gate.sh and test_approval.py."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from fake_glab import change, issue, note, rule, world  # noqa: E402
from forge_case import GITLAB, ROOT, ForgeCase  # noqa: E402

PROJECT = GITLAB['gitlab']['project']
PEOPLE = {'ann': {'id': 1, 'bot': False, 'level': 30}, 'robot': {'id': 2, 'bot': True, 'level': 40}, 'li.na-2': {'id': 3, 'bot': False, 'level': 40},
          'guest': {'id': 4, 'bot': False, 'level': 20}, 'helper': {'id': 5, 'bot': True, 'level': 40}}
RESOLVED = 'only_allow_merge_if_all_discussions_are_resolved'
AUTHOR_NOTE = '<!-- super-board:author-note v1 -->\nPurpose: x'


def at(second):
    return f'2026-12-01T10:00:{second:02d}.000Z'


class GateCase(ForgeCase):
    def setUp(self):
        super().setUp()
        origin = self.temp / 'origin.git'
        self.git('init', '-q', '--bare', origin)
        self.git('remote', 'set-url', 'origin', origin)
        for name in ('user.name', 'user.email'):
            self.git('config', name, 't@example.com')
        (self.root / 'a.txt').write_text('one\n')
        self.git('add', 'a.txt')
        self.git('commit', '-q', '-m', 'base')
        self.git('switch', '-q', '-c', 'issue-5-x')
        (self.root / 'a.txt').write_text('two\n')
        self.git('commit', '-q', '-am', 'work')
        self.git('push', '-q', 'origin', 'main', 'issue-5-x')
        self.sha = self.git('rev-parse', 'HEAD')
        self.diff = self.git('diff', 'main', 'issue-5-x') + '\n'
        self.git('switch', '-q', 'main')
        self.lock = self.root / '.claude/super-board/inflight/merge.lock'
        self.sleeps = self.temp / 'sleeps'
        (self.bin / 'sleep').write_text(f'#!/bin/sh\n[ -d "{self.lock}" ] && echo "$1 locked" >> "{self.sleeps}" || echo "$1 free" >> "{self.sleeps}"\n')
        (self.bin / 'sleep').chmod(0o755)
        self.env['SB_UNFINISHED_GITLAB'] = '1'
        self.settings()

    def git(self, *args):
        return self.run_cmd('git', *args, check=True).stdout.strip()

    def settings(self, **more):
        self.file = self.config('lab', **{**GITLAB, 'base_branch': 'main', 'repo': {'path': str(self.root)}, 'verify_commands': ['true'], **more})

    def state(self, notes=(), project=None, issues=(), faults=(), me='robot', **more):
        entry = {'sha': self.sha, 'source_branch': 'issue-5-x', 'diff': self.diff, 'files': [{'path': 'a.txt', 'additions': 1, 'deletions': 1}], 'notes': list(notes), **more}
        return world(users=PEOPLE, me=me, changes=[change(5, 'Add export', **entry)], issues=list(issues), faults=list(faults),
                     project={'path': PROJECT, 'default_branch': 'main', **(project or {})})

    def has(self, *args, **more):
        self.gitlab(self.state(*args, **more))

    def then(self, *args, **more):
        """What the GitLab holds from the moment the branch is verified."""
        (self.temp / 'next.json').write_text(json.dumps(self.state(*args, **more)))
        return [f'cp "{self.temp}/next.json" "$FAKE_GLAB_STATE"']

    def gate(self, *args, head=None):
        self.calls()
        result = self.run_cmd(ROOT / 'scripts/super-board-merge-gate.sh', '--config', self.file, '--pr', 5, '--expect-head', head or self.sha, *args)
        self.merges = [json.loads(call[-1]['stdin']) for call in self.calls() if call[-1]['stdin'] and call[4:5] and call[4].endswith('/merge')]
        self.assertFalse(self.lock.exists(), 'the lock is released')
        return result

    def refuses(self, code, text='', *args, **more):
        """The gate ends with this code and never asks GitLab to merge."""
        result = self.gate(*args, **more)
        self.assertExit(code, result, text)
        self.assertEqual(self.merges, [])
        self.assertEqual(self.halt.exists(), code == 79)
        return result

    def entry(self):
        return json.loads(self.gitlab_file.read_text())['changes'][0]


class Merging(GateCase):
    def test_it_merges_the_reviewed_commit_squashed(self):
        self.has()
        (self.temp / 'msg.md').write_text('- one\n\nCloses #5\n')
        self.assertExit(0, self.gate('--subject', 'Add export', '--body-file', self.temp / 'msg.md'), 'merged')
        self.assertEqual(self.merges, [{'sha': self.sha, 'squash': True, 'should_remove_source_branch': True, 'auto_merge': False,
                                        'squash_commit_message': 'Add export\n\n- one\n\nCloses #5\n'}])
        self.refuses(0, 'already merged')

    def test_a_dry_run_sends_nothing_and_does_not_wait(self):
        self.has()
        self.refuses(0, 'dry run', '--dry-run')
        self.has(status='ci_still_running')
        self.refuses(10, 'pipeline_running', '--dry-run')
        self.assertFalse(self.sleeps.exists())

    def test_a_failed_pipeline_nobody_requires_does_not_matter(self):
        self.has(pipeline='failed')
        self.assertExit(0, self.gate())

    def test_a_board_that_is_still_locked(self):
        self.has()
        self.env.pop('SB_UNFINISHED_GITLAB')
        self.refuses(66, 'not fully supported yet')


class CannotMerge(GateCase):
    """The table in docs/gitlab-forge/gitlab.md § 4, asked before the lock and again before migrations."""

    ROWS = [
        (5, 'conflict', {'status': 'conflict'}), (5, 'need_rebase', {'status': 'need_rebase'}),
        (10, 'forge-refused: draft', {'status': 'draft_status'}), (10, 'forge-refused: pipeline ', {'status': 'ci_must_pass'}),
        (10, 'forge-refused: not_approved', {'status': 'not_approved'}),
        (10, 'forge-refused: threads', {'project': {RESOLVED: True}, 'notes': [note(1, 'why?', resolvable=True)]}),
        (9, 'verification-readiness: this login may not merge', {'project': {'protected': [rule('main', 50, 50)]}}),
        (9, 'verification-readiness: the GitLab project forbids squashing', {'project': {'squash_option': 'never'}}),
        (79, 'does not know', {'status': 'brand_new'}), (79, 'can be merged', {'status': 'checking'}), (3, 'closed', {'state': 'closed'}),
    ]

    def test_at_the_start(self):
        for code, text, more in self.ROWS:
            with self.subTest(text):
                self.has(**more)
                self.refuses(code, text)
                self.halt.unlink(missing_ok=True)

    def test_right_before_migrations(self):
        ran = self.temp / 'migrated'
        for code, text, more in self.ROWS:
            with self.subTest(text):
                self.has()
                self.settings(verify_commands=self.then(**more), migrations={'globs': ['a.txt'], 'allowed_envs': ['test'], 'target_env': 'test', 'commands': {'test': f'touch "{ran}"'}})
                self.refuses(code, text)
                self.assertFalse(ran.exists(), 'no migration ran')
                self.halt.unlink(missing_ok=True)

    def test_the_migration_runs_when_nothing_is_wrong(self):
        ran = self.temp / 'migrated'
        self.has()
        self.settings(migrations={'globs': ['a.txt'], 'allowed_envs': ['test'], 'target_env': 'test', 'commands': {'test': f'touch "{ran}"'}})
        self.assertExit(0, self.gate())
        self.assertTrue(ran.exists())

    def test_the_wait_for_a_pipeline_holds_no_lock(self):
        self.has(status=['ci_still_running', 'ci_still_running', 'mergeable'])
        self.assertExit(0, self.gate(), 'waiting for the pipeline')
        self.assertEqual(self.sleeps.read_text().split('\n')[:-1], ['30 free'] * 2)
        self.assertEqual(len(self.merges), 1)

    def test_the_wait_ends(self):
        self.has(status='ci_still_running')
        self.refuses(10, 'forge-refused: pipeline_running')
        self.assertEqual(self.sleeps.read_text(), '30 free\n' * 60)

    def test_a_pipeline_that_fails_ends_the_wait(self):
        self.has(status=['ci_still_running', 'ci_must_pass'])
        self.refuses(10, 'forge-refused: pipeline ')

    def test_the_merge_call_is_refused_all_the_same(self):
        for status, more, code, text in ((405, {'status': 'draft_status'}, 10, 'forge-refused: draft'), (405, {'status': 'conflict'}, 5, 'conflict'),
                                         (405, {}, 10, 'forge-refused: refused'), (409, {'sha': 'b' * 40}, 6, 'head moved')):
            with self.subTest(answer=status, then=more):
                self.has(faults=[{'match': '/merge ', 'writes': True, 'set': {'change': 5, **more}, 'status': status, 'body': {'message': 'no'}}])
                self.assertExit(code, self.gate(), text)
                self.assertEqual(len(self.merges), 1)
                self.assertEqual(self.entry()['state'], 'opened')
                self.assertFalse(self.halt.exists())


class AuthorNotes(GateCase):
    def test_our_own_are_resolved_when_the_project_wants_it(self):
        mine = [note(1, AUTHOR_NOTE, 'robot', resolvable=True)]
        self.has(mine)
        self.assertExit(0, self.gate())
        self.assertFalse(self.entry()['notes'][0]['resolved'], 'and left open when it does not')
        self.has(mine, project={RESOLVED: True})
        self.assertExit(0, self.gate())
        self.assertTrue(self.entry()['notes'][0]['resolved'])

    def test_any_other_thread_is_left_alone(self):
        ours = note(1, AUTHOR_NOTE, 'robot', resolvable=True)
        for more in ([note(2, 'and this?', resolvable=True, discussion='d1')], [note(2, 'other', 'ann', resolvable=True)],
                     [note(2, 'a finding', 'robot', resolvable=True)], [note(2, AUTHOR_NOTE, 'ann', resolvable=True)]):
            with self.subTest(more[0]['body']):
                self.has([ours, *more], project={RESOLVED: True})
                self.refuses(10, 'forge-refused: threads')
                self.assertFalse(any(found['resolved'] for found in self.entry()['notes']))

    def test_what_stands_behind_them_refuses_before_they_are_touched(self):
        for behind, pipeline, code, text in ((['CONFLICT'], None, 5, 'conflict'), (['DRAFT_STATUS'], None, 10, 'draft'), (['CI_MUST_PASS'], 'failed', 10, 'pipeline '),
                                             (['CI_MUST_PASS'], 'running', 10, 'pipeline_running'), (['BRAND_NEW'], None, 79, 'does not know')):
            with self.subTest(behind=behind, pipeline=pipeline):
                self.has([note(1, AUTHOR_NOTE, 'robot', resolvable=True)], project={RESOLVED: True}, behind=behind, pipeline=pipeline)
                self.refuses(code, text)
                self.assertFalse(self.entry()['notes'][0]['resolved'])
                self.halt.unlink(missing_ok=True)


class SafetySix(GateCase):
    """docs/gitlab-forge/gitlab.md § 4. Three and four are in Approval."""

    def test_1_only_the_reviewed_commit(self):
        self.has()
        self.refuses(6, 'head moved', head='b' * 40)
        self.settings(verify_commands=self.then(sha='b' * 40))
        self.assertExit(6, self.gate(), 'head moved')
        self.assertEqual(self.merges, [])
        self.settings()
        self.has(faults=[{'match': '/merge ', 'writes': True, 'set': {'change': 5, 'state': 'merged', 'sha': 'b' * 40, 'squash_commit_sha': 'c' * 40}, 'down': True}])
        self.assertExit(79, self.gate())
        self.assertIn('not at the reviewed', self.halt.read_text())

    def test_2_a_merge_that_did_not_squash_stops_the_run(self):
        self.has(faults=[{'match': '/merge ', 'writes': True, 'status': 200, 'body': {'state': 'merged', 'sha': self.sha, 'squash': True, 'squash_commit_sha': None}}])
        self.assertExit(79, self.gate())
        self.assertIn('squash', self.halt.read_text())
        self.assertEqual(len(self.merges), 1)
        self.assertExit(79, self.gate())
        self.assertEqual(self.merges, [])

    def test_5_what_cannot_be_read_is_not_merged(self):
        self.has(diff='')
        self.refuses(7, 'human-gate: diff')
        self.has(files=[{'path': 'a.txt', 'additions': 1, 'deletions': 1}, {'path': 'lost.txt', 'additions': 900, 'deletions': 0}])
        self.refuses(7, 'human-gate: diff')
        self.settings(merge_policy={'default': 'human'})
        for match in ('raw_diffs', 'graphql', 'discussions', 'closes_issues', 'protected_branches', '/approvals'):
            with self.subTest(match):
                self.has(faults=[{'match': match, 'status': 500, 'body': 'oops'}])
                self.refuses(79)
                self.halt.unlink()

    def test_6_an_answer_that_is_lost(self):
        self.has(faults=[{'match': '/merge ', 'writes': True, 'after': True, 'down': True}])
        self.assertExit(0, self.gate(), 'response was lost')
        self.assertEqual(len(self.merges), 1)
        self.has(faults=[{'match': '/merge ', 'writes': True, 'down': True}])
        self.assertExit(79, self.gate())
        self.assertEqual(len(self.merges), 1)
        self.assertIn('outcome unknown', self.halt.read_text())


class Approval(GateCase):
    def setUp(self):
        super().setUp()
        self.settings(merge_policy={'default': 'human'})
        self.has()
        [self.request] = [line for line in self.refuses(7, 'human-gate').stdout.splitlines() if line.startswith('approval-request: ')]
        self.main = {'protected': [rule('main')]}  # Maintainers merge

    def ask(self, number=10, author='robot', body='', **more):
        return note(number, f'Reason tag: 🙋 needs you\n{body or self.request}', author, created_at=at(number), updated_at=at(number), **more)

    def done(self, number=20, author='li.na-2', body='done', **more):
        return note(number, body, author, **{'created_at': at(number), 'updated_at': at(number), **more})

    def approved(self, *notes, **more):
        self.has(notes, **{'project': self.main, **more})
        self.assertExit(0, self.gate())
        self.assertEqual(len(self.merges), 1)

    def waits(self, *notes, text='', **more):
        self.has(notes, **{'project': self.main, **more})
        return self.refuses(7, text)

    def test_a_person_who_may_merge_says_done(self):
        self.approved(self.ask(), self.done())
        self.approved(self.ask(), self.done(body='Done!', discussion='d10'))

    def test_who_may_merge_follows_the_branch_rule(self):
        self.waits(self.ask(), self.done(author='ann'))
        self.approved(self.ask(), self.done(author='ann'), project={'protected': [rule('main', 30, 40)]})
        self.approved(self.ask(), self.done(author='ann'), project={'protected': [rule('main'), rule('ma*', 30, 0)]})
        self.approved(self.ask(), self.done(author='ann'), project={})
        self.waits(self.ask(), self.done(author='guest'), project={})
        self.waits(self.ask(), self.done(author='ann'), project={'protected': [rule('main', [
            {'access_level': 40, 'deploy_key_id': None}, {'access_level': 30, 'deploy_key_id': 7}, {'access_level': 30, 'deploy_key_id': None, 'user_id': 9}])]})

    def test_a_bot_never_approves(self):
        for author in ('robot', 'helper'):
            self.waits(self.ask(), self.done(author=author))

    def test_an_edited_request_or_done(self):
        self.waits(self.ask(edited_by='li.na-2') | {'updated_at': at(15)}, self.done())
        self.waits(self.ask(), self.done(edited_by='ann', updated_at=at(25)))

    def test_a_reply_or_an_emoji_is_not_an_edit(self):
        self.approved(self.ask() | {'updated_at': at(20)}, self.done(discussion='d10', updated_at=at(30)))

    def test_the_button_does_not_count_and_the_gate_says_so(self):
        said = self.waits(self.ask(), pressed=['li.na-2'])
        self.assertIn('li.na-2 pressed Approve', said.stderr)
        self.approved(self.ask(), self.done(), pressed=['li.na-2'])

    def test_a_request_from_someone_who_is_no_developer(self):
        self.waits(self.ask(author='guest'), self.done())

    def test_done_must_answer_the_request(self):
        self.waits(self.done(number=5), self.ask())
        self.waits(self.ask(), note(12, 'Shall we keep the old name?', 'ann', created_at=at(12), updated_at=at(12)), self.done(discussion='d12'))
        self.waits(self.ask(), self.done(position={'new_path': 'a.txt', 'old_path': 'a.txt', 'new_line': 1, 'old_line': None}, resolvable=True))
        self.waits(self.ask(), self.done(system=True))

    def test_a_request_for_other_code_or_steps(self):
        value = json.loads(self.request.split(' ', 1)[1])
        for change_of in ({'head': 'b' * 40}, {'scope': 'b' * 64}, {'repo': 'team/app'}, {'pr': 6}):
            self.waits(self.ask(body='approval-request: ' + json.dumps({**value, **change_of})), self.done())

    def test_the_issue_with_the_number_of_the_change_is_another_thing(self):
        talk = [self.ask(), self.done()]
        self.approved(closes=[5], issues=[issue(5, notes=talk)])
        self.approved(closes=[7], issues=[issue(7, notes=talk)])
        self.approved(description='Closes #7', issues=[issue(7, notes=talk)])
        self.waits(issues=[issue(5, notes=talk)])
        self.waits(description='Closes other/app#7', issues=[issue(7, notes=talk)])
        self.waits(self.done(), closes=[5], issues=[issue(5, notes=[self.ask()])])

    def test_an_approval_that_is_withdrawn_during_verification(self):
        self.has([self.ask(), self.done()], project=self.main)
        self.settings(merge_policy={'default': 'human'}, verify_commands=self.then(
            [self.ask(), self.done(edited_by='li.na-2', updated_at=at(30))], project=self.main))
        self.refuses(7, 'approval changed')


if __name__ == '__main__':
    unittest.main()
