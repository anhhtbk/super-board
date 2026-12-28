#!/usr/bin/env python3
"""tests/live/test_gitlab_shared.py says no before it sends anything. Offline: glab and git are stubs that write down
every call, nothing else is on PATH, and HOME is temporary, so no login of this machine can be found."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

LIVE = Path(__file__).resolve().parent / 'live/test_gitlab_shared.py'
ALL = {'SB_LIVE_SHARED': '1', 'SB_LIVE_GITLAB_URL': 'http://127.0.0.1:9', 'SB_LIVE_GROUP': 'sandbox/team'}


class Refusals(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.bin, self.log = self.temp / 'bin', self.temp / 'called'
        self.bin.mkdir()
        self.stub('git', 'git version 2.31.0')
        self.stub('glab', 'glab 1.139.0')

    def stub(self, name, version):
        path = self.bin / name
        path.write_text(f'#!/bin/sh\n[ "$1" = --version ] && echo "{version}" && exit 0\necho "{name} $*" >> "{self.log}"\nexit 1\n')
        path.chmod(0o755)

    def start(self, *how, **env):
        env = {name: value for name, value in env.items() if value is not None}
        return subprocess.run([sys.executable, *(how or [LIVE])], cwd=LIVE.parent, capture_output=True, text=True, timeout=60,
                              env={'PATH': str(self.bin), 'HOME': str(self.temp), 'PYTHONDONTWRITEBYTECODE': '1', **env})

    def refused(self, *texts, **env):
        result = self.start(**env)
        self.assertEqual(result.returncode, 64, result.stdout + result.stderr)
        for text in texts:
            self.assertIn(text, result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertFalse(self.log.exists(), 'nothing was called')

    def test_without_an_opt_in_it_says_what_it_needs(self):
        self.refused('SB_LIVE_SHARED=1', 'SB_LIVE_GITLAB_URL', 'SB_LIVE_GROUP', 'glab', 'two bots', 'sb-live-')
        self.refused('SB_LIVE_SHARED=1', **{**ALL, 'SB_LIVE_SHARED': 'yes'})

    def test_the_server_and_the_group_are_never_guessed(self):
        for name in ('SB_LIVE_GITLAB_URL', 'SB_LIVE_GROUP'):
            for value in (None, ''):
                with self.subTest(name, value=value):
                    self.refused(f'{name} is not set', **{**ALL, name: value})

    def test_a_server_that_may_be_in_use(self):
        for url in ('https://gitlab.com', 'https://GitLab.com/', 'https://gitlab.com.', 'https://eu.gitlab.com'):
            with self.subTest(url):
                self.refused('gitlab.com', **{**ALL, 'SB_LIVE_GITLAB_URL': url, 'SB_LIVE_REMOTE': '1'})
        for url in ('https://gitlab.example.com', 'http://127.0.0.1.example.com', 'http://localhost.example.com'):
            with self.subTest(url):
                self.refused('SB_LIVE_REMOTE=1', **{**ALL, 'SB_LIVE_GITLAB_URL': url})

    def test_an_address_that_is_none(self):
        for url in ('localhost:8929', 'ftp://localhost', 'http://', 'http://localhost:port'):
            with self.subTest(url):
                self.refused('SB_LIVE_GITLAB_URL', **{**ALL, 'SB_LIVE_GITLAB_URL': url})
        result = self.start(**{**ALL, 'SB_LIVE_GITLAB_URL': 'http://someone:s3cret@localhost:8929'})
        self.assertEqual((result.returncode, 's3cret' in result.stdout + result.stderr, self.log.exists()), (64, False, False))

    def test_a_missing_or_old_tool(self):
        self.stub('git', 'git version 2.30.9')
        self.refused('git 2.31', **ALL)
        self.stub('git', 'git version 2.31.0')
        (self.bin / 'glab').unlink()
        self.refused('glab', **ALL)

    def test_another_way_to_start_it_is_refused_as_well(self):
        result = self.start('-m', 'unittest', 'test_gitlab_shared')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('SB_LIVE_SHARED=1', result.stderr)
        self.assertFalse(self.log.exists(), 'nothing was called')

    def test_with_everything_set_it_starts_with_a_look_at_the_group(self):
        """So the refusals above are not all it can do. The stub ends it at the first call."""
        result = self.start(**ALL)
        self.assertEqual(result.returncode, 1, result.stderr)
        calls = self.log.read_text().splitlines()
        self.assertTrue(calls and all(call.startswith('glab api -X GET groups/sandbox%2Fteam') for call in calls), calls)


if __name__ == '__main__':
    unittest.main()
