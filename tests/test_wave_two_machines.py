#!/usr/bin/env python3
"""T16: one card goes Build, QA, Review across two machines, with a stop on the first in the middle of QA.

Real: the planner, super-board-wave-claim.py, super-board-stop.sh, super-board-merge-gate.sh, the forge module with its supervisors, git over
HTTP to one bare remote, and super-board-wave.js under node, which decides what runs next and writes every prompt.
Simulated: GitLab (fake_glab.py) and the lane agents. An agent here is a function of this file. It runs the claim,
worktree and finish commands its prompt gives it, word for word, and does the rest of a lane in the fewest verbs."""
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from wave_case import FREE, ROOT, Barrier, WaveCase, issue, new_id  # noqa: E402

FORGE = '.claude/bin/super-board-forge.py'
AFTER = {'build': 'QA', 'qa': 'Review', 'review': 'Done'}


class Wave:
    """One launch of the workflow on one machine."""

    def __init__(self, case, machine, taken):
        self.case, self.machine, self.cards = case, machine, {card['number']: card for card in taken['cards']}
        args = {'configPath': str(machine.board), 'cards': taken['cards'], 'humanApprovesMerge': False}
        self.process = subprocess.Popen(['node', ROOT / 'tests/fixtures/run_wave.js', ROOT / 'workflows/super-board-wave.js', json.dumps(args)],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        case.addCleanup(self.cancel)

    def cancel(self):
        """What TaskStop does: no agent is started any more."""
        self.process.kill()
        self.process.communicate()

    def play(self, until=None):
        """Answer the agents in turn. until: the label to stop at, with its lane at work. Else the wave's result."""
        while True:
            said = json.loads(self.process.stdout.readline())
            if 'result' in said:
                self.process.wait()
                return said['result']
            kind, number = re.fullmatch(r'(\w+):#(\d+)', said['label']).groups()
            self.case.started[self.machine.bot, said['label']] += 1
            if said['label'] == until:
                self.held = said
                return self.begin(kind, int(number), said['prompt'])
            self.answer(said, getattr(self, kind, None) or self.lane)

    def answer(self, said, play):
        kind, number = said['label'].split(':#')
        self.process.stdin.write(json.dumps({'id': said['id'], 'answer': play(kind, int(number), said['prompt'])}) + '\n')
        self.process.stdin.flush()

    def go_on(self):
        """The lane play() stopped at does its work after all."""
        self.answer(self.held, self.work)

    # ── the agents ──────────────────────────────────────────────────────
    def run(self, command, code=0):
        done = self.machine.session.run('bash', '-c', command)
        self.case.assertExit(code, done)
        return done.stdout.strip()

    def preflight(self, kind, number, prompt):
        return {'verdicts': [{'number': number, 'verdict': 'proceed', 'detail': 'clean'}]}

    def classify(self, kind, number, prompt):
        return {'kind': 'feature', 'complexity': 'low'}

    def finish(self, kind, number, prompt):
        [row] = json.loads(self.run(next(line for line in prompt.splitlines() if line.startswith('python3 '))))['cards']
        return {name: row[name] for name in ('lock', 'column', 'reason')}

    def lane(self, kind, number, prompt):
        self.begin(kind, number, prompt)
        return self.work(kind, number, prompt)

    def tree(self, kind, number):
        return f'.claude/worktrees/issue-{number}-{kind}'

    def begin(self, kind, number, prompt):
        """Say in the lock what works now, and check the card's branch out."""
        if stage := re.search(rf'{re.escape(FORGE)} claim stage \w+ --config "[^"]+"', prompt):
            self.run(stage[0])
        tree, branch = self.tree(kind, number), f'issue-{number}-x'
        if again := re.search(r'git worktree add -B \S+ <your worktree> [0-9a-f]{40}', prompt):
            self.run(again[0].replace('<your worktree>', tree))
        else:
            self.run(f'git worktree add -q {"-b" if kind == "build" else ""} {branch if kind == "build" else tree} {tree if kind == "build" else branch}')

    def work(self, kind, number, prompt):
        given, tree = f'--config "{self.cards[number]["config"]}"', self.tree(kind, number)
        if kind == 'build':
            self.run(f'{FORGE} card move {number} Building {given}')
        if kind != 'review':
            self.run(f'echo {kind} >> {tree}/{number}.txt && git -C {tree} add {number}.txt && git -C {tree} commit -q -m "{kind} by {self.machine.bot}" && {FORGE} change push --worktree {tree} {given}')
            self.case.gitlab_sees()
            if kind == 'build':
                self.run(f'echo "Closes #{number}" > "$HOME/body.md" && {FORGE} change create --title "Card {number}" --head issue-{number}-x --base main --body-file "$HOME/body.md" {given}')
            self.case.gitlab_sees()
        words = re.search(rf'{re.escape(FORGE)} claim checkpoint [^\n]*?--config "[^"]+"', prompt)[0]
        self.run(words.replace('<what passed>', f'{kind} passed').replace('<what comes next>', f'after {kind}'))
        self.run(f'git worktree remove {tree}')
        if kind == 'review':
            change = self.case.change_of(number)
            self.run(f'.claude/bin/super-board-merge-gate.sh --pr {change["iid"]} --expect-head {change["sha"]} --lock-timeout 0 {given}')
            self.run(f'{FORGE} issue close {number} {given}')
        self.run(f'{FORGE} card move {number} {AFTER[kind]} {given}')
        return {'status': 'advanced', 'column': AFTER[kind], 'detail': 'ok'}


class TwoMachines(WaveCase):
    def setUp(self):
        super().setUp()
        self.settings.update(max_workers=1, base_branch='main', merge_policy={'default': 'auto'})
        # The stop of a board alone looks for its processes on the whole machine. Never from a test.
        (self.bin / 'pgrep').write_text('#!/bin/sh\nexit 1\n')
        (self.bin / 'pgrep').chmod(0o755)
        self.has(*(issue(number, f'Card {number}', labels=['status::ready', 'feature'], description=FREE) for number in (101, 102)))
        self.b, self.started = self.second(), Counter()
        for machine in (self.a, self.b):
            (machine.root / '.claude/bin').symlink_to(ROOT / 'scripts')
            # The gate fetches with the login of the person here. The empty helper drops those of the system.
            self.git('config', '--replace-all', 'credential.helper', '', cwd=machine.root)
            self.git('config', '--add', 'credential.helper', '!f() { echo username=oauth2; echo password=bot-token; }; f', cwd=machine.root)
            self.config(machine.board.stem, machine.root, **self.settings, repo={'path': str(machine.root)})
        self.git('commit', '-q', '--allow-empty', '-m', 'base', cwd=self.a.root)
        self.git('push', '-q', self.bare, 'HEAD:refs/heads/main', cwd=self.a.root)
        self.git('fetch', '-q', self.bare, 'main', cwd=self.b.root)
        self.git('reset', '-q', '--hard', 'FETCH_HEAD', cwd=self.b.root)
        self.calls()

    def change_of(self, number):
        [found] = [change for change in self.now()['changes'] if change['source_branch'] == f'issue-{number}-x']
        return found

    def gitlab_sees(self):
        """The fake GitLab has no repository, so it is told which branches there are and at which commit."""
        state, heads = self.now(), {ref.removeprefix('refs/heads/'): sha for ref, sha in self.refs().items()}
        for change in state['changes']:
            sha = change['sha'] = heads[change['source_branch']]
            git = lambda *args: self.git('--git-dir', self.bare, *args, f'main...{sha}')
            change['diff'] = git('diff') + '\n'
            change['files'] = [{'path': path, 'additions': int(more), 'deletions': int(less)} for more, less, path in (row.split('\t') for row in git('diff', '--numstat').splitlines())]
        self.gitlab({**state, 'branches': list(heads)})

    def planned(self, machine):
        path = machine.root / 'plan.json'
        done = machine.session.run('bash', '.claude/bin/super-board-wave-plan.sh', '--config', machine.board)
        path.write_text(json.dumps(self.said(0, done)))
        return path, json.loads(path.read_text())

    def take(self, machine, plan):
        return self.said(0, self.wave(machine, 'take', '--cards', plan))

    def at_work(self, wave, number):
        """A process the Tester has started, in the middle of its work."""
        gate = Barrier(1)
        worker = subprocess.Popen([sys.executable, '-c', f'import socket, time; socket.create_connection(("127.0.0.1", {gate.port})); time.sleep(600)', '--config', wave.cards[number]['config']],
                                  env=wave.machine.env, cwd=wave.machine.root / wave.tree('qa', number))
        self.addCleanup(lambda: (worker.kill(), worker.wait()))
        gate.gather()
        gate.open()
        return worker

    def owner(self, number):
        return self.issue(number)['assignees'], self.locked().get(number)

    def test_t16_a_stranded_card_that_went_on_meanwhile_is_not_put_back(self):
        """Between the plan of one machine and the write it leads to, the other one takes the card and hands it over."""
        self.update(101, labels=['status::building', 'feature'])
        self.assertEqual([card['number'] for card in self.planned(self.b)[1]['stranded']], [101])
        config = self.a.data('claim', 'take', '101', '--run', new_id(), '--stage', 'build', '--column', 'Building')['config']
        back = ('card', 'move', '101', 'Ready', '--from', 'Building')
        self.assertEqual(self.said(11, self.b.forge(*back))['state'], 'BUSY')
        self.a.data('card', 'move', '101', 'QA', config=config)
        self.a.data('claim', 'release', config=config)
        self.assertEqual(self.said(11, self.b.forge(*back))['state'], 'CHANGED')
        self.assertEqual((self.issue(101)['labels'].count('status::qa'), self.owner(101)), (1, ([], None)))

    def test_t16_a_card_stopped_on_one_machine_is_finished_on_the_other(self):
        # Each machine takes a card and works until its Tester is in the middle of the tests.
        first = self.take(self.a, self.planned(self.a)[0])
        plan, said = self.planned(self.b)
        self.assertEqual(([card['number'] for card in said['cards']], [card['number'] for card in said['locked']], said['stranded']), ([102], [101], []))
        second = self.take(self.b, plan)
        a, b = Wave(self, self.a, first), Wave(self, self.b, second)
        a.play(until='qa:#101')
        b.play(until='qa:#102')
        mine, theirs = self.at_work(a, 101), self.at_work(b, 102)
        at_stop, before, ref = self.change_of(101)['sha'], self.issue(102), self.refs()['refs/heads/sb-lock/v1/issue-102']

        # Machine A is stopped. Its card is handed over; the other machine notices nothing.
        a.cancel()
        [row] = self.said(0, self.a.session.run('bash', '.claude/bin/super-board-stop.sh', self.a.board.stem, '--run', first['run']))['cards']
        self.assertEqual((row['number'], row['lock'], row['column'], row['worktrees']), (101, 'released', 'QA', []))
        self.assertIsNotNone(mine.poll(), 'no orphan')
        self.assertEqual((self.owner(101), self.issue(101)['labels'].count('status::qa')), (([], None), 1))
        self.assertEqual((self.issue(102), self.refs()['refs/heads/sb-lock/v1/issue-102'], self.owner(102), theirs.poll()), (before, ref, (['robot2'], second['cards'][0]['claim_id']), None))

        # Machine B ends its own card, then goes on with the other one.
        theirs.kill()
        b.go_on()
        self.assertEqual([(card['number'], card['column'], card['lanesRun'], card['lock']['lock']) for card in b.play()['cards']],
                         [(102, 'Done', 'build:advanced → qa:advanced → review:advanced', 'released')])
        stale = self.planned(self.a)[0]  # A looks before B has the card, and asks after
        third = self.take(self.b, self.planned(self.b)[0])
        [card] = third['cards']
        self.assertEqual((card['number'], card['status'], card['lane'], card['resume']['branch'], card['resume']['sha'], card['resume']['change'], card['resume']['next']),
                         (101, 'QA', 'qa', 'issue-101-x', at_stop, self.change_of(101)['iid'], 'after build'))
        again = Wave(self, self.b, third)
        again.play(until='qa:#101')
        self.assertEqual(self.git('rev-parse', 'HEAD', cwd=self.b.root / again.tree('qa', 101)), at_stop)
        # In the middle of that, A gets nothing and puts nothing back.
        late = self.take(self.a, stale)
        self.assertEqual((late['cards'], [(one['number'], one['state']) for one in late['skipped']]), ([], [(101, 'BUSY')]))
        plan = self.planned(self.a)[1]
        self.assertEqual(([plan[name] for name in ('cards', 'sweep', 'resume', 'stranded')], [one['number'] for one in plan['locked']]), ([[], [], [], []], [101]))
        self.assertEqual(self.owner(101), (['robot2'], card['claim_id']), 'the last owner')
        again.go_on()
        self.assertEqual([(one['number'], one['column'], one['lanesRun'], one['lock']['lock']) for one in again.play()['cards']],
                         [(101, 'Done', 'qa:advanced → review:advanced', 'released')])

        # Every lane ran once, but for the one that was stopped.
        lanes = {key: count for key, count in self.started.items() if key[1].split(':')[0] in AFTER}
        self.assertEqual(lanes, {('robot', 'build:#101'): 1, ('robot', 'qa:#101'): 1, ('robot2', 'qa:#101'): 1, ('robot2', 'review:#101'): 1,
                                 ('robot2', 'build:#102'): 1, ('robot2', 'qa:#102'): 1, ('robot2', 'review:#102'): 1})
        # Every change of the world happened once: a change and a merge a card, a claim and its end, and one move a step.
        sent = self.written()
        self.assertEqual((sum(what.endswith('/merge_requests') for what, _ in sent), sum(what.endswith('/merge') for what, _ in sent)), (2, 2))
        self.assertEqual([(body['iid'], body['mode'], *body['names']) for what, body in sent if what == 'ASSIGN'],
                         [('101', 'APPEND', 'robot'), ('102', 'APPEND', 'robot2'), ('101', 'REMOVE', 'robot'), ('102', 'REMOVE', 'robot2'), ('101', 'APPEND', 'robot2'), ('101', 'REMOVE', 'robot2')])
        moves = {number: [body['add_labels'].removeprefix('status::') for what, body in sent if what.endswith(f'/issues/{number}') and 'add_labels' in body] for number in (101, 102)}
        self.assertEqual(moves, {101: ['building', 'qa', 'qa', 'review', 'done'], 102: ['building', 'qa', 'review', 'done']}, '#101 is put in QA once more by the handover')
        for number in (101, 102):
            self.assertEqual((self.issue(number)['state'], [name for name in self.issue(number)['labels'] if name.startswith('status::')], self.change_of(number)['state']), ('closed', ['status::done'], 'merged'))
        self.assertEqual((self.locked(), [ref for ref in self.refs() if 'sb-lock' in ref]), ({}, []))
        for machine in (self.a, self.b):
            self.assertEqual((machine.locks_local(), len(self.git('worktree', 'list', cwd=machine.root).splitlines())), ([], 1))


if __name__ == '__main__':
    unittest.main(verbosity=2)
