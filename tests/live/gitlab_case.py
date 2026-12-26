"""Shared setup for the live tests: a throwaway project and its bot on a real GitLab."""
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
URL = os.environ.get('SB_LIVE_GITLAB_URL', 'http://localhost:8929').rstrip('/')
GROUP = os.environ.get('SB_LIVE_GROUP', 'sandbox/team')
COLUMNS = ('backlog', 'ready', 'building', 'qa', 'review', 'blocked', 'done')


def api(method, endpoint, **data):
    """One call as the person logged in, to set things up."""
    parts = urlsplit(URL)
    env = {**os.environ, 'GITLAB_HOST': parts.netloc, 'GLAB_API_PROTOCOL': parts.scheme, 'GLAB_NO_PROMPT': '1'}
    if parts.path:
        env['GITLAB_SUBFOLDER'] = parts.path.strip('/')
    result = subprocess.run(['glab', 'api', '-X', method, endpoint, '--input', '-', '-H', 'Content-Type: application/json'],
                            input=json.dumps(data), capture_output=True, text=True, env=env)
    if result.returncode:
        raise RuntimeError(f'{method} {endpoint}: {result.stdout}{result.stderr}')
    return json.loads(result.stdout) if result.stdout.strip() else None


class LiveCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not re.fullmatch(r'localhost|::1|127\.[0-9.]+', urlsplit(URL).hostname or '') and os.environ.get('SB_LIVE_REMOTE') != '1':
            raise RuntimeError(f'{URL} is not on this machine; set SB_LIVE_REMOTE=1 if it is a GitLab for tests')
        parent = api('GET', f'groups/{quote(GROUP, safe="")}?with_projects=false')
        name = f'sb-live-{secrets.token_hex(4)}'
        cls.project = api('POST', 'projects', name=name, path=name, namespace_id=parent['id'], initialize_with_readme=True, default_branch='main')
        cls.addClassCleanup(cls.delete_project)
        cls.path = f'projects/{cls.project["id"]}'
        cls.name = cls.project['path_with_namespace']
        for column in COLUMNS:
            api('POST', f'{cls.path}/labels', name=f'status::{column}', color='#428BCA')
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.temp, cls.root = Path(temp.name), Path(temp.name) / 'repo'
        cls.root.mkdir()
        subprocess.run(['git', 'init', '-q', '-b', 'main'], cwd=cls.root, check=True)
        cls.bot, cls.home, cls.token = cls.make_bot('robot')
        cls.config = cls.root / '.claude/super-board/configs/live.json'
        cls.config.parent.mkdir(parents=True)
        cls.config.write_text(json.dumps({'forge': 'gitlab', 'gitlab': {'url': URL, 'project': cls.name}, 'notifications': {'bot_identity': cls.bot}}))
        cls.halt = Path(temp.name) / 'halt.json'
        cls.env = {**{name: value for name, value in os.environ.items() if not name.startswith(('SB_', 'GITLAB_', 'GLAB_'))},
                   'HOME': str(cls.home), 'SB_GITHUB_HALT_FILE': str(cls.halt), 'PYTHONDONTWRITEBYTECODE': '1'}

    @classmethod
    def make_bot(cls, name, level=30):
        """(its username, a home folder that holds its token, the token)."""
        bot = api('POST', f'{cls.path}/access_tokens', name=name, scopes=['api'], access_level=level, expires_at=(date.today() + timedelta(days=2)).isoformat())
        path = cls.temp / name / '.config/super-board' / (quote(f'{URL.split("://")[1]}/{cls.name}', safe='') + '.token')
        path.parent.mkdir(parents=True)
        path.touch(mode=0o600)
        path.write_text(bot['token'])
        return api('GET', f'users/{bot["user_id"]}')['username'], cls.temp / name, bot['token']

    @classmethod
    def delete_project(cls):
        """Exactly the project this run made. The first call marks it and renames it; the second removes it."""
        assert cls.project['path'].startswith('sb-live-')
        api('DELETE', cls.path)
        marked = api('GET', cls.path)['path_with_namespace']
        api('DELETE', f'{cls.path}?permanently_remove=true&full_path={quote(marked, safe="")}')

    def forge(self, *args, home=None):
        env = {**self.env, 'HOME': str(home)} if home else self.env
        return subprocess.run([sys.executable, ROOT / 'scripts/super-board-forge.py', *map(str, args)], capture_output=True, text=True, cwd=self.root, env=env)

    def data(self, *args):
        result = self.forge(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.halt.exists())
        return json.loads(result.stdout)

    def assertExit(self, code, result):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
