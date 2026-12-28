#!/usr/bin/env python3
"""Setting up a machine for a board that several machines share: who it is, and what must be in order first."""
import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from owner_case import FORGE, PREFIX, ROOT, USERS, OwnerCase, lock, new_id  # noqa: E402

FOREIGN = '0' * 64


class SetupCase(OwnerCase):
    def identify(self, **more):
        return self.a.identity.write_text(json.dumps({**json.loads(self.a.identity.read_text()), **more}))

    def text_file(self):
        path = self.temp / 'text.md'
        path.write_text('Text')
        return path

    def says(self, code, result, *texts):
        for text in texts or ('',):
            self.assertExit(code, result, text)

    def configure(self, machine=None, **more):
        """The board's config with other values."""
        path = Path((machine or self.a).board)
        path.write_text(json.dumps({**json.loads(path.read_text()), **more}))


class Identity(SetupCase):
    def test_nothing_is_written_by_a_machine_without_an_identity(self):
        self.a.identity.unlink()
        self.calls()
        for args in (('issue', 'create', '--title', 'New', '--body-file', self.text_file()), ('label', 'ensure', 'bug', '--color', 'ffffff')):
            self.says(66, self.a.forge(*args), 'no identity', '/super-board onboard')
        self.assertEqual(self.written(), [])

    @unittest.skipUnless(lock.hardware(), 'this system does not say which machine it is')
    def test_an_identity_from_another_machine_is_refused(self):
        self.assertNotEqual(json.loads(self.a.identity.read_text())['machine'], '')
        self.identify(machine=FOREIGN)
        for args in (('issue', 'create', '--title', 'New', '--body-file', self.text_file()), ('lock', 'list')):
            self.says(66, self.a.forge(*args), 'another machine', str(self.a.identity), 'auth bot')
        self.assertEqual(self.written(), [])


