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

Exit: 0, also when no card was free · 64 usage · 66 or 69 nothing may be dispatched, and what was
claimed is given back · 79 the run halted.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys
import uuid

sys.dont_write_bytecode = True
found = importlib.util.spec_from_file_location('super_board_forge', Path(__file__).resolve().with_name('super-board-forge.py'))
forge = importlib.util.module_from_spec(found)
found.loader.exec_module(forge)


def state_of(problem):
    """What a lock said, or None when it was not a lock that said no."""
    return (problem.data or {}).get('state')


def short(sha):
    return sha[:12] if sha else 'no commit'


def accepted(text):
    number, _, sha = text.partition('=')
    return forge.positive(number), sha if sha == 'none' else forge.full_sha(sha)


class Wave:
    def __init__(self, args):
        self.args = args
        self.adapter = forge.connect(args.config)
        self.adapter.check()
        if not getattr(self.adapter, 'owner', None):
            raise forge.ForgeError(forge.CONFIG, f'{args.config} is not a board with distributed on')
        self.locks = self.adapter.locks()

    def here(self):
        """The issues this clone holds and still keeps alive."""
        return [row for row in self.locks.local() if row['name'].startswith('issue-') and row['supervised']]

    # ── take ────────────────────────────────────────────────────────────
    def take(self):
        run = self.args.run or str(uuid.uuid4())
        slots = max(0, self.adapter.board.config['max_workers'] - len(self.here()))
        wave = {'run': run, 'slots': slots, 'cards': [], 'skipped': [], 'person': [], 'unknown': []}
        for card in self.plan():
            if len(wave['cards']) + len(wave['unknown']) >= slots:
                break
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
        if accepted == (sha or 'none'):
            try:
                forge.call('claim', 'checkpoint', '--next', 'go on: a person has looked at this commit', '--config', claim['config'])
            except forge.ForgeError as problem:
                if problem.code != forge.REFUSED or state_of(problem):
                    raise
                self.person(number, str(problem))
        return branch and {'branch': branch, 'sha': sha, 'change': change and change['number'], 'tests': saved.get('tests', ''), 'next': saved.get('next', '')}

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

    def give_back(self, problem, wave):
        """Nothing of this wave may be dispatched, so nothing of it stays claimed. After a halt all of it does."""
        returned, kept = [], []
        for card in wave['cards']:
            try:
                if problem.code == forge.HALTED:
                    raise problem
                forge.call('claim', 'release', '--config', card['config'])
                returned.append(card['number'])
            except forge.ForgeError as trouble:
                print(f'[wave] #{card["number"]} stays claimed: {trouble}', file=sys.stderr)
                kept.append(card['number'])
        raise forge.ForgeError(problem.code, str(problem), {'run': wave['run'], 'state': state_of(problem), 'reason': str(problem), 'returned': returned, 'kept': kept})


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    verbs = parser.add_subparsers(dest='verb', required=True)
    take = verbs.add_parser('take', allow_abbrev=False)
    take.add_argument('--config', required=True)
    take.add_argument('--cards', required=True)
    take.add_argument('--run', type=forge.run_id)
    take.add_argument('--accept', type=accepted, action='append', default=[], metavar='N=SHA')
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
