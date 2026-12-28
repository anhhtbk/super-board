"""Shared setup for the forge tests: a throwaway repo, a fake gh, a fake glab, no network."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
FORGE = ROOT / 'scripts/super-board-forge.py'
REMOTE = 'https://github.com/acme/app'
GITLAB = {'forge': 'gitlab', 'gitlab': {'url': 'https://gitlab.example.com', 'project': 'group/team/app'}}


class ForgeCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name).resolve()
        self.root = self.temp / 'repo'
        self.root.mkdir()
        self.log, self.rules_file, self.halt = (self.temp / name for name in ('calls', 'rules.json', 'halt.json'))
        self.bin = self.temp / 'bin'
        self.bin.mkdir()
        for cli in ('gh', 'glab'):
            (self.bin / cli).write_text(f'#!/bin/sh\nexec "{sys.executable}" "{ROOT}/tests/fixtures/fake_{cli}.py" "$@"\n')
            (self.bin / cli).chmod(0o755)
        self.gitlab_file = self.temp / 'gitlab.json'
        self.home = self.temp / 'home'
        self.home.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(('SB_', 'SUPER_', 'BUILD_LOOP_', 'GH_', 'GIT_', 'GITLAB_', 'GLAB_', 'GL_'))}
        self.env.update(PATH=f'{self.bin}{os.pathsep}{os.environ["PATH"]}', FAKE_GH_LOG=str(self.log),
                        FAKE_GH_RULES=str(self.rules_file), FAKE_GLAB_LOG=str(self.log), FAKE_GLAB_STATE=str(self.gitlab_file), HOME=str(self.home),
                        SB_GITHUB_HALT_FILE=str(self.halt), GIT_CONFIG_NOSYSTEM='1',  # no keychain helper of this machine
                        SB_GITHUB_RETRY_DELAY='0', PYTHONDONTWRITEBYTECODE='1')
        self.rules()
        self.run_cmd('git', 'init', '-q', '-b', 'main', check=True)
        self.run_cmd('git', 'remote', 'add', 'origin', REMOTE, check=True)

    def run_cmd(self, *command, check=False, **options):
        result = subprocess.run([str(part) for part in command], text=True, capture_output=True,
                                env=options.pop('env', self.env), cwd=options.pop('cwd', self.root), **options)
        if check and result.returncode:
            self.fail(f'{command}: {result.stdout}{result.stderr}')
        return result

    def forge(self, *args, **options):
        return self.run_cmd(sys.executable, FORGE, *args, **options)

    def data(self, *args, **options):
        result = self.forge(*args, **options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def data_text(self, *args, **options):
        result = self.forge(*args, **options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def rules(self, *rules):
        self.rules_file.write_text(json.dumps(rules), encoding='utf-8')

    def gitlab(self, state):
        """What the fake GitLab holds from now on."""
        self.gitlab_file.write_text(json.dumps(state), encoding='utf-8')

    def calls(self):
        """Every gh or glab call since the last look, as argument lists."""
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding='utf-8').splitlines()
        self.log.unlink()
        return [json.loads(line) for line in lines]

    def token(self, value):
        """The token file of the bot of the board in GITLAB. GitHub does not look at it."""
        path = self.home / '.config/super-board/gitlab.example.com%2Fgroup%2Fteam%2Fapp.token'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)
        path.write_text(value, encoding='utf-8')

    def config(self, name, root=None, **config):
        path = (root or self.root) / '.claude/super-board/configs' / f'{name}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config), encoding='utf-8')
        return path

    def assertExit(self, code, result, text=''):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertIn(text, result.stdout + result.stderr)