class Bot(SetupCase):
    """auth bot on a shared board: every machine gets a bot and an identity of its own."""

    def start(self, **more):
        self.a.identity.unlink()
        users = {**USERS, 'robot': {**USERS['robot'], 'service': True}, **more}
        tokens = {**self.now()['tokens'], '': {'user': 'ann', 'scopes': ['api'], 'expires_at': '2099-01-01'}}
        self.gitlab({**self.now(), 'users': users, 'tokens': tokens})

    def test_it_makes_the_identity_of_this_machine(self):
        self.start()
        said = self.a.data('auth', 'bot', '--as', 'robot')
        made = json.loads(self.a.identity.read_text())
        self.assertEqual((said['username'], said['identity_file'], made['bot']), ('robot', str(self.a.identity), 'robot'))
        self.assertEqual(self.a.identity.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(made['worker_id'], json.dumps(said))
        self.assertEqual(self.a.data('auth', 'bot')['username'], 'robot')
        self.assertEqual(json.loads(self.a.identity.read_text()), made)

    def test_a_bot_that_is_not_listed_is_refused(self):
        self.start()
        self.says(66, self.a.forge('auth', 'bot'), 'someone-else', 'distributed.bots', '--as')
        self.says(66, self.a.forge('auth', 'bot', '--as', 'mallory'), 'mallory', 'distributed.bots')
        self.assertEqual((self.written(), self.a.identity.exists()), ([], False))

    def test_this_machine_keeps_its_bot(self):
        self.says(66, self.a.forge('auth', 'bot', '--as', 'robot2'), 'robot', 'already')

    def test_a_bot_that_exists_may_be_the_one_of_another_machine(self):
        self.start(robot2={**USERS['robot2'], 'service': True})
        self.says(66, self.a.forge('auth', 'bot', '--as', 'robot2'), 'robot2', 'another machine', 'distributed.bots')
        self.assertEqual((self.written(), self.a.identity.exists()), ([], False))

    def test_a_new_bot_for_a_new_machine(self):
        self.start()
        self.configure(distributed={**self.settings['distributed'], 'bots': ['robot', 'robot3']})
        said = self.a.data('auth', 'bot', '--as', 'robot3')
        self.assertEqual((said['created'], json.loads(self.a.identity.read_text())['bot']), (True, 'robot3'))
        self.server.more[self.a.identity.with_name(self.a.identity.name.replace('.worker.json', '.token')).read_text().strip()] = 'robot3'
        self.says(0, self.a.forge('lock', 'probe', '--apply'))

    def test_as_is_for_a_shared_board(self):
        self.configure(distributed={'enabled': False})
        self.says(64, self.a.forge('auth', 'bot', '--as', 'robot'), 'shared')


class Renew(SetupCase):
    def test_a_token_is_not_renewed_under_a_live_claim(self):
        self.a.data('claim', 'take', '101', '--run', new_id(), '--stage', 'build', '--column', 'Ready')
        self.calls()
        self.says(69, self.a.forge('auth', 'renew'), 'issue-101')
        self.assertEqual(self.written(), [])


class Status(SetupCase):
    """super-board status says who holds what."""

    def show(self, machine=None):
        machine = machine or self.a
        result = machine.session.run(sys.executable, ROOT / 'scripts/super-board-status.py', Path(machine.board).stem)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def locks(self, machine=None):
        return self.show(machine).partition('▎Locks')[2].partition('\n\n')[0]

    def test_every_lock_with_its_owner_stage_and_age(self):
        self.assertIn('(none)', self.locks())
        self.a.data('claim', 'take', '101', '--run', new_id(), '--stage', 'build', '--column', 'Ready')
        worker = json.loads(self.a.identity.read_text())['worker_id']
        for machine, owner in ((self.a, 'this machine'), (self.second(), f'worker {worker[:8]}')):
            text = self.locks(machine)
            self.assertRegex(text, rf'#101 +build +{owner}.* held \d+s · seen \d+s ago')
            self.assertTrue(all(len(line) <= 80 for line in text.splitlines()), text)
        self.assertEqual([call for call in self.written() if call[0] != 'ASSIGN'], [])

    def test_the_header_names_the_gitlab_project(self):
        self.assertEqual(self.show().splitlines()[0], '📊 super-board · group/team/app')

    def test_it_says_when_it_cannot_know(self):
        self.git('commit', '-q', '--allow-empty', '-m', 'Not a claim', cwd=self.a.root)
        self.git('push', '-q', self.bare, f'HEAD:{PREFIX}issue-102', cwd=self.a.root)
        self.assertRegex(self.locks(), r'#102 +cannot tell who holds it')
        self.git('remote', 'set-url', 'origin', f'{self.server.url}/group/gone.git', cwd=self.a.root)
        text = self.show()
        self.assertIn('cannot tell who holds what', text)
        self.assertIn('▎Health', text)
        self.assertNotIn('bot-token', text)

    def test_a_board_that_is_not_shared_shows_no_locks(self):
        self.configure(distributed={'enabled': False})
        off = self.show()
        config = json.loads(Path(self.a.board).read_text())
        del config['distributed']
        Path(self.a.board).write_text(json.dumps(config))
        self.assertEqual((off, 'Locks' in off), (self.show(), False))


class Inspect(SetupCase):
    """board inspect on a shared board: every reason not to start, each with what to do."""

    def setUp(self):
        super().setUp()
        (self.root / '.claude/super-board/configs/lab.json').unlink()  # one project, one board
        self.gitlab({**self.now(), 'labels': [*self.now()['labels'], 'qa', 'dropped']})
        self.install()
        self.git('config', '--add', 'remote.origin.fetch', '^refs/heads/sb-lock/*', cwd=self.a.root)

    def install(self):
        folder = self.a.root / '.claude'
        (folder / 'hooks').mkdir(parents=True, exist_ok=True)
        for name in ('guard-shared-board.py', 'guard-protected-push.py'):
            (folder / 'hooks' / name).write_bytes((ROOT / 'hooks' / name).read_bytes())
        self.run_cmd(sys.executable, ROOT / 'scripts/super-board-settings.py', 'hooks', folder / 'settings.json', ROOT / 'hooks/settings-snippet.json', check=True)

    def problems(self, machine=None):
        """{check: problem and fix} of a board that is not in order; {} when it is."""
        result = (machine or self.a).forge('board', 'inspect')
        self.assertIn(result.returncode, (0, 66), result.stderr)
        self.said = json.loads(result.stdout)
        found = {row['check']: f'{row["problem"]} | {row["fix"]}' for row in self.said['problems']}
        self.assertEqual(result.returncode, 66 if found else 0)
        self.assertTrue(all(row['fix'] for row in self.said['problems']), self.said)
        return found

    def only(self, check, *texts):
        found = self.problems()
        self.assertEqual(list(found), [check], found)
        for text in texts:
            self.assertIn(text, found[check])

    def test_a_board_in_order(self):
        self.assertEqual(self.problems(), {})
        self.assertEqual(self.said['advice'], [])
        self.assertNotIn('bot-token', json.dumps(self.said))

    def test_no_identity(self):
        self.a.identity.unlink()
        self.only('identity', 'auth bot --as')

    def test_a_bot_that_is_not_listed(self):
        self.configure(distributed={**self.settings['distributed'], 'bots': ['robot2']})
        self.only('bots', 'robot', 'distributed.bots')

    def test_a_person_instead_of_a_bot(self):
        self.gitlab({**self.now(), 'users': {**USERS, 'robot': {**USERS['robot'], 'bot': False}}})
        self.only('bot', "person's", 'auth bot')

    def test_a_bot_that_another_machine_uses(self):
        """Seen from its locks: the same bot, another identity."""
        self.a.data('claim', 'take', '101', '--run', new_id(), '--stage', 'build', '--column', 'Ready')
        self.assertEqual(self.problems(), {})
        self.identify(worker_id=new_id())
        self.only('bot', 'issue-101', 'another machine', '--as')

    def test_no_hook(self):
        for spoil in (lambda: (self.a.root / '.claude/hooks/guard-shared-board.py').unlink(),
                      lambda: (self.a.root / '.claude/settings.json').write_text('{}'),
                      lambda: (self.a.root / '.claude/settings.json').write_text(json.dumps({**json.loads((self.a.root / '.claude/settings.json').read_text()), 'disableAllHooks': True}))):
            self.install()
            spoil()
            self.only('hook', 'guard-shared-board.py', '/super-board onboard')

    def test_a_mirror(self):
        self.git('config', 'remote.origin.mirror', 'true', cwd=self.a.root)
        self.only('mirror', 'git config --unset remote.origin.mirror')
        self.git('config', '--unset', 'remote.origin.mirror', cwd=self.a.root)
        self.gitlab({**self.now(), 'project': {**self.now()['project'], 'mirror': True}})
        self.only('mirror', 'pull mirror')

    def test_a_wrong_remote(self):
        url = f'{self.server.url}/group/team/app.git'
        self.git('remote', 'set-url', 'origin', f'{self.server.url}/group/other.git', cwd=self.a.root)
        self.only('remote', 'group/team/app', 'git remote set-url')
        self.git('remote', 'set-url', 'origin', url, cwd=self.a.root)
        for _ in range(2):
            self.git('remote', 'set-url', '--add', '--push', 'origin', url, cwd=self.a.root)
        self.only('remote', '2 push', 'pushurl')

    def test_a_backend_that_cannot_hold_a_claim(self):
        self.configure(worker_backend='claude-p')
        self.only('backend', 'claude-p', 'workflow')
        self.configure(worker_backend='workflow', host='codex')
        self.only('backend', 'codex', 'claude')

    def test_a_git_that_is_too_old(self):
        real = shutil.which('git')
        old = self.temp / 'old/git'
        old.parent.mkdir()
        old.write_text(f'#!/bin/sh\n[ "$1" = --version ] && echo "git version 2.30.9" && exit\nexec {real} "$@"\n')
        old.chmod(0o755)
        path = Path(self.a.board)
        found = self.run_cmd(sys.executable, FORGE, 'board', 'inspect', '--config', path, cwd=self.a.root, env={**self.a.env, 'PATH': f'{old.parent}:{self.a.env["PATH"]}'})
        self.says(66, found, '2.31', '2.30.9')

    def test_locks_in_a_plain_fetch(self):
        self.git('config', '--unset', 'remote.origin.fetch', 'sb-lock', cwd=self.a.root)
        self.assertEqual(self.problems(), {})
        self.assertIn("git config --add remote.origin.fetch '^refs/heads/sb-lock/*'", ' '.join(self.said['advice']))

    def test_off_says_nothing_of_it(self):
        self.configure(distributed={'enabled': False}, notifications={'bot_identity': 'robot'}, worker_backend='claude-p')
        (self.a.root / '.claude/settings.json').unlink()
        self.git('config', '--unset', 'remote.origin.fetch', 'sb-lock', cwd=self.a.root)
        self.a.identity.unlink()
        self.assertEqual(self.problems(), {})
        self.assertEqual(self.said['advice'], [])


if __name__ == '__main__':
    unittest.main()
