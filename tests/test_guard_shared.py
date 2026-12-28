#!/usr/bin/env python3
"""hooks/guard-shared-board.py: while this clone holds a claim, only the forge CLI writes to GitLab."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from owner_case import ROOT, OwnerCase, new_id  # noqa: E402

HOOK = ROOT / 'hooks/guard-shared-board.py'
REFUSED = ('git push', 'git push origin HEAD', 'git push --force-with-lease origin issue-101-x', 'cd . && git push -u origin main', 'git -C . push', 'GIT_X=1 git push',
           'env A=1 git push', 'timeout 60 git push', 'git add . && git commit -m x && git push', 'bash -c "git push origin main"', 'sh -lc "cd . && git push"', 'eval "git push"', 'x=$(git push)', 'x=`git push`', '"/usr/bin/git" push',
           'git send-pack origin HEAD:refs/heads/x',
           'glab mr create --fill', 'glab mr merge 3', 'glab mr note 3 -m hi', 'glab issue close 3', 'glab issue update 3 -l bug', 'glab ci run', 'glab label create --name x', 'glab -R group/team/app mr merge 3',
           'glab api -X POST projects/1/issues', 'glab api --method=DELETE projects/1/issues/1', 'glab api projects/1/issues -f title=x', 'glab api projects/1/issues --input body.json', 'glab api -XPUT projects/1/issues/1',
           "glab api graphql -f query='mutation { x }'")
ALLOWED = ('git status', 'git commit -m "git push later"', 'git fetch origin', 'git push --dry-run origin main', 'git stash push', 'echo "glab mr merge 3"', 'grep -r "git push" docs', 'ls',
           '.claude/bin/super-board-forge.py change push --worktree . --config x', 'bash .claude/bin/super-board-merge-gate.sh 3',
           'glab mr view 3', 'glab mr list', 'glab issue view 3 --comments', 'glab ci status', 'glab mr diff 3', 'glab auth status', 'glab --version', 'glab api projects/1/issues', 'glab api -X GET projects/1/issues -f state=opened',
           "glab api graphql -f query='query { x }'", 'glab')


class Guard(OwnerCase):
    def ask(self, command, cwd=None, **env):
        """The reason of a no, or ''."""
        sent = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(cwd or self.a.root)})
        done = self.run_cmd(sys.executable, HOOK, input=sent, env={**self.a.env, 'CLAUDE_PROJECT_DIR': str(self.a.root), **env}, cwd=self.a.root)
        self.assertEqual(done.returncode, 0, done.stderr)
        said = json.loads(done.stdout)['hookSpecificOutput'] if done.stdout.strip() else {}
        self.assertIn(said.get('permissionDecision'), ('deny', None))
        return said.get('permissionDecisionReason', '')

    def claim(self):
        return self.a.data('claim', 'take', '101', '--run', new_id(), '--stage', 'build', '--column', 'Ready')['config']

    def share(self, on):
        path = Path(self.a.board)
        path.write_text(json.dumps({**json.loads(path.read_text()), 'distributed': {**self.settings['distributed'], 'enabled': on}}))

    def test_it_refuses_writes_past_the_forge_cli_while_a_claim_is_live(self):
        for command in ('git push', 'glab mr merge 3'):
            self.assertEqual(self.ask(command), '', command)
        config = self.claim()
        for command in REFUSED:
            self.assertIn('#101', self.ask(command), command)
        for command in ALLOWED:
            self.assertEqual(self.ask(command), '', command)
        self.assertIn('change push', self.ask('git push'))
        tree = self.a.root / '.claude/worktrees/issue-101-x'
        self.git('worktree', 'add', '-q', '-b', 'issue-101-x', str(tree), cwd=self.a.root)
        self.assertIn('#101', self.ask('git push', cwd=tree))
        self.assertIn('#101', self.ask(f'cd {tree} && git push', cwd=self.temp))
        elsewhere = self.clone('elsewhere')
        self.assertEqual(self.ask('git push', cwd=elsewhere), '')
        self.assertEqual(self.ask('git push', SB_ALLOW_RAW_PUSH='1'), '')
        self.share(False)
        self.assertEqual(self.ask('git push'), '')
        self.share(True)
        self.a.data('claim', 'release', config=config)
        self.assertEqual(self.ask('git push'), '')

    def test_a_lost_claim_blocks_until_its_session_has_ended(self):
        """Then most of all: another machine may have the card, and the lane that lost it is still at work."""
        config = self.claim()
        self.lose()
        self.assertEqual(self.a.forge('issue', 'comment', '101', '--body', 'x', config=config).returncode, 79)
        self.assertEqual([row for row in self.a.locks_local()], [])
        for command in ('git push', 'glab mr merge 3'):
            self.assertIn('#101', self.ask(command), command)
        self.a.session.end()
        self.assertEqual(self.ask('git push'), '', 'the journal of a session that has ended blocks nobody')

    def test_what_it_cannot_read_stops_nothing(self):
        done = self.run_cmd(sys.executable, HOOK, input='no json', env=self.a.env, cwd=self.a.root)
        self.assertEqual((done.returncode, done.stdout), (0, ''))


if __name__ == '__main__':
    unittest.main()
