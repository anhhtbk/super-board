#!/usr/bin/env python3
"""Getting on a GitLab board: board inspect, the bot and its token. Offline:
tests/fixtures/fake_glab.py is the GitLab."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from fake_glab import rule, world  # noqa: E402
from forge_case import GITLAB, ROOT, ForgeCase  # noqa: E402

URL, PROJECT, BOT = GITLAB['gitlab']['url'], GITLAB['gitlab']['project'], 'app-super-board'
LABELS = [f'status::{name}' for name in ('backlog', 'ready', 'building', 'qa', 'review', 'blocked', 'done')] + ['dropped', 'feature', 'bug', 'qa']


def in_days(number):
    return (datetime.now(timezone.utc).date() + timedelta(days=number)).isoformat()


def token(user, days=300, scopes=('api',), **more):
    return {'user': user, 'scopes': list(scopes), 'expires_at': in_days(days), **more}


class AccessCase(ForgeCase):
    def setUp(self):
        super().setUp()
        self.run_cmd('git', 'remote', 'set-url', 'origin', f'{URL}/{PROJECT}.git', check=True)
        # git asks the server over HTTP: this stands in for the answer.
        self.heads = self.temp / 'heads'
        real = self.run_cmd('which', 'git').stdout.strip()
        (self.bin / 'git').write_text(f'#!/bin/sh\ncase " $* " in *" ls-remote "*) cat "{self.heads}" >&2; exit "$(test -s "{self.heads}" && echo 128 || echo 0)";; esac\nexec "{real}" "$@"\n')
        (self.bin / 'git').chmod(0o755)
        self.heads.write_text('')

    def with_user(self, name='ann', level=40, days=300, config=(), **state):
        """A board without a bot, all in order."""
        self.config('lab', **{**GITLAB, 'base_branch': 'main', **dict(config)})
        self.put(name, {'': token(name, days)}, users={'ann': {'id': 1, 'bot': False, 'level': level}}, **state)

    def with_bot(self, level=30, days=300, config=(), bot=(), **state):
        """A board with its bot, all in order. ann set it up."""
        self.config('lab', **{**GITLAB, 'base_branch': 'main', 'notifications': {'bot_identity': BOT}, **dict(config)})
        self.token('glpat-bot')
        users = {'ann': {'id': 1, 'bot': False, 'level': 40}, BOT: {'id': 2, 'bot': True, 'level': level, 'service': True}}
        self.put('ann', {'': token('ann'), 'glpat-bot': {**token(BOT, days), **dict(bot)}}, users=users, **state)

    def put(self, me, tokens, **state):
        state.setdefault('labels', LABELS)
        state['project'] = {'path': PROJECT, 'default_branch': 'main', 'protected': [rule('main', merge=30)], **state.get('project', {})}
        self.gitlab(world(me=me, tokens=tokens, **state))

    def now(self):
        return json.loads(self.gitlab_file.read_text())

    def finds(self, check, problem, fix, *flags):
        """board inspect stops with exactly this one problem, and writes no halt file."""
        result = self.forge('board', 'inspect', *flags)
        self.assertExit(66, result)
        report = json.loads(result.stdout)
        self.assertEqual([found['check'] for found in report['problems']], [check], result.stderr)
        self.assertIn(problem, report['problems'][0]['problem'])
        self.assertIn(fix, report['problems'][0]['fix'])
        self.assertIn(problem, result.stderr)
        self.assertFalse(self.halt.exists())
        return report

    def token_path(self):
        return self.home / '.config/super-board/gitlab.example.com%2Fgroup%2Fteam%2Fapp.token'


class Access(AccessCase):
    """The checks of onboard step 2: the first failure ends them, and says how to fix it."""

    def test_all_in_order(self):
        self.with_user()
        for flags in ((), ('--access',)):
            report = self.data('board', 'inspect', *flags)
            self.assertEqual((report['login'], report['role'], report['can_create_bot'], report['problems'], report['warnings'], report['advice']),
                             ('ann', 'maintain', True, [], [], []))
        self.with_bot()
        report = self.data('board', 'inspect')
        self.assertEqual((report['login'], report['role'], report['merge_role'], report['can_create_bot'], report['expires_at']), (BOT, 'write', 'write', False, in_days(300)))

    def test_it_only_reads(self):
        self.with_bot()
        before = self.now()
        self.data('board', 'inspect')
        self.assertEqual(self.now(), before)
        self.assertEqual([call for call in self.calls() if '-X' in call], [])

    def test_glab(self):
        self.with_user(glab='1.138.2')
        self.finds('glab', '1.138.2', 'install or update glab', '--access')
        self.assertEqual(self.calls(), [])
        (self.bin / 'glab').unlink()
        self.env['PATH'] = f'{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin'
        self.finds('glab', 'this is none', 'install or update glab')

    def test_an_address_that_does_not_answer(self):
        self.with_user(faults=[{'down': True}])
        self.finds('answer', 'connection refused', 'gitlab.url', '--access')
        self.assertEqual(len(self.calls()), 3)
        self.with_user(faults=[{'status': 404, 'body': '<html>'}])
        self.finds('url', 'does not answer like a GitLab', 'gitlab.url', '--access')

    def test_an_old_gitlab(self):
        self.with_user(version='19.6.4-ce.0')
        self.finds('gitlab', '19.6.4', 'update it', '--access')

    def test_nobody_is_logged_in(self):
        self.with_user()
        self.put(None, {})
        report = self.finds('login', 'missing, wrong or revoked', '! glab auth login --hostname gitlab.example.com --api-protocol https', '--access')
        self.assertEqual(report['login'], None)

    def test_a_login_that_the_keyring_lost(self):
        self.with_user(faults=[{'down': True, 'stderr': 'ERROR\n\n  the token for "gitlab.example.com" is missing from the operating system keyring;\n  run `glab auth login --hostname\n  gitlab.example.com` to re-authenticate.'}])
        self.finds('login', 'has lost its login', '! glab auth login --hostname gitlab.example.com', '--access')

    def test_a_token_without_the_scope(self):
        self.with_user()
        self.put('ann', {'': token('ann', scopes=['read_user'])}, users={'ann': {'id': 1, 'bot': False, 'level': 40}})
        self.finds('scope', 'no scope api', 'glab auth login', '--access')

    def test_an_oauth_login_has_no_scope_to_read(self):
        self.with_user(faults=[{'match': 'personal_access_tokens/self', 'status': 400, 'body': {'message': '400 Bad request - This endpoint requires token type to be a personal access token'}}])
        self.assertEqual(self.data('board', 'inspect')['expires_at'], None)

    def test_the_project(self):
        self.with_user(project={'path': 'group/other'})
        self.finds('project', f'finds no project {PROJECT}', 'gitlab.project', '--access')
        self.with_user(project={'path': 'group/new-name', 'renamed_from': PROJECT})
        self.finds('setup', 'was renamed to group/new-name', '', '--access')

    def test_the_role(self):
        self.with_user(level=20)
        self.finds('role', 'less than a Developer', 'ask a Maintainer', '--access')
        self.with_bot(level=0)
        self.finds('role', 'less than a Developer', 'auth bot', '--access')

    def test_an_admin_needs_no_membership(self):
        self.with_user(level=0)
        state = self.now()
        state['users']['ann']['admin'] = True
        self.gitlab(state)
        self.assertEqual(self.data('board', 'inspect')['role'], 'admin')

    def test_a_certificate_has_its_own_message(self):
        self.with_user(faults=[{'down': True, 'stderr': 'x509: certificate signed by unknown authority'}])
        report = self.finds('setup', 'is not trusted', '')
        self.assertIn(f'git config --global http.{URL}/.sslCAInfo <file>', report['problems'][0]['problem'])

    def test_two_configs_for_one_project(self):
        self.with_user()
        twin = self.config('twin', **GITLAB)
        self.finds('config', 'twin.json', 'keep one', '--config', str(twin.with_name('lab.json')))
        # A copy that onboard is about to save is the same board.
        staged = self.root / 'staged/lab.json'
        staged.parent.mkdir()
        staged.write_text(json.dumps(GITLAB))
        twin.unlink()
        self.data('board', 'inspect', '--config', str(staged))

    def test_github_has_no_full_check(self):
        self.config('lab', repo={'remote': 'https://github.com/acme/app'})
        for flags in ((), ('--access',)):
            self.assertExit(64, self.forge('board', 'inspect', *flags), '--columns')
        self.assertExit(66, self.forge('auth', 'bot'), 'not fully supported')
        self.assertEqual(self.calls(), [])


class Board(AccessCase):
    """What a run needs beyond the access."""

    def test_labels(self):
        self.with_user(labels=LABELS[1:-1])
        self.finds('labels', 'status::backlog, qa', 'board setup')
        self.data('board', 'inspect', '--access')

    def test_never_squash_blocks(self):
        self.with_user(project={'squash_option': 'never'})
        self.finds('squash', 'never squashes', f'{URL}/{PROJECT}/-/settings/merge_requests')

    def test_another_merge_method_is_advice(self):
        self.with_user(project={'merge_method': 'ff'})
        [advice] = self.data('board', 'inspect')['advice']
        self.assertIn('the merge method is ff', advice)

    def test_who_may_merge(self):
        for protected, needed, fix in (([rule('main', merge=40)], 'maintain', 'auth bot --maintainer'), ([rule('main', merge=60, push=0)], None, 'pick another base_branch')):
            self.with_bot(project={'protected': protected})
            report = self.finds('merge', 'may not merge into main', fix)
            self.assertIn('merge_policy.default', report['problems'][0]['fix'])
            self.assertEqual(report['merge_role'], needed)
            self.with_bot(project={'protected': protected}, config={'merge_policy': {'default': 'human'}})
            self.assertEqual(self.data('board', 'inspect')['merge_role'], needed)
        self.with_user(level=30, project={'protected': [rule('main', merge=40)]})
        self.finds('merge', 'may not merge into main', 'give ann the role Maintainer')
        self.with_bot(level=40, project={'protected': [rule('main', merge=40)]})
        self.data('board', 'inspect')

    def test_problems_come_together(self):
        self.with_user(labels=[], project={'squash_option': 'never'})
        result = self.forge('board', 'inspect')
        self.assertExit(66, result)
        self.assertEqual([found['check'] for found in json.loads(result.stdout)['problems']], ['labels', 'squash'])


class BotChecks(AccessCase):
    def test_expired(self):
        self.with_bot(bot={'dead': 'expired'})
        self.finds('login', f'the token of {BOT} for {URL} has expired', 'auth bot')
        self.with_bot(bot={'dead': 'revoked'})
        self.finds('login', 'missing, wrong or revoked', 'auth bot')

    def test_wrong_identity(self):
        self.with_bot(bot={'user': 'ann'})
        self.finds('identity', f'is of ann, but the config names {BOT}', '/super-board onboard')

    def test_no_token_file(self):
        self.with_bot()
        self.token_path().unlink()
        self.finds('setup', 'no usable token', '')

    def test_less_than_a_month(self):
        self.with_bot(days=29)
        [warning] = self.data('board', 'inspect')['warnings']
        self.assertIn('in 29 days', warning)
        self.assertIn('auth renew', warning)
        self.with_bot(days=30)
        self.assertEqual(self.data('board', 'inspect')['warnings'], [])
        self.with_user(days=3)
        [warning] = self.data('board', 'inspect')['warnings']
        self.assertIn('glab auth login', warning)

    def test_git_over_http(self):
        self.with_bot()
        self.heads.write_text('remote: Git access over HTTP is not allowed\nfatal: unable to access: The requested URL returned error: 403')
        self.finds('git', 'Git access over HTTP is not allowed', 'turned on')
        self.heads.write_text("fatal: unable to access 'x': SSL certificate problem: self signed certificate")
        self.finds('git', 'does not trust the certificate', 'sslCAInfo')
        self.with_user()  # who pushes the way they always do
        self.data('board', 'inspect')


class MakeBot(AccessCase):
    def new(self, level=40, **state):
        self.config('lab', **{**GITLAB, 'notifications': {'bot_identity': BOT}})
        self.put('ann', {'': token('ann')}, users={'ann': {'id': 1, 'bot': False, 'level': level}}, **state)

    def writes(self):
        return [f'{call[3]} {call[4].removeprefix("projects/group%2Fteam%2Fapp/")}' for call in self.calls() if '-X' in call]

    def test_twice_makes_one(self):
        self.new()
        made = self.forge('auth', 'bot')
        self.assertExit(0, made)
        self.assertEqual(json.loads(made.stdout), {'username': BOT, 'created': True, 'role': 'write', 'expires_at': in_days(365), 'token_file': str(self.token_path())})
        self.assertEqual(self.writes(), ['POST service_accounts', 'POST members', 'POST service_accounts/101/personal_access_tokens'])
        self.assertEqual(self.token_path().read_text(), 'glpat-made-1\n')
        self.assertEqual(stat.S_IMODE(self.token_path().stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.token_path().parent.stat().st_mode), 0o700)
        again = self.forge('auth', 'bot')
        self.assertEqual(json.loads(again.stdout), {**json.loads(made.stdout), 'created': False})
        self.assertEqual(self.writes(), [])
        self.assertNotIn('glpat', made.stdout + made.stderr + again.stdout + again.stderr)
        self.assertEqual([path.name for path in self.token_path().parent.iterdir()], [self.token_path().name])
        self.assertEqual(self.data('board', 'inspect')['login'], BOT)

    def test_a_new_token_for_the_same_bot(self):
        for lost in ({'dead': 'expired'}, {'dead': 'revoked'}, {'user': 'ann'}, {'expires_at': in_days(12)}):
            self.with_bot(bot=lost)
            self.calls()
            self.assertEqual(self.data('auth', 'bot')['created'], False)
            self.assertEqual(self.writes(), ['POST service_accounts/2/personal_access_tokens'])
            self.assertEqual(self.token_path().read_text(), 'glpat-made-2\n')
        self.with_bot()
        self.token_path().unlink()  # another machine
        self.data('auth', 'bot')
        self.assertEqual(self.token_path().read_text(), 'glpat-made-2\n')

    def test_the_role_is_raised_and_never_lowered(self):
        self.with_bot()
        self.assertEqual(self.data('auth', 'bot', '--maintainer')['role'], 'maintain')
        self.assertEqual(self.writes(), ['PUT members/2'])
        self.assertEqual(self.data('auth', 'bot')['role'], 'maintain')
        self.assertEqual(self.writes(), [])

    def test_only_a_maintainer_can(self):
        self.new(level=30)
        self.assertExit(66, self.forge('auth', 'bot'), 'only a Maintainer')
        self.assertEqual(self.writes(), [])

    def test_a_username_that_is_taken(self):
        self.new()
        state = self.now()
        state['users'][BOT] = {'id': 9, 'bot': False, 'level': 0}
        self.gitlab(state)
        self.assertExit(69, self.forge('auth', 'bot'), 'is taken')

    def test_a_config_without_a_bot(self):
        self.with_user()
        for verb in ('bot', 'renew'):
            self.assertExit(64, self.forge('auth', verb), BOT)
        self.assertEqual(self.calls(), [])

    def test_a_token_that_could_not_be_kept_is_not_asked_for(self):
        self.new()
        (self.home / '.config').write_text('a file, so no folder can be made in it')
        self.assertExit(66, self.forge('auth', 'bot'), 'No token was asked for')
        self.assertEqual(self.writes(), ['POST service_accounts', 'POST members'])

    def test_an_answer_that_was_lost_leaves_no_halt_file(self):
        self.new(faults=[{'match': 'POST projects/group%2Fteam%2Fapp/service_accounts', 'after': True, 'down': True, 'times': 1}])
        self.assertExit(69, self.forge('auth', 'bot'))
        self.assertFalse(self.halt.exists())
        self.assertEqual(self.data('auth', 'bot')['created'], False)

    def test_the_users_own_token_is_never_the_bots(self):
        self.with_bot(bot={'dead': 'expired'})
        self.data('auth', 'bot')
        used = {(call[3] if '-X' in call else 'GET', call[-1]['env'].get('GITLAB_TOKEN')) for call in self.calls()}
        self.assertEqual(used, {('GET', None), ('GET', 'glpat-bot'), ('POST', None)})


class Renew(AccessCase):
    def test_the_new_token_replaces_the_old(self):
        self.with_bot(days=5)
        result = self.forge('auth', 'renew')
        self.assertExit(0, result)
        self.assertEqual(json.loads(result.stdout), {'username': BOT, 'expires_at': in_days(365), 'token_file': str(self.token_path())})
        [call] = self.calls()
        self.assertEqual((call[3:5], json.loads(call[-1]['stdin'])), (['POST', 'personal_access_tokens/self/rotate'], {'expires_at': in_days(365)}))
        self.assertEqual((self.token_path().read_text(), stat.S_IMODE(self.token_path().stat().st_mode)), ('glpat-made-2\n', 0o600))
        self.assertNotIn('glpat', result.stdout + result.stderr)
        self.assertEqual(self.data('board', 'inspect')['warnings'], [])

    def test_not_while_the_board_runs(self):
        self.with_bot()
        for name in ('inflight/workflow-wave.lock', 'inflight/issue-4-build.lock', 'codex-wave.pid'):
            path = self.root / '.claude/super-board' / name
            path.parent.mkdir(exist_ok=True)
            path.write_text('x')
            self.assertExit(69, self.forge('auth', 'renew'), name)
            path.unlink()
        self.assertEqual(self.calls(), [])

    def test_after_a_lost_answer_the_old_token_is_not_used_again(self):
        for fault in ({'after': True, 'down': True}, {'status': 500}, {'status': 200, 'body': {'id': 1}}):
            self.with_bot(faults=[{'match': 'rotate', **fault}])
            self.calls()
            self.assertExit(69, self.forge('auth', 'renew'), 'auth bot')
            self.assertEqual(len(self.calls()), 1)
            self.assertFalse(self.token_path().exists())
            self.assertFalse(self.halt.exists())

    def test_a_refusal_keeps_the_token(self):
        self.with_bot(faults=[{'match': 'rotate', 'status': 422, 'body': {'message': 'Expiration date must be before 2027-01-01'}}])
        self.assertExit(69, self.forge('auth', 'renew'), 'Expiration date')
        self.assertEqual(self.token_path().read_text(), 'glpat-bot')
        self.with_bot(bot={'dead': 'expired'})
        self.assertExit(66, self.forge('auth', 'renew'), 'auth bot')


class Run(AccessCase):
    """The headless runner looks before it starts; the wave run is told to in run-workflow.md."""

    def start(self, **state):
        self.with_bot(config={'worker_backend': 'claude-p', 'verify_commands': ['true']}, **state)
        # Someone else's wave: the first thing the runner stops for after its checks.
        wave = self.root / '.claude/super-board/inflight/workflow-wave.lock'
        wave.parent.mkdir(exist_ok=True)
        wave.write_text('SLUG=lab')
        self.env['SB_UNFINISHED_GITLAB'] = '1'
        return self.run_cmd('bash', ROOT / 'scripts/super-board-run.sh', 'lab')

    def test_a_board_with_a_problem_does_not_start(self):
        result = self.start(project={'squash_option': 'never'})
        self.assertExit(66, result, 'never squashes')
        self.assertNotIn('workflow-wave.lock', result.stdout + result.stderr)

    def test_warnings_do_not_stop_it(self):
        result = self.start(days=3)
        self.assertIn('⚠️  the token of app-super-board ends on', result.stderr)
        self.assertIn('workflow-wave.lock', result.stdout + result.stderr)

    def test_a_worker_is_not_told_how_to_make_a_bot(self):
        for lane in ('build', 'qa', 'review'):
            said = self.forge('help', '--lane', lane).stdout
            self.assertNotIn('auth bot', said)
            self.assertNotIn('auth renew', said)


if __name__ == '__main__':
    unittest.main()
