#!/usr/bin/env python3
"""The cards of one wave, when several machines share a GitLab board: claim them and give them back.
Only the run loop calls this (references/run-workflow.md, "Shared board"). The lock and the claim are
super-board-forge.py's; this decides which cards to ask for, and what a no means for the wave.

    super-board-wave-claim.py take --config <board> --cards <plan.json|-> [--run <uuid>] [--accept <n>=<sha|none>]...

take    Walks the plan's cards in its order and claims each, until this machine's slots are full or
        the list ends. Prints {run, slots, cards, skipped, person, unknown}. A card in cards has a claim:
        config is the only --config its lanes may use. skipped: somebody else has it, or it changed
        since the plan. person: a person has to look first, and it is not claimed. unknown: nobody
        could verify it, so it keeps its lock and its slot. Without --run it starts a run and names it.
        resume of a card: the branch, commit and change to go on with, fetched already; null when
        nobody began it. --accept: a person has looked at this commit of #n, so go on from it.

    super-board-wave-claim.py finish --config <claim config>
    super-board-wave-claim.py finish --config <board> --run <uuid>

finish  Ends one card, or all this run still holds: pushes what is committed, removes the card's
        clean worktrees, writes a checkpoint, puts a card in Building back to Ready, takes the bot
        off it and unlocks it. A card that is done is only let go. Prints {cards: [{number, lock:
        released|kept|lost, column, worktrees, reason}]}. kept: the work could not be saved, or
        nobody could verify that it was; its lock and worktree stay. Safe to repeat.

    super-board-wave-claim.py stop --config <board> [--run <uuid>]

stop    After the workflow is stopped: marks the run, so that take gives it nothing more (stopped:
        true), ends the processes that work with its claims in this clone, waits for a forge call
        that is under way, then finishes each card. --run when this clone has cards of several
        runs. A card of another living session, or one nobody watches any more, keeps its lock.

Exit: 0, also when no card was free or a lock was kept · 64 usage · 66 or 69 nothing may be dispatched, and what was
claimed is given back · 79 the run halted.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import uuid

sys.dont_write_bytecode = True
found = importlib.util.spec_from_file_location('super_board_forge', Path(__file__).resolve().with_name('super-board-forge.py'))
forge = importlib.util.module_from_spec(found)
found.loader.exec_module(forge)


# What a card waits for, when no lane has said it better.
NEXT = {'Ready': 'build', 'QA': 'qa', 'Review': 'review', 'Blocked': 'a person has to act first'}


OLD = 7 * 24 * 3600  # seconds after which the stop mark of a run that holds nothing here is cleared away
# A process that may be writing to GitLab: ours, or git itself. It is waited for, never killed.
FORGE_CALL = re.compile(r'super-(?:board|qa|review)-[\w-]+\.(?:py|sh)|^(?:\S*/)?(?:git|glab)\s')


def state_of(problem):
    """What a lock said, or None when it was not a lock that said no."""
    return (problem.data or {}).get('state')


def workers(config):
    """{pid: command} of the processes that name this claim's config, and of all they started. Not this one, nor what is above it."""
    rows = subprocess.run(['ps', '-axww', '-o', 'pid=,ppid=,stat=,command='], capture_output=True, text=True, errors='replace').stdout.splitlines()
    table = {int(pid): (int(parent), line) for pid, parent, state, line in (row.split(None, 3) for row in rows if len(row.split(None, 3)) == 4) if state[0] != 'Z'}
    above, pid = set(), os.getpid()
    while pid in table:
        above.add(pid)
        pid = table[pid][0]
    found = {pid for pid, (_, line) in table.items() if config in line}
    while more := {pid for pid, (parent, _) in table.items() if parent in found} - found:
        found |= more
    return {pid: table[pid][1] for pid in found - above}


def short(sha):
    return sha[:12] if sha else 'no commit'


