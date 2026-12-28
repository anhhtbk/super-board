#!/usr/bin/env python3
"""super-board-needs.py: can THIS machine do the cards of a plan?

A ticket names what its work needs in one line of its Context (writing-standard.md, section 3):

    - **Needs:** env `OPENAI_API_KEY` · tool `ffmpeg` · url https://staging.example.com

The planner pipes its plan through here. A card this machine cannot do leaves `cards` and is
reported in `lacking`; a card whose line cannot be read goes to `flag`. Nothing is written
anywhere: another machine of a shared board may have what is missing here.

    super-board-needs.py --deps <deps.json>  < plan.json  > plan.json

  env   the key has a value in this machine's dotenv file (super-board-env-check.sh) or environment
  tool  the command is on PATH. It is looked up, never started
  url   the server answers below 500. One HEAD request, tried twice, no redirect followed

No line, or `none`, needs nothing. Values of keys are never printed.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ENV_CHECK = Path(__file__).resolve().with_name('super-board-env-check.sh')
FORMS = {'env': r'[A-Za-z_][A-Za-z0-9_]*', 'tool': r'[A-Za-z0-9][A-Za-z0-9._+-]*', 'url': r'https?://[^\s`]+'}
TIMEOUT = 5


def read(lines):
    """([(kind, name)], [what cannot be read]) of the Needs lines of one ticket."""
    needs, bad = [], []
    for item in (part.strip() for line in lines for part in line.split('·')):
        if not item or re.fullmatch(r'none\.?', item, re.I):
            continue
        kind, _, name = item.partition(' ')
        name = re.sub(r'^`(.*)`$', r'\1', name.strip())
        if kind not in FORMS or not re.fullmatch(FORMS[kind], name):
            bad.append(f'`{item.replace("`", "")}` is not `env KEY`, `tool command` or `url https://…`')
        elif kind == 'url' and not plain(name):
            # Not quoted: this text ends up in a comment, and the login would go with it.
            bad.append('a url must be a plain address, without a login, a query or a fragment')
        else:
            needs.append((kind, name))
    return needs, bad


def plain(url):
    try:
        parts = urllib.parse.urlsplit(url)
        return bool(parts.hostname) and '@' not in parts.netloc and not parts.query and not parts.fragment and (parts.port or True)
    except ValueError:
        return False


def env(key):
    """'' when the key has a value here, else what is wrong."""
    if os.environ.get(key):
        return ''
    root = os.environ.get('SB_REPO_PATH') or '.'
    said = subprocess.run(['bash', str(ENV_CHECK), key], capture_output=True, text=True, cwd=root if os.path.isdir(root) else '.')
    if said.returncode not in (0, 1):
        return 'could not be checked'
    state = said.stdout.split()[-1]
    return '' if state == 'present' else state


def tool(name):
    return '' if shutil.which(name) else 'not on PATH'


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None  # a redirect is an answer; where it leads is not asked


def url(address):
    opener, why = urllib.request.build_opener(Stay), ''
    for _ in range(2):
        try:
            opener.open(urllib.request.Request(address, method='HEAD'), timeout=TIMEOUT).close()
            return ''
        except urllib.error.HTTPError as answer:
            if answer.code < 500:
                return ''
            why = f'answers {answer.code}'
        except (OSError, http.client.HTTPException, ValueError):
            why = 'no answer'
    return why


CHECKS = {'env': env, 'tool': tool, 'url': url}


def split(plan, deps):
    """The plan with only the cards this machine can do."""
    asked = {card['number']: read((deps.get(str(card['number'])) or {}).get('needs') or []) for card in plan['cards']}
    every = sorted({need for needs, bad in asked.values() if not bad for need in needs})
    with ThreadPoolExecutor(8) as pool:
        wrong = dict(zip(every, pool.map(lambda need: CHECKS[need[0]](need[1]), every)))
    cards, lacking = [], []
    for card in plan['cards']:
        needs, bad = asked[card['number']]
        missing = [f'{kind} {name}: {wrong[kind, name]}' for kind, name in needs if wrong.get((kind, name))]
        if bad:
            plan['flag'].append({'number': card['number'], 'title': card['title'], 'why': 'the `Needs:` line in Context: ' + '; '.join(bad)})
        elif missing:
            lacking.append({**{key: card[key] for key in ('number', 'title', 'status')}, 'missing': missing})
        else:
            cards.append(card)
    return {**plan, 'cards': cards, 'lacking': lacking}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--deps', required=True)
    args = parser.parse_args()
    with open(args.deps, encoding='utf-8') as file:
        deps = json.load(file)
    json.dump(split(json.load(sys.stdin), deps), sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == '__main__':
    main()
