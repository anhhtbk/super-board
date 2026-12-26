#!/usr/bin/env python3
"""super-board-forge.py: which board a call means, how it is called, and the GitHub
adapter's run and repo verbs. Offline: gh is a recording fake."""
import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from forge_case import GITLAB, ForgeCase, ROOT  # noqa: E402

QUOTA = {'resources': {'graphql': {'remaining': 5000, 'reset': 1, 'limit': 5000, 'used': 0},
                       'core': {'remaining': 4870, 'reset': 1, 'limit': 5000, 'used': 130}}}
GQL_QUOTA = {'data': {'rateLimit': {'limit': 5000, 'remaining': 4120, 'used': 880, 'resetAt': '2026-01-01T00:00:00Z'}}}


def github(repo, **more):
    return {'repo': {'path': '.', 'remote': f'https://github.com/{repo}'}, **more}


class WhichBoard(ForgeCase):
    def name(self, *args, **options):
        return self.data('repo', 'get', '--fields', 'nameWithOwner', *args, **options)['nameWithOwner']

    def test_no_config_is_github_and_origin(self):
        self.assertEqual(self.name(), 'acme/app')
        self.assertEqual(self.calls(), [], 'naming the repo needs no network')

    def test_every_way_to_write_a_github_remote(self):
        for remote in ('git@github.com:acme/dot.name.git', 'ssh://git@github.com/acme/dot.name',
                       'https://user@github.com/acme/dot.name.git', 'https://github.com/acme/dot.name/', 'acme/dot.name'):
            self.run_cmd('git', 'remote', 'set-url', 'origin', remote, check=True)
            self.assertEqual(self.name(), 'acme/dot.name', remote)

    def test_a_remote_elsewhere_is_never_guessed(self):
        self.run_cmd('git', 'remote', 'set-url', 'origin', 'https://gitlab.example.com/acme/app', check=True)
        self.assertExit(66, self.forge('repo', 'get', '--fields', 'owner'), 'onboard')

    def test_explicit_config_wins(self):
        self.config('one', **github('acme/one'))
        two = self.config('two', **github('acme/two'))
        (self.root / '.claude/super-board/active').write_text('one\n')
        self.assertEqual(self.name('--config', two), 'acme/two')

    def test_active_wins_over_disagreeing_configs(self):
        self.config('one', **github('acme/one'))
        self.config('two', **github('acme/two'))
        (self.root / '.claude/super-board/active').write_text('two\n')
        self.assertEqual(self.name(), 'acme/two')

    def test_active_naming_no_config_is_an_error(self):
        self.config('one', **github('acme/one'))
        (self.root / '.claude/super-board/active').write_text('gone\n')
        self.assertExit(66, self.forge('repo', 'get'), 'config not found')

    def test_configs_that_agree_need_no_flag(self):
        self.config('one', **github('acme/one'))
        self.config('two', **github('Acme/One.git'))
        self.assertEqual(self.name(), 'acme/one')
        sub = self.root / 'src'
        sub.mkdir()
        self.assertEqual(self.name(cwd=sub), 'acme/one', 'found from a subfolder')

    def test_configs_that_disagree_ask_for_the_flag(self):
        self.config('one', **github('acme/one'))
        self.config('two', **github('acme/two'))
        self.assertExit(66, self.forge('repo', 'get'), '--config')
        self.config('two', **GITLAB)
        self.assertExit(66, self.forge('repo', 'get'), '--config')

    def test_config_from_a_pipe_is_read_once(self):
        text = json.dumps(github('acme/piped'))
        result = self.run_cmd('bash', '-c', 'python3 "$1" repo get --fields nameWithOwner --config <(printf %s "$2")',
                              'x', ROOT / 'scripts/super-board-forge.py', text)
        self.assertEqual(json.loads(result.stdout or '{}'), {'nameWithOwner': 'acme/piped'}, result.stderr)

    def test_bad_configs(self):
        for text, why in (('{', 'not valid JSON'), ('[]', 'not a JSON object'), ('{"forge": "gitea"}', 'gitea'),
                          ('{"forge": null}', 'None')):
            path = self.config('bad')
            path.write_text(text)
            self.assertExit(66, self.forge('repo', 'get', '--config', path), why)
        self.assertExit(66, self.forge('repo', 'get', '--config', self.root / 'none.json'), 'not found')

    def test_a_gitlab_board_passes_the_check_before_a_run(self):
        path = self.config('lab', **GITLAB, verify_commands=['true'], repo={'path': str(self.root)})
        ready = ROOT / 'scripts/super-board-verification-ready.py'
        self.assertExit(0, self.run_cmd('python3', ready, '--config', path))
        self.assertExit(0, self.forge('run', 'check'))

    def test_github_helpers_refuse_a_gitlab_board(self):
        path = self.config('lab', **GITLAB)
        read = ROOT / 'scripts/super-board-github-read.py'
        self.assertExit(64, self.run_cmd('python3', read, '--check'), 'super-board-forge.py run check')
        self.assertExit(64, self.run_cmd('python3', read, '--', 'issue', 'view', '1'), 'super-board-forge.py')
        card = ROOT / 'scripts/super-board-card.sh'
        self.assertExit(64, self.run_cmd('bash', card, '--config', path, 'move', '1', 'QA'), 'super-board-forge.py card move')
        self.assertExit(64, self.run_cmd('bash', card, '--config', path, 'items'), 'super-board-forge.py card list')
        self.assertEqual(self.calls(), [])


