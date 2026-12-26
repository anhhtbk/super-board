#!/usr/bin/env python3
"""The full list of gh and git push commands each script sends for a change.

fixtures/gh-pins/changes.json was recorded from the scripts before they moved to
super-board-forge.py. GitHub must not notice the move, so never edit it to make a
test pass (docs/gitlab-forge/contract.md §11)."""
import json
from pathlib import Path
import re
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from forge_case import REMOTE, ROOT, ForgeCase  # noqa: E402

PINS = ROOT / 'tests/fixtures/gh-pins/changes.json'
SCRIPTS = ROOT / 'scripts'
SHA = 'a' * 40
LOST = {'rc': 1, 'err': 'EOF'}
DIFF = 'diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -0,0 +1 @@\n+a\n'
METADATA = {'labels': [], 'files': [{'path': 'a.txt'}], 'additions': 1, 'deletions': 0, 'changedFiles': 1, 'body': 'Closes #5'}


def comment(number, body, login='owner', at='2026-10-01T10:00:00Z'):
    return {'id': number, 'body': body, 'user': {'login': login, 'type': 'User'}, 'created_at': at, 'updated_at': at}


def linked(head, *issues):
    return {'match': ['api graphql', 'closingIssuesReferences'], 'out': [{'data': {'repository': {
        'defaultBranchRef': {'name': 'main'}, 'pullRequest': {
            'headRefOid': head, 'state': 'OPEN', 'baseRefName': 'main', 'body': 'x', 'closingIssuesReferences': {
                'pageInfo': {'hasNextPage': False, 'endCursor': None},
                'nodes': [{'number': n, 'repository': {'nameWithOwner': 'acme/app'}} for n in issues]}}}}}]}


def comments(number, *items):
    return {'match': [f'issues/{number}/comments'], 'out': [list(items)]}


ADMIN = {'match': ['/permission'], 'out': {'permission': 'admin'}}


