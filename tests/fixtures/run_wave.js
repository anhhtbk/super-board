// Runs the body of super-board-wave.js as the Workflow tool does: cards side by side, stages in order.
// Every agent it asks for is a line on stdout ({id, label, prompt}); the answer is a line on stdin ({id, answer}).
// The last line is {result}. A test plays the agents (test_wave_two_machines.py).
const fs = require('fs')
const [, , script, args] = process.argv
const src = fs.readFileSync(script, 'utf8').replace(/^export const meta/m, 'const meta')
const AsyncFunction = (async () => {}).constructor
const say = (line) => process.stdout.write(JSON.stringify(line) + '\n')
const waiting = new Map()
let asked = 0
const agent = (prompt, { label }) => new Promise((resolve) => { waiting.set(++asked, resolve); say({ id: asked, label, prompt }) })
const pipeline = (items, ...stages) => Promise.all(items.map(async (item) => {
  let value = await stages[0](item)
  for (const stage of stages.slice(1)) value = await stage(value, item)
  return value
}))
require('readline').createInterface({ input: process.stdin }).on('line', (line) => {
  const { id, answer } = JSON.parse(line)
  waiting.get(id)(answer)
  waiting.delete(id)
})
new AsyncFunction('args', 'agent', 'pipeline', 'log', src)(JSON.parse(args), agent, pipeline, () => {})
  .then((result) => { say({ result }); process.exit(0) }, (error) => { console.error(error); process.exit(1) })