class Calling(ForgeCase):
    def test_wrong_calls_exit_64_and_send_nothing(self):
        for args in ((), ('repo',), ('repo', 'delete'), ('--config', 'x', 'repo', 'get'), ('repo', '--fields', 'owner'),
                     ('repo', 'get', '--fields', 'owner,stars'), ('repo', 'get', '--field', 'owner'),
                     ('repo', 'get', 'extra'), ('run', 'halt'), ('run', 'check', '--best-effort'),
                     ('run', 'check', '--fields', 'owner'), ('run', 'guard', 'many'),
                     ('repo', 'get', '--repo', '[object Object]'), ('repo', 'get', '--repo', 'app')):
            self.assertExit(64, self.forge(*args), '[forge]')
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.halt.exists())

    def test_calls_leave_no_bytecode_in_the_installed_folder(self):
        installed = self.temp / 'bin-copy'
        shutil.copytree(ROOT / 'scripts', installed, ignore=shutil.ignore_patterns('__pycache__'))
        env = {key: value for key, value in self.env.items() if key != 'PYTHONDONTWRITEBYTECODE'}
        for script, *args in (('super-board-forge.py', 'run', 'check'), ('super-board-status.py', '--help'),
                              ('super-board-approval.py', '--help'), ('super-board-setup.py', '--help'),
                              ('super-board-collect-state.py', '--help')):
            self.run_cmd(sys.executable, installed / script, *args, env=env)
            self.assertFalse((installed / '__pycache__').exists(), script)

    def test_python_callers_get_data_or_a_coded_error(self):
        code = ('import importlib.util, sys\n'
                's = importlib.util.spec_from_file_location("forge", sys.argv[1]); f = importlib.util.module_from_spec(s)\n'
                's.loader.exec_module(f)\n'
                'print(f.call("repo", "get", "--fields", "nameWithOwner")["nameWithOwner"])\n'
                'try: f.call("nope")\n'
                'except f.ForgeError as e: print(e.code)\n')
        result = self.run_cmd('python3', '-c', code, ROOT / 'scripts/super-board-forge.py')
        self.assertEqual(result.stdout, 'acme/app\n64\n', result.stderr)


