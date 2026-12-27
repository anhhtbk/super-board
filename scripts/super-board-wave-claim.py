#!/usr/bin/env python3
"""The cards of one wave, when several machines share a GitLab board: claim them and give them back.
Only the run loop calls this (references/run-workflow.md, "Shared board"). The lock and the claim are
super-board-forge.py's; this decides which cards to ask for, and what a no means for the wave.

    super-board-wave-claim.py take --config <board> --cards <plan.json|-> [--run <uuid>]

take    Walks the plan's cards in its order and claims each, until this machine's slots are full or
        the list ends. Prints {run, slots, cards, skipped, person, unknown}. A card in cards has a claim:
        config is the only --config its lanes may use. skipped: somebody else has it, or it changed
        since the plan. person: a person has to look first, and it is not claimed. unknown: nobody
        could verify it, so it keeps its lock and its slot. Without --run it starts a run and names it.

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
                wave['cards'].append({**card, **{name: claim[name] for name in ('config', 'claim_id', 'change', 'checkpoint')}})
        return wave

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
