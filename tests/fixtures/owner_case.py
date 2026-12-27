"""Shared setup for the ownership tests: a GitLab board worked by two machines, each with a clone, a
HOME, a bot and a token of its own, and a stand-in for the Claude session that claims."""
import json
import os
from pathlib import Path
import signal
import subprocess
import shlex
import sys
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fake_glab import change, issue, note, world  # noqa: E402,F401
from forge_case import FORGE, ROOT  # noqa: E402,F401
from lock_case import PREFIX, forge, lock, new_id  # noqa: E402,F401
from test_lock_supervisor import PROJECT, BoardCase  # noqa: E402

USERS = {'ann': {'id': 1, 'bot': False, 'level': 40}, 'robot': {'id': 2, 'bot': True, 'level': 40}, 'robot2': {'id': 3, 'bot': True, 'level': 40},
         'mallory': {'id': 4, 'bot': True, 'level': 30}}
TOKENS = {token: {'user': user, 'scopes': ['api'], 'expires_at': '2099-01-01'} for token, user in (('bot-token', 'robot'), ('two-token', 'robot2'))}
LABELS = [f'status::{name}' for name in ('backlog', 'ready', 'building', 'qa', 'review', 'blocked', 'done')] + ['bug', 'feature']
FREE = 'Problem: x\n\n## Blocked by\n- None.\n'


class Session:
    """A process named claude that runs commands for as long as it lives, as the real one does."""

    def __init__(self, env, cwd, folder):
        self.files = [folder / f'{new_id()}.{name}' for name in ('out', 'err')]
        self.process = subprocess.Popen(['claude', '-c', 'while read -r line; do eval "$line"; echo $?; done'], executable='/bin/bash', env=env, cwd=cwd,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def run(self, *command):
        out, err = self.files
        self.process.stdin.write(f'{shlex.join(map(str, command))} > {shlex.quote(str(out))} 2> {shlex.quote(str(err))} < /dev/null\n')
        self.process.stdin.flush()
        code = int(self.process.stdout.readline())
        return subprocess.CompletedProcess(command, code, out.read_text(), err.read_text())

    def end(self):
        self.process.kill()
        self.process.communicate()


class Machine:
    """One clone with its own HOME, bot and session."""

    def __init__(self, case, name, root, home, token, bot):
        self.case, self.root, self.bot, self.env = case, root, bot, {**case.env, 'HOME': str(home), 'SB_GITHUB_HALT_FILE': str(case.temp / f'halt-{name}')}
        self.halt = Path(self.env['SB_GITHUB_HALT_FILE'])
        path = home / '.config/super-board' / (quote(f'{case.server.url.split("://")[1]}/{PROJECT}', safe='') + '.token')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token + '\n')
        self.identity = path.with_suffix('.worker.json')
        lock.make_worker(forge, self.identity, bot=bot)
        case.git('config', 'user.name', bot, cwd=root)
        case.git('config', 'user.email', f'{bot}@example.com', cwd=root)
        self.board = case.config(f'lab-{name}', root, **case.settings)  # the slug is each machine's own
        self.session = Session(self.env, root, case.temp)
        case.addCleanup(self.stop)

    def stop(self):
        self.session.end()
        for path in (self.root / '.git/super-board/locks').glob('*.alive'):
            try:
                os.kill(int(path.read_text()), signal.SIGKILL)
            except (ProcessLookupError, ValueError):
                pass

    def forge(self, *args, config=None):
        """One forge call from the session. config: default is the board's; False leaves it out."""
        given = () if config is False else ('--config', config or self.board)
        return self.session.run(sys.executable, FORGE, *args, *given)

    def data(self, *args, config=None):
        result = self.forge(*args, config=config)
        self.case.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def locks_local(self):
        """What the locks module says this clone holds."""
        script = f'import importlib.util as u,json; s=u.spec_from_file_location("f", {str(FORGE)!r}); m=u.module_from_spec(s); s.loader.exec_module(m); print(json.dumps(m.connect({str(self.board)!r}).locks().local()))'
        return json.loads(self.case.run_cmd(sys.executable, '-c', script, env=self.env, cwd=self.root, check=True).stdout)

    def handle(self, config):
        return json.loads(Path(config).read_text())['claim']['handle']


class OwnerCase(BoardCase):
    def setUp(self):
        super().setUp()
        self.server.more = {'two-token': 'robot2', 'bot-token': 'robot'}
        self.settings = {'forge': 'gitlab', 'gitlab': {'url': self.server.url, 'project': PROJECT}, 'notifications': {'bot_identity': 'someone-else'},
                         'max_workers': 2, 'verify_commands': ['python3 --version'], 'distributed': {'enabled': True, 'protocol': 1, 'bots': ['robot', 'robot2']}}
        self.has(issue(101, 'Export', labels=['status::ready'], description=FREE), issue(102, 'Other', labels=['status::qa'], description=FREE))
        self.a = Machine(self, 'a', self.root, self.home, 'bot-token', 'robot')

    def second(self):
        """Machine B."""
        root, home = self.clone('b-repo'), self.temp / 'home-b'
        self.git('remote', 'set-url', 'origin', f'{self.server.url}/{PROJECT}.git', cwd=root)
        return Machine(self, 'b', root, home, 'two-token', 'robot2')

    def has(self, *issues, changes=(), faults=(), **more):
        self.gitlab(world(url=self.server.url, users=USERS, tokens=TOKENS, labels=LABELS, issues=list(issues), changes=list(changes), faults=list(faults), **more))

    def now(self):
        return json.loads(self.gitlab_file.read_text())

    def update(self, number, kind='issues', **fields):
        """Someone else changes an issue or a change."""
        state = self.now()
        next(entry for entry in state[kind] if entry['iid'] == number).update(fields)
        self.gitlab(state)

    def issue(self, number=101):
        return next(entry for entry in self.now()['issues'] if entry['iid'] == number)

    def fault(self, *faults):
        self.gitlab({**self.now(), 'faults': list(faults)})

    def lose(self, number=101):
        """The lock is gone, as after a takeover that has finished."""
        self.git('--git-dir', self.bare, 'update-ref', '-d', f'{PREFIX}issue-{number}')

    def written(self):
        """Every write GitLab was sent since the last look: (method and path, body)."""
        found = []
        for call in self.calls():
            sent = call[-1]['stdin']
            if '-X' in call:
                found.append((' '.join(call[call.index('-X') + 1:][:2]), json.loads(sent)))
            elif 'mutation(' in sent:
                found.append(('ASSIGN', json.loads(sent)['variables']))
        return found