def accepted(text):
    number, _, sha = text.partition('=')
    return forge.positive(number), sha if sha == 'none' else forge.full_sha(sha)


class Wave:
    def __init__(self, args):
        self.args = args
        self.adapter = forge.connect(args.config)
        if args.verb != 'stop':  # a stop is for a halted run too
            self.adapter.check()
        if not getattr(self.adapter, 'owner', None):
            raise forge.ForgeError(forge.CONFIG, f'{args.config} is not a board with distributed on')
        self.locks = self.adapter.locks()

    def here(self):
        """The issues this clone holds and still keeps alive."""
        return [row for row in self.locks.local() if row['name'].startswith('issue-') and row['supervised']]

    def of_this_machine(self):
        """How many cards this machine works on, in all its clones. A clone sees the others by their locks on the remote;
        a stale one there is not counted: nothing works on that card any more."""
        mine, known = self.locks.account['worker_id'], {row['claim']['claim_id'] for row in self.locks.local()}
        others = [row for row in self.locks.list() if row['name'].startswith('issue-') and row['claim'] and row['claim']['worker_id'] == mine
                  and row['claim']['claim_id'] not in known and not row['stale']]
        return len(self.here()) + len(others)

    # ── stop ────────────────────────────────────────────────────────────
    def stop_mark(self, run):
        return self.locks.folder.parent / 'stops' / run

    def stop(self):
        """No new card, no worker, no write under way: only then is a card handed over."""
        runs = sorted({row['claim']['run_id'] for row in self.locks.local() if row['name'].startswith('issue-')})
        run = self.args.run or (runs[0] if len(runs) == 1 else None)
        if len(runs) > 1 and not run:
            raise forge.ForgeError(forge.USAGE, f'this clone has cards of the runs {", ".join(runs)}: say which one with --run')
        if not run:
            return {'run': None, 'cards': []}
        self.stop_mark(run).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.stop_mark(run).touch()
        for mark in self.stop_mark(run).parent.iterdir():  # a run that ended long ago takes no card again
            if time.time() - mark.stat().st_mtime > OLD and not self.of_run(mark.name):
                mark.unlink(missing_ok=True)
        return {'run': run, 'cards': [self.stop_card(row) for row in self.of_run(run)]}

    def stop_card(self, row):
        config, here = self.config_of(row), forge.load('super-board-forge-claim.py').session()
        said = {'number': row['claim']['iid'], 'lock': 'kept', 'column': None, 'worktrees': [], 'reason': ''}
        if row['supervised'] and row['owner']['pid'] != here:
            return {**said, 'reason': f'the Claude session {row["owner"]["pid"]} works on it: it takes no new card now, and it has to stop its own lanes'}
        if left := self.end_workers(config):
            return {**said, 'reason': f'{left} still runs, so nobody knows whether a write is under way'}
        try:
            return self.end(row['handle'], config)
        except forge.ForgeError as problem:  # the run is halted
            return {**said, 'reason': str(problem)}

    def end_workers(self, config):
        """End what was started with this claim. A forge call may be in the middle of a write, so it gets time to
        come to its end. Returns what is still there, or ''."""
        for turn in range(300):
            found = workers(config)
            if not found:
                return ''
            for pid, line in found.items():
                if turn % 50 == 0 and not FORGE_CALL.search(line):
                    try:
                        os.kill(pid, signal.SIGKILL if turn else signal.SIGTERM)
                    except ProcessLookupError:
                        pass
            time.sleep(0.1)
        return '; '.join(f'{pid} {line[:120]}' for pid, line in found.items())

    # ── finish ──────────────────────────────────────────────────────────
    def finish(self):
        """One card by its claim's config, or all that this run still holds."""
        claim = self.adapter.board.config.get('claim')
        if claim:
            return {'cards': [self.end(claim['handle'], self.args.config)]}
        if not self.args.run:
            raise forge.ForgeError(forge.USAGE, 'finish needs the config of a claim, or the board and --run')
        return {'cards': [self.end(row['handle'], self.config_of(row)) for row in self.of_run(self.args.run)]}

    def of_run(self, run):
        return [row for row in self.locks.local() if row['name'].startswith('issue-') and row['claim']['run_id'] == run]

    def config_of(self, row):
        return str(self.locks.folder.parent / 'claims' / f'{row["name"]}.{row["claim"]["claim_id"]}.json')

    def end(self, handle, config):
        """Save the work, hand the card over, unlock. Whatever cannot be saved or verified keeps the lock."""
        saved = self.locks.open(handle)[1]
        claim, number = saved['claim'], saved['claim']['iid']
        row = {'number': number, 'lock': 'released', 'column': None, 'worktrees': [], 'reason': ''}
        if saved['state'] == 'RELEASED':
            return row
        trees = []
        try:
            with self.locks.owned(handle):
                pass
            now = self.adapter.read('now', number)
            row['column'] = 'Ready' if now['column'] == 'Building' else now['column']
            trees = self.worktrees(number)
            over = now['state'] != 'OPEN' or now['column'] == 'Done'
            self.save_work(number, trees, config, over)
            for tree in trees:
                forge.git('worktree', 'remove', tree['path'])
            if over:
                forge.call('claim', 'release', '--config', config)
            else:
                said = self.adapter.owner.checkpoint(number) or {}
                said = said if said.get('claim_id') == claim['claim_id'] else {}
                words = ('--tests', said.get('tests', ''), '--next', said.get('next') or NEXT.get(row['column'], 'look at the card'))
                if row['column']:
                    forge.call('claim', 'yield', '--column', row['column'], *words, '--config', config)
                else:  # a person took it off the board, and off it stays
                    forge.call('claim', 'checkpoint', *words, '--config', config)
                    forge.call('claim', 'release', '--config', config)
        except forge.ForgeError as problem:
            if problem.code == forge.HALTED and not state_of(problem):
                raise
            row.update(lock='lost' if state_of(problem) == 'LOST' else 'kept', reason=str(problem))
        row['worktrees'] = [tree['path'] for tree in trees if Path(tree['path']).exists()]
        return row

    def committed(self, trees):
        """Every change in these folders is in a commit that some branch has."""
        for tree in trees:
            if forge.git('status', '--porcelain', cwd=tree['path']) or not forge.git('rev-parse', 'HEAD', cwd=tree['path']):
                raise forge.ForgeError(forge.REFUSED, f'{tree["path"]} has work that is not committed')
            if not tree['branch'] and not forge.git('for-each-ref', '--count=1', '--contains', tree['head']):
                raise forge.ForgeError(forge.REFUSED, f'{tree["path"]} has commits that are on no branch')

    def save_work(self, number, trees, config, over):
        """Every commit of the card is on the remote, or on another branch, before its folders go."""
        self.committed(trees)
        there = {} if over else self.branches(number)
        for tree in trees:
            if tree['branch'] and not over and there.get(tree['branch']) != tree['head'] and forge.git('rev-list', '--count', tree['head'], '--not', '--remotes=origin') != '0':
                forge.call('change', 'push', '--worktree', tree['path'], '--config', config)

    def worktrees(self, number):
        """The board's worktrees of an issue in this clone: [{path, head, branch}]. Never the checkout itself."""
        home, trees = self.locks.folder.parent.parent.parent / '.claude/worktrees', []
        for block in forge.git('worktree', 'list', '--porcelain').split('\n\n'):
            said = dict(line.partition(' ')[::2] for line in block.splitlines())
            path, branch = Path(said.get('worktree', '/')), said.get('branch', '').removeprefix('refs/heads/')
            named = re.fullmatch(rf'issue-{number}(?:-.*)?', path.name)
            if home in path.parents and path.exists() and (named or self.adapter.owner.issue_of(branch) == number):
                trees.append({'path': str(path), 'head': said.get('HEAD'), 'branch': branch})
        return trees

    # ── take ────────────────────────────────────────────────────────────
    def take(self):
        # One clone of this machine at a time, or two would count the same free slots.
        with self.adapter.owner.lock.flock(self.adapter.identity_file().with_suffix('.slots')):
            return self.take_cards()

    def take_cards(self):
        run = self.args.run or str(uuid.uuid4())
        slots = max(0, self.adapter.board.config['max_workers'] - self.of_this_machine())
        wave = {'run': run, 'slots': slots, 'cards': [], 'skipped': [], 'person': [], 'unknown': []}
        for card in self.plan():
            if len(wave['cards']) + len(wave['unknown']) >= slots:
                break
            if self.stop_mark(run).exists():
                return self.stopped(wave)
            try:
                claim = forge.call('claim', 'take', str(card['number']), '--run', run, '--stage', card['lane'], '--column', card['status'], '--config', self.args.config)
            except forge.ForgeError as problem:
                self.refused(card, problem, wave)
            else:
                wave['cards'].append({**card, 'config': claim['config'], 'claim_id': claim['claim_id']})
                try:
                    wave['cards'][-1]['resume'] = self.resume(card['number'], claim)
                except forge.ForgeError as problem:
                    if state_of(problem) not in ('CHANGED', 'INVALID'):
                        self.give_back(problem, wave)
                    forge.call('claim', 'release', '--config', wave['cards'].pop()['config'])
                    self.refused(card, problem, wave)
        return wave

    def resume(self, number, claim):
        """Where to go on: the branch and commit of the last machine, here to check out. None for a card nobody began."""
        change, saved, accepted = claim['change'], claim['checkpoint'] or {}, dict(self.args.accept).get(number, '')
        there = self.branches(number)
        if len(there) > 1 and not change:
            self.person(number, f'#{number} has the branches {", ".join(sorted(there))} and no change says which one counts')
        branch = change['branch'] if change else next(iter(there), None)
        sha = there.get(branch)
        if change and sha != change['sha']:
            raise forge.ForgeError(forge.CLAIM_LOST, f'!{change["number"]} is at {change["sha"]} on GitLab, and {branch} at {sha}', {'state': 'CHANGED'})
        if saved and (not saved['current'] or saved['branch'] != branch):
            if accepted != (sha or 'none'):
                self.person(number, f'#{number} was left at {short(saved["sha"])} and is now at {short(sha)}: a person has to look at what came in between')
        if branch:
            self.fetch(number, branch, sha)
        self.clear(number, accepted == (sha or 'none'))
        if accepted == (sha or 'none'):
            try:
                forge.call('claim', 'checkpoint', '--next', 'go on: a person has looked at this commit', '--config', claim['config'])
            except forge.ForgeError as problem:
                if problem.code != forge.REFUSED or state_of(problem):
                    raise
                self.person(number, str(problem))
        return branch and {'branch': branch, 'sha': sha, 'change': change and change['number'], 'tests': saved.get('tests', ''), 'next': saved.get('next', '')}

    def clear(self, number, seen):
        """Make room for the lane: an earlier claim may have left folders and commits in this clone."""
        trees = self.worktrees(number)
        try:
            self.committed(trees)
        except forge.ForgeError as problem:
            self.person(number, str(problem))
        mine = forge.git('for-each-ref', '--format=%(refname:short)', f'refs/heads/issue-{number}-*', f'refs/heads/loop/issue-{number}').split()
        alone = [name for name in mine if forge.git('rev-list', '--count', name, '--not', '--remotes=origin') != '0']
        if alone and not seen:
            self.person(number, f'this clone has commits of {", ".join(alone)} that nobody pushed')
        for tree in trees:
            forge.git('worktree', 'remove', tree['path'])

    def branches(self, number):
        """{branch: SHA} of an issue's branches on the remote."""
        there = self.adapter.git.remote_branches([f'issue-{number}-*', f'loop/issue-{number}'])
        if there is None:
            raise forge.ForgeError(forge.REFUSED, 'the remote cannot be asked which branches it has')
        return there

    def fetch(self, number, branch, sha):
        """Exactly this branch: a plain fetch would bring every lock along."""
        ref = f'refs/remotes/origin/{branch}'
        done = self.adapter.git.run('fetch', '--no-tags', '--quiet', 'origin', f'+refs/heads/{branch}:{ref}')
        if done.returncode:
            raise forge.ForgeError(forge.REFUSED, f'{branch} cannot be fetched: {done.stderr.strip()[-300:]}')
        if forge.git('rev-parse', ref) != sha:
            raise forge.ForgeError(forge.CLAIM_LOST, f'{branch} of #{number} moved while it was fetched', {'state': 'CHANGED'})

    def person(self, number, reason):
        raise forge.ForgeError(forge.CONFIG, reason, {'state': 'INVALID', 'card': number})

    def plan(self):
        text = sys.stdin.read() if self.args.cards == '-' else Path(self.args.cards).read_text(encoding='utf-8')
        return json.loads(text)['cards']

    def refused(self, card, problem, wave):
        """A no about this card alone is a line in the answer; anything that would hit every card ends the wave."""
        row = {'number': card['number'], 'state': state_of(problem), 'reason': str(problem)}
        if problem.code == forge.CLAIM_LOST:
            wave['skipped'].append(row)
        elif (problem.data or {}).get('card') == card['number']:
            wave['person'].append(row)
        elif problem.code == forge.HALTED and row['state']:
            wave['unknown'].append(row)
        else:
            self.give_back(problem, wave)

    def let_go(self, cards):
        """(the cards that are free again, the cards that stay claimed)"""
        returned, kept = [], []
        for card in cards:
            try:
                forge.call('claim', 'release', '--config', card['config'])
                returned.append(card['number'])
            except forge.ForgeError as trouble:
                print(f'[wave] #{card["number"]} stays claimed: {trouble}', file=sys.stderr)
                kept.append(card['number'])
        return returned, kept

    def stopped(self, wave):
        returned, kept = self.let_go(wave['cards'])
        return {**wave, 'cards': [], 'stopped': True, 'returned': returned, 'kept': kept}

    def give_back(self, problem, wave):
        """Nothing of this wave may be dispatched, so nothing of it stays claimed. After a halt all of it does."""
        returned, kept = ([], [card['number'] for card in wave['cards']]) if problem.code == forge.HALTED else self.let_go(wave['cards'])
        raise forge.ForgeError(problem.code, str(problem), {'run': wave['run'], 'state': state_of(problem), 'reason': str(problem), 'returned': returned, 'kept': kept})


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(forge.USAGE, f'[wave] {self.prog}: {message}\n')


def main(argv):
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    verbs = parser.add_subparsers(dest='verb', required=True)
    take = verbs.add_parser('take', allow_abbrev=False)
    take.add_argument('--config', required=True)
    take.add_argument('--cards', required=True)
    take.add_argument('--run', type=forge.run_id)
    take.add_argument('--accept', type=accepted, action='append', default=[], metavar='N=SHA')
    finish = verbs.add_parser('finish', allow_abbrev=False)
    finish.add_argument('--config', required=True)
    finish.add_argument('--run', type=forge.run_id)
    stop = verbs.add_parser('stop', allow_abbrev=False)
    stop.add_argument('--config', required=True)
    stop.add_argument('--run', type=forge.run_id)
    args = parser.parse_args(argv)
    try:
        said = getattr(Wave(args), args.verb)()
    except forge.ForgeError as problem:
        print(json.dumps({'state': None, 'reason': str(problem), **(problem.data or {})}, ensure_ascii=False))
        print(f'[wave] {problem}', file=sys.stderr)
        return problem.code
    print(json.dumps(said, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
