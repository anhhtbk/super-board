#!/usr/bin/env python3
"""A board that several machines share, against a real GitLab. By hand only, and only when asked for: see README.md.
Offline, the same rules are tested by tests/test_lock_*.py, test_ownership.py, test_wave_claim.py and test_merge_lock.py."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unittest
from urllib.parse import quote, urlsplit

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / 'fixtures')]

NEEDS = '''This test writes to a real GitLab. It needs, all set by you:
  SB_LIVE_SHARED=1      yes, run it
  SB_LIVE_GITLAB_URL    a disposable GitLab CE, like http://localhost:8929
  SB_LIVE_GROUP         a group on it in which your glab login may create a project
  SB_LIVE_REMOTE=1      only when that server is not on this machine
  glab and git 2.31 or newer
It makes one project there, sb-live-<random>, and two bots in it, and deletes that project at the end.'''


def refusal(env):
    """Why this may not run, or None. Asked before anything is sent."""
    if env.get('SB_LIVE_SHARED') != '1':
        return 'SB_LIVE_SHARED=1 is not set'
    for name in ('SB_LIVE_GITLAB_URL', 'SB_LIVE_GROUP'):
        if not env.get(name):
            return f'{name} is not set'
    try:
        parts = urlsplit(env['SB_LIVE_GITLAB_URL'])
        host = (parts.port, (parts.hostname or '').rstrip('.'))[1]  # .port says no to a bad one
    except ValueError:
        host = ''
    if not host or parts.scheme not in ('http', 'https') or '@' in parts.netloc:
        return 'SB_LIVE_GITLAB_URL is not an address like http://localhost:8929, without a user in it'
    if host == 'gitlab.com' or host.endswith('.gitlab.com'):
        return 'gitlab.com is no disposable GitLab'
    if not re.fullmatch(r'localhost|::1|127\.[0-9.]+', host) and env.get('SB_LIVE_REMOTE') != '1':
        return f'{host} is not on this machine; SB_LIVE_REMOTE=1 says that it is a GitLab for tests'
    if not shutil.which('glab'):
        return 'glab is not installed'
    git = shutil.which('git') and re.search(r'(\d+)\.(\d+)', subprocess.run(['git', '--version'], capture_output=True, text=True).stdout)
    if not git or (int(git[1]), int(git[2])) < (2, 31):
        return 'git 2.31 or newer is not installed'


WHY = refusal(os.environ)
if WHY and __name__ == '__main__':
    print(f'Not run: {WHY}.\n{NEEDS}', file=sys.stderr)
    sys.exit(64)
if WHY:
    raise RuntimeError(f'Not run: {WHY}.\n{NEEDS}')

from gitlab_case import ROOT, URL, LiveCase, api  # noqa: E402
from owner_case import FREE, Session, forge, lock, new_id  # noqa: E402

ROUNDS = 20
LOCKS = 'sb-lock/v1/'


class Machine:
    """One clone with its own HOME, bot and identity. Its session stands in for the Claude session that claims."""

    def __init__(self, case, name, bot, home, token):
        self.case, self.bot, self.root, self.claims = case, bot, case.temp / f'{name}-clone', []
        parts = urlsplit(URL)
        (home / '.netrc').write_text(f'machine {parts.hostname} login oauth2 password {token}\n')
        (home / '.netrc').chmod(0o600)
        self.env = {**case.env, 'HOME': str(home), 'SB_GITHUB_HALT_FILE': str(case.temp / f'halt-{name}'), 'GIT_TERMINAL_PROMPT': '0'}
        lock.make_worker(forge, next((home / '.config/super-board').glob('*.token')).with_suffix('.worker.json'), bot=bot)
        self.root.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', bot)
        self.git('config', 'user.email', f'{bot}@example.com')
        self.git('remote', 'add', 'origin', f'{URL}/{case.name}.git')
        self.git('config', '--add', 'remote.origin.fetch', '^refs/heads/sb-lock/*')
        self.git('fetch', '-q', 'origin')
        self.git('checkout', '-q', '--detach', 'origin/main')
        self.board = self.root / '.claude/super-board/configs/live.json'
        self.board.parent.mkdir(parents=True)

    def git(self, *args):
        result = subprocess.run(['git', *map(str, args)], cwd=self.root, env=self.env, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f'git {args[0]}: {result.stderr}')
        return result.stdout.strip()

    def forge(self, *args, config=None):
        return self.session.run(sys.executable, ROOT / 'scripts/super-board-forge.py', *args, '--config', config or self.board)

    def data(self, *args, config=None):
        result = self.forge(*args, config=config)
        self.case.assertExit(0, result)
        return json.loads(result.stdout)

    def take(self, number, column='Ready', stage='build', *more):
        result = self.forge('claim', 'take', number, '--run', new_id(), '--stage', stage, '--column', column, *more)
        if result.returncode == 0:
            self.claims.append(json.loads(result.stdout)['config'])
        return result

    def claim(self, *args):
        result = self.take(*args)
        self.case.assertExit(0, result)
        return json.loads(result.stdout)

    def leave(self):
        """Give back what this machine took, and nothing by name: a release deletes only a lock that is still its own."""
        for config in self.claims:
            if Path(config).exists():
                self.forge('claim', 'merge-end', config=config)
                self.forge('claim', 'release', config=config)
        self.claims = []
        self.session.end()


class Shared(LiveCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        api('DELETE', f'{cls.path}/protected_branches/main')
        api('POST', f'{cls.path}/protected_branches', name='main', push_access_level=40, merge_access_level=30)
        # lock recover works with the login of the person, which glab keeps outside the HOME of a machine.
        folders = (os.environ.get('GLAB_CONFIG_DIR'), Path.home() / '.config/glab-cli', Path.home() / 'Library/Application Support/glab-cli')
        kept = next((folder for folder in folders if folder and Path(folder).is_dir()), None)
        if kept:
            cls.env['GLAB_CONFIG_DIR'] = str(kept)
        other, home, token = cls.make_bot('robot-b')
        cls.a, cls.b = cls.machines = Machine(cls, 'a', cls.bot, cls.home, cls.token), Machine(cls, 'b', other, home, token)
        for machine in cls.machines:
            if (Path.home() / 'Library').is_dir():  # macOS looks for the keychain with glab's token here
                (Path(machine.env['HOME']) / 'Library').symlink_to(Path.home() / 'Library')
            machine.board.write_text(json.dumps({
                'forge': 'gitlab', 'gitlab': {'url': URL, 'project': cls.name}, 'notifications': {'bot_identity': cls.bot}, 'worker_backend': 'workflow', 'max_workers': 2,
                'base_branch': 'main', 'repo': {'path': str(machine.root)}, 'verify_commands': ['true'], 'merge_policy': {'default': 'auto'},
                'distributed': {'enabled': True, 'protocol': 1, 'heartbeat_seconds': 30, 'stale_after_seconds': 90, 'bots': [cls.bot, other]}}))

    def setUp(self):
        for machine in self.machines:
            machine.case, machine.session = self, Session(machine.env, machine.root, self.temp)
            self.addCleanup(machine.leave)

    def card(self, title='card', column='ready'):
        return api('POST', f'{self.path}/issues', title=title, description=FREE, labels=f'status::{column}')['iid']

    def locks(self):
        """The lock branches, as GitLab shows them."""
        found = api('GET', f'{self.path}/repository/branches?per_page=100&search={quote("^sb-lock/", safe="")}')
        return sorted(branch['name'] for branch in found)

    def assigned(self, number):
        return [user['username'] for user in api('GET', f'{self.path}/issues/{number}')['assignees']]

    def together(self, *actions):
        with ThreadPoolExecutor(len(actions)) as pool:
            return [run.result() for run in [pool.submit(action) for action in actions]]

    def built(self, machine, title):
        """(issue, change, sha, claim config): a card this machine holds, with work pushed and a change open."""
        number = self.card(title)
        config = machine.claim(number)['config']
        machine.git('checkout', '-q', '-b', f'issue-{number}-{title}', 'origin/main')
        (machine.root / f'{title}.txt').write_text('work\n')
        machine.git('add', f'{title}.txt')
        machine.git('commit', '-q', '-m', title)
        machine.data('change', 'push', config=config)
        (machine.root / 'b.md').write_text(f'Closes #{number}\n')
        change = machine.data('change', 'create', '--title', f'Add {title}', '--body-file', 'b.md', config=config)['number']
        return number, change, machine.git('rev-parse', 'HEAD'), config

    def test_both_bots_can_hold_a_lock(self):
        for machine in self.machines:
            said = machine.data('lock', 'probe', '--apply')
            self.assertEqual((said['state'], said['steps']), ('RELEASED', ['create', 'read', 'renew', 'delete']))
        self.assertEqual(self.locks(), [])

    def test_one_winner_in_every_race(self):
        wins = {machine.bot: 0 for machine in self.machines}
        for turn in range(ROUNDS):
            number = self.card()
            results = self.together(*(lambda machine=machine: machine.take(number) for machine in self.machines))
            self.assertEqual(sorted(result.returncode for result in results), [0, 11], f'round {turn}: {[result.stderr for result in results]}')
            winner = self.machines[[result.returncode for result in results].index(0)]
            self.assertEqual((self.assigned(number), self.locks()), ([winner.bot], [f'{LOCKS}issue-{number}']))
            winner.data('claim', 'release', config=winner.claims.pop())
            self.assertEqual((self.assigned(number), self.locks()), ([], []))
            wins[winner.bot] += 1
        print(f'locks: {ROUNDS} races, one winner in each ({" and ".join(map(str, wins.values()))})')

    def test_two_cards_at_once_and_each_writes_to_its_own(self):
        one, two = self.card('one'), self.card('two')
        ours, theirs = self.together(lambda: self.a.claim(one), lambda: self.b.claim(two))
        self.assertEqual(self.locks(), sorted(f'{LOCKS}issue-{number}' for number in (one, two)))
        self.assertExit(0, self.b.forge('issue', 'comment', two, '--body', 'mine', config=theirs['config']))
        self.assertExit(11, self.b.forge('issue', 'comment', one, '--body', 'not mine', config=theirs['config']))
        self.assertExit(11, self.a.forge('card', 'move', two, 'QA', config=ours['config']))
        self.assertNotIn('not mine', [note['body'] for note in api('GET', f'{self.path}/issues/{one}/notes')])

    def test_the_other_machine_goes_on_with_the_same_change(self):
        number, change, sha, config = self.built(self.a, 'handover')
        self.assertExit(0, self.a.forge('claim', 'yield', '--column', 'QA', '--next', 'qa', config=config))
        self.assertEqual((self.locks(), self.assigned(number)), ([], []))
        claim = self.b.claim(number, 'QA', 'qa', '--head', sha)
        self.assertEqual((claim['change']['number'], claim['change']['sha'], claim['checkpoint']['current']), (change, sha, True))
        self.assertEqual(self.assigned(number), [self.b.bot])

    def test_one_merge_at_a_time_into_a_branch(self):
        first, second = self.built(self.a, 'left'), self.built(self.b, 'right')
        def lock_target(machine, card):
            return machine.forge('claim', 'merge', card[1], '--head', card[2], '--owner', machine.session.process.pid, config=card[3])
        self.assertExit(0, lock_target(self.a, first))
        self.assertExit(11, lock_target(self.b, second))
        self.assertEqual(self.a.data('claim', 'merge-end', config=first[3])['state'], 'RELEASED')

        def gate(machine, card):
            return machine.session.run('bash', ROOT / 'scripts/super-board-merge-gate.sh', '--config', card[3], '--pr', card[1], '--expect-head', card[2])
        results = self.together(lambda: gate(self.a, first), lambda: gate(self.b, second))
        codes = [result.returncode for result in results]
        self.assertTrue(set(codes) <= {0, 4} and 0 in codes, [result.stdout + result.stderr for result in results])
        states = [api('GET', f'{self.path}/merge_requests/{card[1]}')['state'] for card in (first, second)]
        self.assertEqual(states, ['opened' if code else 'merged' for code in codes])
        self.assertFalse([name for name in self.locks() if 'merge-' in name])

    def test_a_person_recovers_the_card_of_a_dead_machine(self):
        number = self.card('dead')
        self.b.claim(number)
        self.b.session.end()
        self.b.claims = []
        seen = self.a.data('lock', 'inspect', '--issue', number)
        for _ in range(60):  # it is stale 90 s after the last heartbeat
            if seen['stale']:
                break
            self.assertExit(11, self.a.take(number))
            time.sleep(5)
            seen = self.a.data('lock', 'inspect', '--issue', number)
        self.assertTrue(seen['stale'])
        self.assertExit(11, self.a.take(number))  # old is not free
        recover = ('lock', 'recover', '--issue', number, '--expected-oid', seen['oid'], '--reason', 'live test')
        self.assertFalse(self.a.data(*recover)['applied'])
        self.assertEqual(self.locks(), [f'{LOCKS}issue-{number}'])
        said = self.a.data(*recover, '--apply', '--old-worker-stopped', seen['claim']['worker_id'])
        self.assertEqual((said['removed'], said['lock'], self.locks(), self.assigned(number)), ([self.b.bot], 'RELEASED', [], []))
        self.a.claim(number)

    def test_a_lock_starts_no_pipeline(self):
        api('POST', f'{self.path}/repository/commits', branch='with-ci', start_branch='main', commit_message='ci', actions=[
            {'action': 'create', 'file_path': '.gitlab-ci.yml', 'content': 'look:\n  script: "true"\n'}])
        self.a.claim(self.card('ci'))
        for _ in range(30):
            started = {pipeline['ref'] for pipeline in api('GET', f'{self.path}/pipelines?per_page=100')}
            if 'with-ci' in started:
                break
            time.sleep(1)
        self.assertIn('with-ci', started, 'this project does start pipelines')
        time.sleep(5)
        self.assertEqual([one['ref'] for one in api('GET', f'{self.path}/pipelines?per_page=100') if one['ref'].startswith('sb-lock/')], [])


if __name__ == '__main__':
    print(f'GitLab: {URL}')
    unittest.main()