class GitHubRun(ForgeCase):
    def test_repo_live_sends_the_two_lookups_scripts_make(self):
        self.rules({'match': ['.owner.login'], 'out': 'acme\n'}, {'match': ['.nameWithOwner'], 'out': 'acme/app\n'},
                   {'match': ['defaultBranchRef'], 'out': {'defaultBranchRef': {'name': 'main'}}})
        self.assertEqual(self.data('repo', 'get', '--live', '--fields', 'owner'), {'owner': {'login': 'acme'}})
        self.assertEqual(self.data('repo', 'get', '--live', '--fields', 'nameWithOwner'), {'nameWithOwner': 'acme/app'})
        self.assertEqual(self.data('repo', 'get', '--fields', 'defaultBranchRef'), {'defaultBranchRef': {'name': 'main'}})
        self.assertEqual(self.calls(), [
            ['repo', 'view', '--json', 'owner', '-q', '.owner.login'],
            ['repo', 'view', '--json', 'nameWithOwner', '--jq', '.nameWithOwner'],
            ['repo', 'view', 'acme/app', '--json', 'defaultBranchRef']])

    def test_guard_and_quota(self):
        self.rules({'match': ['rate_limit'], 'out': QUOTA}, {'match': ['rateLimit'], 'out': GQL_QUOTA})
        self.assertExit(0, self.forge('run', 'guard', '200'))
        quota = [['api', 'rate_limit'], ['api', 'graphql', '-f', 'query=query{rateLimit{limit remaining used resetAt}}']]
        self.assertEqual(self.calls(), quota)
        self.assertEqual(self.forge('run', 'quota').stdout, 'gh-quota-on-exit: graphql=4120/5000 rest=4870/5000\n')
        self.assertEqual(self.calls(), quota)

    def test_guard_stops_when_halted(self):
        self.forge('run', 'halt', 'stop')
        self.assertExit(79, self.forge('run', 'guard'))
        self.assertEqual(self.calls(), [])

    def test_resume_reruns_the_failed_read(self):
        self.rules({'match': ['repo view'], 'rc': 1, 'err': 'HTTP 503', 'times': 4}, {'match': ['repo view'], 'out': 'acme'},
                   {'match': ['rate_limit'], 'out': QUOTA})
        self.assertExit(79, self.forge('repo', 'get', '--live', '--fields', 'owner'))
        self.rules({'match': ['repo view'], 'out': 'acme'}, {'match': ['rate_limit'], 'out': QUOTA})
        self.calls()
        self.assertExit(0, self.forge('run', 'resume'))
        self.assertEqual(self.calls(), [['repo', 'view', '--json', 'owner', '-q', '.owner.login'], ['api', 'rate_limit']])
        self.assertFalse(self.halt.exists())

    def test_an_unclear_write_needs_a_person(self):
        self.forge('run', 'halt', 'comment outcome unknown')
        self.assertExit(79, self.forge('run', 'resume'), 'manual')
        self.assertTrue(self.halt.exists())

    def test_resume_takes_a_corrected_read(self):
        self.rules({'match': ['repo view'], 'rc': 1, 'err': 'HTTP 404'})
        self.assertExit(79, self.forge('repo', 'get', '--live', '--fields', 'owner'))
        self.rules({'match': ['repo view acme/app'], 'out': 'acme'}, {'match': ['rate_limit'], 'out': QUOTA})
        self.assertExit(0, self.forge('run', 'resume', '--kind', 'scalar', '--', 'repo', 'view', 'acme/app', '--jq', '.owner.login'))
        self.assertFalse(self.halt.exists())

    def test_what_agents_send(self):
        """The commands behind the verbs only prose calls. REST where it can do the job: it spends no GraphQL points."""
        (self.root / 'b.md').write_text('hi', encoding='utf-8')
        rest = {'match': ['{id, url: .html_url}'], 'out': {'id': 9, 'url': 'u'}}
        shape = ['--input', '-', '--jq', '{id, url: .html_url}']
        head = 'a' * 40

        def sends(command, *arguments, stdin=None, out=None):
            self.rules(rest, {'match': [], 'out': out or ''})
            self.assertExit(0, self.forge(*command.split(), *arguments))
            [call] = self.calls()
            if stdin is not None:
                self.assertEqual(json.loads(call.pop()['stdin']), stdin)
            return call

        self.assertEqual(sends('change create --draft --base dev --head b --title', 'T', '--body-file', 'b.md', '--label', 'a', '--label', 'b',
                               out='https://github.com/acme/app/pull/3\n'),
                         ['pr', 'create', '--draft', '--base', 'dev', '--head', 'b', '--title', 'T', '--body-file', 'b.md', '--label', 'a', '--label', 'b'])
        self.assertEqual(sends('change ready 3'), ['pr', 'ready', '3'])
        self.assertEqual(sends('change resolve 3 T1')[-2:], ['-F', 'threadId=T1'])
        self.assertEqual(sends('issue edit 3 --title', 'T', '--body-file', 'b.md'), ['issue', 'edit', '3', '--title', 'T', '--body-file', 'b.md'])
        self.assertEqual(sends('issue close 3', stdin={'state': 'closed', 'state_reason': 'completed'}),
                         ['api', '-X', 'PATCH', 'repos/{owner}/{repo}/issues/3', *shape])
        sends('issue close 3 --dropped', stdin={'state': 'closed', 'state_reason': 'not_planned'})
        for noun in ('issue', 'change'):
            self.assertEqual(sends(f'{noun} comment 3 --body-file b.md', stdin={'body': 'hi'}),
                             ['api', '-X', 'POST', 'repos/{owner}/{repo}/issues/3/comments', *shape])
            self.assertEqual(sends(f'{noun} comment 3 --body-file b.md --edit https://github.com/acme/app/pull/3#issuecomment-77', stdin={'body': 'hi'}),
                             ['api', '-X', 'PATCH', 'repos/{owner}/{repo}/issues/comments/77', *shape])
        note = f'change note 3 --path a.txt --sha {head} --body-file b.md'
        self.assertEqual(sends(note, stdin={'body': 'hi', 'path': 'a.txt', 'commit_id': head, 'subject_type': 'file'}),
                         ['api', '-X', 'POST', 'repos/{owner}/{repo}/pulls/3/comments', *shape])
        sends(note + ' --line 4 --start-line 2 --side old', stdin={'body': 'hi', 'path': 'a.txt', 'commit_id': head, 'line': 4, 'side': 'LEFT',
                                                                    'start_line': 2, 'start_side': 'LEFT'})
        self.assertEqual(sends('change note 3 --edit 77 --body-file b.md', stdin={'body': 'hi'}),
                         ['api', '-X', 'PATCH', 'repos/{owner}/{repo}/pulls/comments/77', *shape])
        self.assertEqual(sends('issue list --label bug --fields number', out='[]')[-4:], ['--label', 'bug', '--json', 'number'])
        self.assertEqual(sends('change list --state merged --search', 'slow in:title', '--fields', 'number', out='[]')[-4:],
                         ['--search', 'slow in:title', '--json', 'number'])


if __name__ == '__main__':
    unittest.main()