class ChangePins(ForgeCase):
    maxDiff = None

    def setUp(self):
        super().setUp()
        git = shutil.which('git')
        (self.bin / 'git').write_text(f'''#!/bin/sh
for part in "$@"; do
  [ "$part" = push ] && {{ "{sys.executable}" -c 'import json, sys; print(json.dumps(["git", *sys.argv[1:]]))' "$@" >> "$FAKE_GH_LOG"; break; }}
done
exec "{git}" "$@"
''')
        (self.bin / 'git').chmod(0o755)
        self.env.update(GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.com', GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.com')
        self.git('commit', '-q', '--allow-empty', '-m', 'x')

    def git(self, *args, **options):
        return self.run_cmd('git', *args, check=True, **options).stdout.strip()

    def bare_origin(self):
        """A real remote, so that pushes and fetches work without a network."""
        self.git('init', '-q', '--bare', '-b', 'main', self.temp / 'origin.git')
        self.git('remote', 'set-url', 'origin', self.temp / 'origin.git')
        self.git('push', '-q', 'origin', 'main')
        self.git('fetch', '-q', 'origin')
        self.git('remote', 'set-head', 'origin', 'main')
        self.calls()

    def assertPinned(self, name):
        def plain(part):
            return re.sub(r'\b[0-9a-f]{40}\b', 'SHA', part.replace(str(self.temp), 'TEMP')) if isinstance(part, str) else part
        calls = []
        for call in self.calls():
            call = [plain(part) for part in call]
            if call[:2] == ['git', '-C']:  # where git runs is not what it sends
                del call[1:3]
            calls.append(call)
        self.assertEqual(calls, json.loads(PINS.read_text(encoding='utf-8'))[name])

    # ── the PR body ─────────────────────────────────────────────────────
    def pr_body(self, *args, head=SHA, **options):
        block = self.temp / 'block.md'
        block.write_text('new — "text"\n')
        return self.run_cmd(SCRIPTS / 'super-board-pr-body.sh', '--pr', '9', '--block', 'status', '--expect-head', head,
                            '--body-file', block, *args, **options)

    def test_pr_body(self):
        view = {'match': ['--jq'], 'out': {'headRefOid': SHA, 'body': '<!-- sb:status -->\nold\n<!-- /sb:status -->\n\nmine\n'}}
        self.rules(view, {'match': ['-X PATCH']})
        for args in ((), ('--repo', 'acme/other')):
            result = self.pr_body(*args)
            self.assertExit(0, result)
            self.assertEqual(result.stdout, 'updated\n')
        self.assertPinned('pr-body')

    def test_pr_body_that_needs_no_write(self):
        self.rules({'match': ['--jq'], 'out': {'headRefOid': SHA, 'body': '<!-- sb:status -->\nnew — "text"\n<!-- /sb:status -->'}})
        self.assertExit(0, self.pr_body(), 'unchanged')
        self.assertExit(6, self.pr_body(head='b' * 40))
        self.assertExit(0, self.pr_body('--dry-run'), 'new — "text"')
        self.assertPinned('pr-body-no-write')

    def test_pr_body_never_resends_a_lost_write(self):
        self.rules({'match': ['--jq'], 'out': {'headRefOid': SHA, 'body': ''}}, {'match': ['-X PATCH'], **LOST})
        self.assertExit(79, self.pr_body())
        self.assertTrue(self.halt.exists())
        self.assertPinned('pr-body-lost')

    # ── approval ────────────────────────────────────────────────────────
    def approval(self, *args, **options):
        return self.run_cmd(sys.executable, SCRIPTS / 'super-board-approval.py', '--repo', 'Acme/App', *args, **options)

    def test_approval(self):
        plan = json.dumps({'human': [{'category': 'auth', 'why': 'x'}]})
        request = self.approval('--request', '--pr', '9', '--head', SHA, '--plan', plan).stdout
        done = comment(2, 'done', at='2026-10-01T11:00:00Z')
        self.rules(linked(SHA, 5), comments(5, comment(1, request), done), comments(9), ADMIN)
        result = self.approval('--pr', '9', '--head', SHA, '--plan', plan)
        self.assertExit(0, result)
        self.assertTrue(json.loads(result.stdout)['approved'], result.stdout)
        self.assertPinned('approval')
        graph = {'5': {'number': 5, 'needsYou': True}, '6': {'number': 6, 'needsYou': False}}
        result = self.approval('--deps', input=json.dumps(graph))
        self.assertExit(0, result)
        self.assertTrue(json.loads(result.stdout)['5']['needsYouDone'], result.stdout)
        self.assertPinned('approval-deps')

    def test_approval_that_cannot_be_read_halts(self):
        self.rules({'match': ['api graphql'], 'rc': 1, 'err': 'HTTP 502'})
        self.assertExit(79, self.approval('--pr', '9', '--head', SHA, '--plan', '{}'))
        self.assertPinned('approval-halted')

    # ── the merge gate ──────────────────────────────────────────────────
    def gate_world(self, **config):
        self.bare_origin()
        self.git('switch', '-q', '-c', 'feat')
        (self.root / 'a.txt').write_text('a\n')
        self.git('add', 'a.txt')
        self.git('commit', '-q', '-m', 'feat')
        self.git('push', '-q', 'origin', 'feat')
        self.git('switch', '-q', 'main')
        self.head = self.git('rev-parse', 'feat')
        self.calls()
        self.cfg = self.config('board', **{'repo': {'path': str(self.root), 'remote': REMOTE + '.git'}, 'base_branch': 'main',
                                           'verify_commands': ['true'], **config})

    def state(self, name='OPEN', head=None, **rule):
        return {'match': ['pr view', 'state,mergeCommit'], 'out': {
            'state': name, 'mergeCommit': {'oid': SHA} if name == 'MERGED' else None, 'headRefOid': head or self.head}, **rule}

    def gate_rules(self, *first):
        self.rules(*first, self.state(), {'match': ['pr view', 'labels'], 'out': METADATA}, {'match': ['pr view'], 'out': f'feat {self.head}\n'},
                   {'match': ['pr diff'], 'out': DIFF}, {'match': ['pr merge']})

    def gate(self, *args):
        return self.run_cmd(SCRIPTS / 'super-board-merge-gate.sh', '--config', self.cfg, '--pr', '9', '--expect-head', self.head, *args)

    def test_gate_merges(self):
        self.gate_world()
        self.gate_rules()
        message = self.temp / 'message.md'
        message.write_text('- x\n')
        self.assertExit(0, self.gate('--subject', '✨ [feat] x', '--body-file', message))
        self.assertPinned('gate-merge')

    def test_gate_without_a_remote_in_the_config(self):
        self.gate_world(repo={'path': str(self.root)})
        self.gate_rules()
        self.assertExit(0, self.gate())
        self.assertPinned('gate-no-remote')

    def test_gate_merges_nothing_that_is_not_open(self):
        self.gate_world()
        for name, code in (('MERGED', 0), ('CLOSED', 3)):
            self.gate_rules(self.state(name))
            self.assertExit(code, self.gate())
        self.assertPinned('gate-not-open')

    def test_gate_with_a_human_approval(self):
        self.gate_world(merge_policy={'default': 'human'})
        self.gate_rules(linked(self.head, 5), comments(5), comments(9), ADMIN)
        waiting = self.gate()
        self.assertExit(7, waiting)
        self.assertPinned('gate-waiting')
        request = next(line for line in waiting.stdout.splitlines() if line.startswith('approval-request: '))
        self.gate_rules(linked(self.head, 5), comments(5, comment(1, request), comment(2, 'done', at='2026-10-01T11:00:00Z')),
                        comments(9), ADMIN)
        self.assertExit(0, self.gate())
        self.assertPinned('gate-approved')

    def test_gate_reconciles_a_failed_merge(self):
        self.gate_world()
        for name, code, after in (('merged', 0, self.state('MERGED')), ('moved', 6, self.state(head='b' * 40)), ('unclear', 79, self.state())):
            with self.subTest(name):
                self.gate_rules(self.state(times=1), after, {'match': ['pr merge'], **LOST})
                self.assertExit(code, self.gate())
                self.assertEqual(self.halt.exists(), code == 79)
                self.assertPinned(f'gate-lost-{name}')

    # ── cleanup-wt ──────────────────────────────────────────────────────
    def test_cleanup_deletes_merged_remote_branches(self):
        self.bare_origin()
        names = [f'old-{n:02}' for n in range(22)]
        self.git('push', '-q', 'origin', *(f'main:{name}' for name in [*names, 'open']))
        self.git('fetch', '-q', 'origin')
        self.calls()
        self.rules({'match': ['--state open'], 'out': [{'number': 4, 'headRefName': 'open', 'baseRefName': 'main'}]},
                   {'match': ['--state merged'], 'out': [{'headRefName': 'x', 'headRefOid': SHA}]})
        result = self.run_cmd(sys.executable, ROOT / 'hooks/cleanup-wt.py', '--apply', '--remote-only', '--no-fetch')
        self.assertExit(0, result, 'deleted remote old-20, old-21')
        self.assertEqual(self.git('for-each-ref', '--format=%(refname:short)', cwd=self.temp / 'origin.git'), 'main\nopen')
        self.assertPinned('cleanup')

    def test_cleanup_keeps_remote_branches_when_the_open_changes_are_unknown(self):
        self.bare_origin()
        self.git('push', '-q', 'origin', 'main:old')
        self.git('fetch', '-q', 'origin')
        self.calls()
        self.rules({'match': ['pr list'], 'rc': 1})
        self.assertExit(0, self.run_cmd(sys.executable, ROOT / 'hooks/cleanup-wt.py', '--apply', '--remote-only', '--no-fetch'), 'remote branches are kept')
        self.assertFalse(self.halt.exists())
        self.assertPinned('cleanup-unknown')

    # ── super-collect ───────────────────────────────────────────────────
    def test_collect_reads_merged_changes(self):
        def page(number, cursor):
            empty = {'nodes': []}
            return {'data': {'search': {'pageInfo': {'hasNextPage': bool(cursor), 'endCursor': cursor}, 'nodes': [
                {'number': number, 'title': 'T', 'url': 'u', 'mergedAt': '2026-10-01T00:00:00Z', 'author': None,
                 'comments': empty, 'reviews': empty, 'reviewThreads': empty}]}}}
        self.rules({'match': ['cursor=C1'], 'out': page(2, None)}, {'match': ['api graphql'], 'out': page(1, 'C1')})
        cfg = self.config('board', repo={'remote': REMOTE})
        script = ROOT / 'skills/super-collect/scripts/collect_prs.py'
        result = self.run_cmd(sys.executable, script, '--config', cfg, 'list', '--since', '2026-09-01')
        self.assertExit(0, result)
        self.assertEqual([change['number'] for change in json.loads(result.stdout)['prs']], [1, 2])
        self.assertPinned('collect-history')
        self.rules({'match': ['api graphql'], 'rc': 1, 'err': 'HTTP 401'})
        self.assertExit(2, self.run_cmd(sys.executable, script, '--config', cfg, 'list', '--since', '2026-09-01'), 'HTTP 401')
        self.assertFalse(self.halt.exists())
        self.assertPinned('collect-history-failed')

    # ── the two ways super-qa pushes ────────────────────────────────────
    def push_as_written(self, prose):
        """Run the push command a skill tells its lane to run."""
        text = (ROOT / 'skills/super-qa' / prose).read_text(encoding='utf-8')
        command = re.search(r'(?:git push|(?:python3 )?[\w./-]*super-board-forge\.py change push)[^\n`&)]*', text)[0]
        self.assertExit(0, self.run_cmd('bash', '-c', command))

    def test_super_qa_pushes(self):
        self.bare_origin()
        (self.root / '.claude').mkdir()
        (self.root / '.claude/bin').symlink_to(SCRIPTS)
        self.git('switch', '-q', '-c', 'issue-5-x')
        self.push_as_written('references/iteration-preamble.md')
        self.assertPinned('push-new-branch')
        self.git('commit', '-q', '--allow-empty', '-m', 'evidence')
        self.push_as_written('SKILL.md')
        self.assertPinned('push-again')
        self.assertEqual(self.git('rev-parse', 'issue-5-x', cwd=self.temp / 'origin.git'), self.git('rev-parse', 'HEAD'))


if __name__ == '__main__':
    unittest.main()
