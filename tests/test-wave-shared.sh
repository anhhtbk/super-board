#!/usr/bin/env bash
# A wave on a board that several machines share (cards that carry a claim): the claim's
# config is the only one its agents are given, a lost lock ends its card and no other,
# and a card is handed over when its lanes are through. The script body runs under node;
# the agents are stubs, so this shows what they are told and when, not what they do.
set -euo pipefail
cd "$(dirname "$0")"

node - ../workflows/super-board-wave.js <<'JS'
const fs = require('fs')
const src = fs.readFileSync(process.argv[2], 'utf8').replace(/^export const meta/m, 'const meta')
const AsyncFunction = (async () => {}).constructor
const run = async (cards, answers = {}) => {
  const labels = [], prompts = {}, schemas = {}
  const agent = async (prompt, opts) => {
    labels.push(opts.label); prompts[opts.label] = prompt; schemas[opts.label] = JSON.stringify(opts.schema)
    if (opts.label in answers) return answers[opts.label]
    const [kind, number] = [opts.label.split(':')[0], Number(opts.label.split('#')[1])]
    if (kind === 'preflight') return { verdicts: opts.label.split(':')[1].split(',').map((n) => ({ number: Number(n.slice(1)), verdict: 'proceed', detail: 'clean' })) }
    if (kind === 'classify') return { kind: 'feature', complexity: 'low' }
    if (kind === 'finish') return { lock: 'released', column: 'Done', reason: '' }
    return { status: 'advanced', column: kind === 'review' ? 'Done' : 'next', detail: 'ok' }
  }
  const pipeline = async (items, ...stages) => {
    const out = []
    for (const item of items) { let v = item; for (const [i, s] of stages.entries()) v = i ? await s(v, item) : await s(item); out.push(v) }
    return out
  }
  const out = await new AsyncFunction('args', 'agent', 'pipeline', 'log', src)({ configPath: 'board.json', cards }, agent, pipeline, () => {})
  return { out, labels, prompts, schemas }
}
const fail = (m) => { console.error('FAIL: ' + m); process.exit(1) }
const eq = (a, b, m) => JSON.stringify(a) === JSON.stringify(b) || fail(m + ': ' + JSON.stringify(a) + ' is not ' + JSON.stringify(b))
const config = (n) => '/repo/.git/super-board/claims/issue-' + n + '.c' + n + '.json'
const plain = (number, status = 'Ready') => ({ number, status, title: 't' + number, labels: [], lane: { Ready: 'build', QA: 'qa', Review: 'review' }[status] })
const card = (number, status, resume = null) => ({ ...plain(number, status), config: config(number), claim_id: 'c' + number, resume })
const lost = { status: 'lock-lost', column: 'Building', detail: 'the lock is not ours any more' }

