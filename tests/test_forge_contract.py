#!/usr/bin/env python3
"""The contract every forge adapter must keep, one scenario run against each: field
names and types, null for missing data, the exit codes, the halt file, --best-effort.

An adapter joins by adding a World: how its fake CLI is told to answer. What only one
forge does is tested elsewhere (tests/test_forge.py for GitHub)."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from forge_case import ForgeCase  # noqa: E402


class GitHubWorld:
    config = {'repo': {'path': '.', 'remote': 'https://github.com/acme/app'}}
    repo = {'nameWithOwner': 'acme/app', 'owner': {'login': 'acme'}, 'defaultBranchRef': {'name': 'main'}}

    def __init__(self, case):
        self.case = case

    def healthy(self):
        self.case.rules({'match': ['repo view'], 'out': self.repo})

    def down(self):
        self.case.rules({'match': [], 'rc': 1, 'err': 'HTTP 503 unavailable'})

    def bad_login(self):
        self.case.rules({'match': [], 'rc': 1, 'err': 'HTTP 401: Bad credentials'})


class Contract:
    def setUp(self):
        super().setUp()
        self.world = self.World(self)
        self.cfg = self.config('board', **self.world.config)

    def test_repo_fields(self):
        self.world.healthy()
        self.assertEqual(self.data('repo', 'get'), self.world.repo)
        self.assertEqual(list(self.data('repo', 'get', '--fields', 'owner')), ['owner'])

    def test_a_field_outside_the_set_sends_nothing(self):
        self.world.healthy()
        self.assertExit(64, self.forge('repo', 'get', '--fields', 'stars'))
        self.assertEqual(self.calls(), [])

    def test_a_missing_config_is_66(self):
        self.assertExit(66, self.forge('repo', 'get', '--config', 'nowhere.json'))

    def test_a_read_gets_three_tries_then_halts_everything(self):
        self.world.down()
        self.assertExit(79, self.forge('repo', 'get'), 'HALT')
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(json.loads(self.halt.read_text())['attempts'], 3)
        self.world.healthy()
        self.assertExit(79, self.forge('repo', 'get'))
        self.assertExit(79, self.forge('run', 'check'))
        self.assertEqual(self.calls(), [], 'a halted run sends nothing')

    def test_a_permanent_error_halts_on_the_first_try(self):
        self.world.bad_login()
        self.assertExit(79, self.forge('repo', 'get'))
        self.assertEqual(len(self.calls()), 1)

    def test_best_effort_tries_once_and_leaves_the_halt_file_alone(self):
        self.world.down()
        self.assertExit(69, self.forge('repo', 'get', '--best-effort'))
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse(self.halt.exists())
        self.assertExit(79, self.forge('run', 'halt', 'an unclear write'))
        saved = self.halt.read_text()
        self.world.healthy()
        self.assertEqual(self.data('repo', 'get', '--best-effort'), self.world.repo)
        self.assertEqual(self.halt.read_text(), saved)

    def test_the_first_halt_reason_is_kept(self):
        self.assertExit(0, self.forge('run', 'check'))
        self.assertExit(79, self.forge('run', 'halt', 'first'))
        self.assertExit(79, self.forge('run', 'halt', 'second'))
        self.assertEqual(json.loads(self.halt.read_text())['reason'], 'first')


class GitHubContract(Contract, ForgeCase):
    World = GitHubWorld


if __name__ == '__main__':
    unittest.main()
