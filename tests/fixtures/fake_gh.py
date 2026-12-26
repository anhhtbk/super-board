#!/usr/bin/env python3
"""Recording fake gh. Put it on PATH as `gh` with install(); see forge_case.py.

Every call is appended to $FAKE_GH_LOG as one JSON array of its arguments, so a test
can pin the full list. The answer is the first rule in $FAKE_GH_RULES whose `match`
strings are all in the joined arguments: {match: [...], out, err, rc, times}. `times`
retires a rule after that many uses. An unexpected command is an error, never a guess.
"""
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
stdin = sys.stdin.read() if '--input' in args or '-' in args[-1:] else None
call = args if stdin is None else [*args, {'stdin': stdin}]
if os.environ.get('GH_REPO'):  # it decides which repo {owner}/{repo} is
    call = [*call, {'GH_REPO': os.environ['GH_REPO']}]
with open(os.environ['FAKE_GH_LOG'], 'a', encoding='utf-8') as log:
    log.write(json.dumps(call, ensure_ascii=False) + '\n')
rules_path = Path(os.environ['FAKE_GH_RULES'])
rules = json.loads(rules_path.read_text(encoding='utf-8'))
joined = ' '.join(args)
for rule in rules:
    if all(part in joined for part in rule['match']) and rule.get('times', 1) > 0:
        if 'times' in rule:
            rule['times'] -= 1
            rules_path.write_text(json.dumps(rules), encoding='utf-8')
        out = rule.get('out', '')
        sys.stdout.write(out if isinstance(out, str) else json.dumps(out))
        sys.stderr.write(rule.get('err', ''))
        sys.exit(rule.get('rc', 0))
print('fake gh: unexpected command: ' + joined, file=sys.stderr)
sys.exit(97)