;(async () => {
  // 1. Every agent of a card gets that card's claim and nothing else to write with.
  const { out, labels, prompts } = await run([card(1), card(2)])
  eq(labels.slice().sort(), ['build', 'classify', 'finish', 'preflight', 'qa', 'review'].flatMap((l) => [l + ':#1', l + ':#2']), 'one agent of each kind for each card')
  for (const [label, prompt] of Object.entries(prompts)) {
    const n = Number(label.split('#')[1])
    prompt.includes(config(n)) || fail(label + ' is not given its claim')
    ;/board\.json/.test(prompt) && fail(label + ' is given the config of the board')
    prompt.includes(config(3 - n)) && fail(label + ' is given the claim of another card')
  }
  prompts['qa:#1'].includes('SUPER_QA_CONFIG="' + config(1) + '"') || fail('the Tester must file bugs with its claim')

  // 2. The stage follows the lane; the lane that claim take was for is not set again.
  ;/claim stage/.test(prompts['build:#1']) && fail('the first lane has its stage from claim take')
  for (const lane of ['qa', 'review']) prompts[lane + ':#1'].includes('claim stage ' + lane + ' --config "' + config(1) + '"') || fail(lane + ' must say in the lock that it works now')
  for (const lane of ['build', 'qa', 'review']) prompts[lane + ':#1'].includes('claim checkpoint') || fail(lane + ' must save where it is')
  ;/claim (take|yield|release)/.test(Object.values(prompts).join('\n').replace(/Never run[^\n]*/g, '')) && fail('no agent may be told to claim or let go')

  // 3. The card is handed over after its last lane, and the answer says what became of the lock.
  labels.indexOf('finish:#1') > labels.indexOf('review:#1') || fail('handed over before the last lane ended')
  prompts['finish:#1'].includes('python3 .claude/bin/super-board-wave-claim.py finish --config "' + config(1) + '"') || fail('finish must run the one command')
  eq(out.cards.map((c) => [c.number, c.finalStatus, c.lock.lock]), [[1, 'advanced', 'released'], [2, 'advanced', 'released']], 'the wave says what became of each lock')

  // 4. A lost lock ends that card where it is: no next lane, no handover, and the wave goes on.
  for (const at of ['preflight', 'classify', 'build', 'qa', 'review']) {
    const answer = at === 'preflight' ? { verdicts: [{ number: 1, verdict: 'lock-lost', detail: lost.detail }] } : at === 'classify' ? { kind: 'feature', complexity: 'low', status: 'lock-lost' } : lost
    const one = await run([card(1), card(2)], { [at + ':#1']: answer })
    eq([one.out.halted, one.out.cards.map((c) => [c.finalStatus, c.lock.lock])], [false, [['lock-lost', 'lost'], ['advanced', 'released']]], 'lost in ' + at)
    one.labels.includes('finish:#1') && fail('a lost card must not be handed over: ' + at)
    const order = ['build', 'qa', 'review']
    order.slice(order.indexOf(at) + 1).some((lane) => one.labels.includes(lane + ':#1')) && fail('a lane ran without the lock: ' + one.labels)
    one.schemas[at + ':#1'].includes('"lock-lost"') || fail(at + ' cannot say lock-lost')
  }

  // 5. A halted run hands nothing over: the claims stay for whoever resumes it.
  const halt = await run([card(1), card(2)], { 'qa:#1': { status: 'halted', column: 'QA', detail: 'required read failed' } })
  eq([halt.out.halted, halt.labels.filter((l) => l.startsWith('finish')), halt.out.cards.map((c) => c.lock.lock)], [true, [], ['kept', 'kept']], 'a halt keeps every claim')
  const late = await run([card(1), card(2)], { 'finish:#1': { lock: 'halted', reason: 'the push has no known outcome' } })
  eq([late.out.halted, late.labels.includes('build:#2')], [true, false], 'a handover that halts the run stops the wave')

  // 6. A blocked card is handed over too: nobody holds a card that waits for a person.
  const blocked = await run([card(1)], { 'build:#1': { status: 'blocked', column: 'Blocked', detail: 'needs a key' }, 'finish:#1': null })
  eq([blocked.labels.includes('finish:#1'), blocked.out.cards[0].finalStatus, blocked.out.cards[0].lock.lock], [true, 'blocked', 'unknown'], 'no answer is not a released lock')

  // 7. Work that another machine began goes on at its commit, on its branch and its change.
  const on = await run([card(1, 'QA', { branch: 'issue-1-export', sha: 'a'.repeat(40), change: 5, tests: '3 passed', next: 'qa: "look" at it' })])
  for (const word of ['issue-1-export', 'a'.repeat(40), 'change 5', '3 passed']) on.prompts['qa:#1'].includes(word) || fail('the Tester is not told ' + word)
  on.prompts['review:#1'].includes('a'.repeat(40)) && fail('the commit is only true for the first lane')
  ;/started this card/.test(prompts['build:#1']) && fail('nothing to go on with, and the Builder is told so')

  // 8. The target branch is being merged into: the card waits in Review, no failure, no halt.
  const busy = await run([card(1, 'Review'), card(2)], { 'review:#1': { status: 'merge-busy', column: 'Review', detail: 'main is locked by claim c9' } })
  eq([busy.out.halted, busy.out.cards.map((c) => [c.finalStatus, c.lock.lock])], [false, [['merge-busy', 'released'], ['advanced', 'released']]], 'a busy target ends one card')
  busy.labels.includes('finish:#1') || fail('a card that waits for its merge must be handed over')
  busy.schemas['review:#1'].includes('"merge-busy"') || fail('the Reviewer cannot say merge-busy')
  ;/exit 4[^\n]*status=merge-busy/.test(busy.prompts['review:#1']) || fail('the Reviewer is not told what exit 4 of the gate means')
  ;/merge-busy/.test(busy.prompts['build:#2'] + busy.prompts['qa:#2']) && fail('only the Reviewer merges')

  // 9. Half a claim is a caller's mistake; no claims at all is the wave there always was.
  await run([card(1), plain(2)]).then(() => fail('a card without a claim ran beside one with'), (e) => /claim/.test(e.message) || fail(e.message))
  const off = await run([plain(1), plain(2)])
  eq(off.labels, ['preflight:#1,#2', 'classify:#1', 'build:#1', 'qa:#1', 'review:#1', 'classify:#2', 'build:#2', 'qa:#2', 'review:#2'], 'agents without a shared board')
  ;/claim stage|claim checkpoint|lock-lost|merge-busy|SUPER_QA_CONFIG|wave-claim/.test(JSON.stringify([off.prompts, off.schemas, off.out])) && fail('a board of one machine is told about locks')
  'lock' in off.out.cards[0] && fail('a board of one machine has no locks to report')
  console.log('PASS: wave on a shared board (9 scenarios)')
})().catch((e) => { console.error(e); process.exit(1) })
JS
