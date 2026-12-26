#!/usr/bin/env python3
"""One command for every forge a board can live on. Spec: docs/adr/0001.

    super-board-forge.py <noun> <verb> [arguments] [--config <cfg>] [--repo <name>]
                         [--fields a,b] [--best-effort]

The verb comes before any flag, so a permission rule can match it. Output is JSON
with GitHub's field names; data a forge does not have is null. There is no raw API
verb: a missing operation becomes a new verb, added when a caller needs it.

Verbs
  board inspect --columns     the board's columns, and the ids a move needs
  board inspect --id          the board's own id
  board inspect --title <t>   the board with this title, for a --config of its own; null on a
                              forge without board titles. --owner <o>: whose boards to search
  card list                   every card with its column; --item-list: see below
  card add <n>                put an issue on the board; prints the card's id. --url: the issue's
  card move <n> <column>...   move a card. With --id <card id>: into the first of these columns
                              the board has; --ids: the ids of board inspect --columns, plus
                              "project" from board inspect --id
  issue get <n>               one issue
  issue list                  by --state open|closed|all, --limit n (default 100).
                              With comments: every open issue and its last 8 comments
  issue history               every issue ever filed: number, state, body
  issue create                --title, --body-file, --label (repeat it); prints number and url
  issue comment <n>           --body or --body-file
  issue label <n>             --add <label> and --remove <label> (repeat them)
  issue claim <n>             take the card for the bot and check nobody else did; 11 when lost.
                              --no-read-back: skip the check. --bot: default is the config's bot
  issue release <n>           remove the bot's claim. No bot: claim and release do nothing
  label ensure <name>         create a label; --color
  issue comments <n>          every comment, with who wrote it and when
  change get <n>              one change
  change list                 by --state open|merged|closed|all, --limit n (default 100).
                              --head-prefix: the numbers of the open changes on such branches
  change diff <n>             the full diff, checked against --meta <file>: the output of
                              change get --fields labels,files,additions,deletions,changedFiles,body
  change body <n>             the body and the head it belongs to; --body-file writes it
  change comment <n>          --body or --body-file
  change threads <n>          the review threads and whether they are resolved
  change approval <n>         head, state and linked issues, read in one piece
  change mergeable <n>        would the forge accept a merge, and why not; null when only
                              trying tells
  change merge <n> --sha <s>  squash-merge exactly this head; --subject, --body-file. For the
                              merge gate only. 69 with {"reason"} when it is clearly refused
  change history              merged changes with their discussion; --since <date>, --max n
  change push                 push the branch checked out here, or in --worktree <dir>
  change prune <branch>...    delete remote branches
  repo get                    the repo this board uses; --live asks the forge itself
  repo raw-url <path>...      image URLs pinned to the commit --sha, one per line. Offline
  user permission <user>      what this user may do in the repo
  run check                   exit 79 when the run is halted
  run halt <reason>           write the halt file (always exits 79)
  run resume                  clear it after the check its reason needs
  run guard [min]             check before a burst of calls (GitHub: may wait for quota)
  run quota                   the gh-quota-on-exit line, copied as is into a handoff

Which board: --config, else .claude/super-board/active, else configs/*.json when they
all name the same forge and repo. No config at all means GitHub and the origin remote.

--best-effort: one try, never checks or writes the halt file, never waits.
--item-list: GitHub only, reads the board with gh project item-list (100 times the quota).

Exit: 0 done · 3 not found · 11 claim lost · 64 called wrongly, nothing sent ·
      66 config · 69 the forge refused · 79 halted: stop calling the forge
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace

NOT_FOUND, CLAIM_LOST, USAGE, CONFIG, REFUSED, HALTED = 3, 11, 64, 66, 69, 79
FORGES = ('github', 'gitlab')
ADAPTERS = {'github': 'super-board-forge-github.py'}
STATE = Path('.claude/super-board')

# The whole data contract: a name outside its set exits 64.
FIELDS = {
    'card': ('number', 'title', 'url', 'labels', 'assignees', 'status', 'type', 'id'),
    'issue': ('number', 'title', 'body', 'url', 'state', 'stateReason', 'labels', 'comments', 'assignees', 'closed'),
    'change': ('number', 'ref', 'title', 'body', 'url', 'state', 'labels', 'comments', 'headRefName', 'headRefOid', 'baseRefName',
               'mergeCommit', 'files', 'additions', 'deletions', 'changedFiles'),
    'repo': ('nameWithOwner', 'owner', 'defaultBranchRef'),
}
# Verbs that can return only part of their object.
PARTIAL = {'issue history': ('number', 'state', 'stateReason', 'body')}
# What a list returns when --fields is not given; the rest costs more to read.
DEFAULTS = {
    'issue list': ('number', 'title', 'url', 'state', 'labels'),
    'change list': ('number', 'ref', 'title', 'url', 'state', 'headRefName'),
    'change get': ('number', 'ref', 'title', 'body', 'url', 'state', 'labels', 'headRefName', 'headRefOid', 'baseRefName', 'mergeCommit'),
}


class ForgeError(Exception):
    """A verb that did not succeed. `data` is printed as JSON when present."""

    def __init__(self, code, message='', data=None):
        super().__init__(message)
        self.code, self.data = code, data


def load(name):
    """Import a script that sits beside this one (their names have dashes)."""
    path = Path(__file__).resolve().with_name(name)
    spec = importlib.util.spec_from_file_location(path.stem.replace('-', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── which board ─────────────────────────────────────────────────────────

def git(*args, cwd=None):
    try:
        result = subprocess.run(['git', *args], capture_output=True, text=True, timeout=30, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return ''
    return result.stdout.strip() if result.returncode == 0 else ''


def github_name(remote):
    """owner/name from any way of writing a github.com remote, else ''."""
    text = re.sub(r'^(?:https?://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)', '', (remote or '').strip())
    text = re.sub(r'\.git$', '', text.rstrip('/'))
    return text if re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', text) else ''


def read_config(path):
    """Parse one config. Read once: the path may be a pipe."""
    try:
        config = json.loads(Path(path).read_text(encoding='utf-8'))
    except OSError:
        raise ForgeError(CONFIG, f'config not found: {path}') from None
    except ValueError as error:
        raise ForgeError(CONFIG, f'config is not valid JSON: {path}: {error}') from None
    if not isinstance(config, dict):
        raise ForgeError(CONFIG, f'config is not a JSON object: {path}')
    if config.get('forge', 'github') not in FORGES:
        raise ForgeError(CONFIG, f'{path}: "forge" is {config["forge"]!r}; use "github" or "gitlab"')
    return config


def forge_of(config):
    return config.get('forge', 'github')


def board_key(config):
    """The forge and repo a config names."""
    if forge_of(config) == 'gitlab':
        block = config.get('gitlab') or {}
        return 'gitlab', str(block.get('url', '')).rstrip('/'), block.get('project')
    remote = (config.get('repo') or {}).get('remote')
    return 'github', (github_name(remote) or remote or '').lower()


def find_config(explicit=None, root=None):
    """The config to use, or {} when the project has none. Configs of one forge that
    name different repos give {'forge', 'ambiguous'}: enough for the halt file and for
    a call with --repo, an error for anything else."""
    if explicit:
        return read_config(explicit)
    root = Path(root or git('rev-parse', '--show-toplevel') or '.')
    active = root / STATE / 'active'
    if active.is_file():
        return read_config(root / STATE / 'configs' / f'{active.read_text(encoding="utf-8").strip()}.json')
    paths = sorted((root / STATE / 'configs').glob('*.json'))
    configs = [read_config(path) for path in paths]
    if len({board_key(config) for config in configs}) > 1:
        message = 'several boards are configured (' + ', '.join(path.stem for path in paths) + '); pass --config <file>'
        if len({forge_of(config) for config in configs}) > 1:
            raise ForgeError(CONFIG, message)
        return {'forge': forge_of(configs[0]), 'ambiguous': message}
    if len({json.dumps(config.get('project'), sort_keys=True) for config in configs}) > 1:
        # Same repo, two GitHub projects: enough for a repo or a change, not for a card.
        return {**configs[0], 'project': None}
    return configs[0] if configs else {}


def on_gitlab(explicit=None):
    """True only when the board is certainly a GitLab one. The GitHub helpers ask
    this to refuse; a config problem is not theirs to report."""
    try:
        return forge_of(find_config(explicit)) == 'gitlab'
    except ForgeError:
        return False


class Board:
    """What an adapter needs to know about the call."""

    def __init__(self, config=None, repo=None, best_effort=False):
        self.config = find_config(config)
        self.forge = forge_of(self.config)
        self.repo_override = repo
        self.best_effort = best_effort
        path = (self.config.get('repo') or {}).get('path') or ''
        # One halt file per checkout, also when --config points at another one.
        if config and os.path.isabs(path) and os.path.isdir(path):
            os.environ.setdefault('SB_REPO_PATH', path)

    def bot(self, given=None):
        """Who claims cards; '' when this board has no bot."""
        return given or (self.config.get('notifications') or {}).get('bot_identity') or self.config.get('bot_identity') or ''

    def repo(self):
        """The one remote parser: --repo, the config, then origin. 66 when none names a repo."""
        if self.repo_override:
            return self.repo_override
        remote = (self.config.get('repo') or {}).get('remote') or git('remote', 'get-url', 'origin')
        name = github_name(remote)
        if not name:
            raise ForgeError(CONFIG, f'cannot tell which repo this is (remote: {remote or "none"}); '
                             'run /super-board onboard, or pass --config')
        return name


def halt_path():
    """The halt file of this checkout, the same one for every forge."""
    return load('super-board-github-read.py').halt_path()


def connect(config=None, repo=None, best_effort=False):
    """The adapter itself, for a Python caller that makes many calls."""
    return adapter(Board(config, repo, best_effort))


def adapter(board):
    if board.forge not in ADAPTERS:
        raise ForgeError(CONFIG, f'"forge": "{board.forge}" is not fully supported yet')
    return load(ADAPTERS[board.forge]).Adapter(board, SimpleNamespace(**globals()))


# ── verbs ───────────────────────────────────────────────────────────────

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ForgeError(USAGE, f'{self.prog}: {message}')


def positive(text):
    if not re.fullmatch(r'[0-9]+', text):
        raise argparse.ArgumentTypeError(f'{text!r} is not a number')
    return int(text)


def full_sha(text):
    if not re.fullmatch(r'[0-9a-f]{40}', text):
        raise argparse.ArgumentTypeError(f'{text!r} is not a full commit SHA')
    return text


def day(text):
    if not re.fullmatch(r'\d{4}-\d\d-\d\d', text):
        raise argparse.ArgumentTypeError(f'{text!r} is not a date like 2026-09-01')
    return text


def pick(kind, fields, data):
    """Only the asked-for fields, each present, null when the forge has none."""
    if isinstance(data, list):
        return [pick(kind, fields, item) for item in data]
    return {name: data.get(name) for name in fields}


NUMBER = (('number',), {'type': positive})
BOT = (('--bot',), {})
LIMIT = (('--limit',), {'type': positive, 'default': 100})
BODY = [(('--body',), {}), (('--body-file',), {})]

# verb: (object whose fields it returns or None, takes --best-effort, arguments)
VERBS = {
    'board inspect': (None, True, [(('--columns',), {'action': 'store_true'}), (('--id',), {'action': 'store_true'}), (('--title',), {}), (('--owner',), {})]),
    'card list': ('card', True, [(('--item-list',), {'action': 'store_true'})]),
    'card add': (None, True, [NUMBER, (('--url',), {})]),
    'card move': (None, True, [NUMBER, (('columns',), {'nargs': '+'}), (('--id',), {}), (('--ids',), {'type': json.loads, 'default': {}})]),
    'issue get': ('issue', True, [NUMBER]),
    'issue list': ('issue', True, [(('--state',), {'choices': ('open', 'closed', 'all'), 'default': 'open'}), LIMIT]),
    'issue history': ('issue', True, []),
    'issue create': (None, True, [(('--title',), {'required': True}), (('--body-file',), {'required': True}),
                                  (('--label',), {'action': 'append', 'default': []})]),
    'issue comments': (None, True, [NUMBER]),
    'issue comment': (None, True, [NUMBER, *BODY]),
    'issue label': (None, True, [NUMBER, (('--add',), {'action': 'append', 'default': []}), (('--remove',), {'action': 'append', 'default': []})]),
    'issue claim': (None, True, [NUMBER, BOT, (('--no-read-back',), {'action': 'store_true'})]),
    'issue release': (None, True, [NUMBER, BOT]),
    'label ensure': (None, True, [(('name',), {}), (('--color',), {'required': True})]),
    'change list': ('change', True, [(('--state',), {'choices': ('open', 'merged', 'closed', 'all'), 'default': 'open'}), LIMIT,
                                       (('--head-prefix',), {})]),
    'change get': ('change', True, [NUMBER]),
    'change diff': (None, True, [NUMBER, (('--meta',), {})]),
    'change body': (None, True, [NUMBER, (('--body-file',), {})]),
    'change comment': (None, True, [NUMBER, *BODY]),
    'change threads': (None, True, [NUMBER]),
    'change approval': (None, False, [NUMBER]),
    'change mergeable': (None, True, [NUMBER]),
    'change merge': (None, False, [NUMBER, (('--sha',), {'required': True, 'type': full_sha}), (('--subject',), {}), (('--body-file',), {})]),
    'change history': (None, True, [(('--since',), {'required': True, 'type': day}), (('--max',), {'type': positive, 'default': 200})]),
    'change push': (None, True, [(('--worktree',), {})]),
    'change prune': (None, True, [(('branches',), {'nargs': '+'})]),
    'repo raw-url': (None, True, [(('--sha',), {'required': True}), (('paths',), {'nargs': '+'})]),
    'user permission': (None, True, [(('login',), {})]),
    'repo get': ('repo', True, [(('--live',), {'action': 'store_true'})]),
    'run check': (None, False, []),
    'run halt': (None, False, [(('reason',), {})]),
    'run resume': (None, False, [(('--kind',), {}), (('--meta',), {}), (('replacement',), {'nargs': '*'})]),
    'run guard': (None, True, [(('min',), {'nargs': '?', 'type': positive, 'default': 200})]),
    'run quota': (None, True, []),
}


# verb: options of which exactly one must be given
ONE_OF = {'board inspect': ('columns', 'id', 'title'), 'issue comment': ('body', 'body_file'), 'change comment': ('body', 'body_file')}


def parse(argv):
    name = ' '.join(argv[:2])
    if name not in VERBS:
        raise ForgeError(USAGE, f'unknown verb: {name or "(none)"}. The verb comes first; known: ' + ', '.join(sorted(VERBS)))
    kind, best_effort, arguments = VERBS[name]
    parser = Parser(prog=f'super-board-forge.py {name}', add_help=False, allow_abbrev=False)
    parser.add_argument('--config')
    parser.add_argument('--repo')
    parser.add_argument('--best-effort', action='store_true')
    parser.add_argument('--fields')
    for flags, options in arguments:
        parser.add_argument(*flags, **options)
    args = parser.parse_args(argv[2:])
    if args.best_effort and not best_effort:
        raise ForgeError(USAGE, f'{name} does not take --best-effort')
    one_of = ONE_OF.get(name)
    if one_of and sum(getattr(args, option) not in (None, False) for option in one_of) != 1:
        raise ForgeError(USAGE, f'{name} takes exactly one of ' + ', '.join('--' + option.replace('_', '-') for option in one_of))
    allowed = PARTIAL.get(name) or FIELDS.get(kind, ())
    if args.fields is not None:
        args.fields = args.fields.split(',')
        unknown = [field for field in args.fields if field not in allowed]
        if unknown:
            raise ForgeError(USAGE, f'{name} has no field {", ".join(unknown)}; '
                             + (f'fields: {" ".join(allowed)}' if kind else 'it returns no fields'))
    elif kind:
        args.fields = list(DEFAULTS.get(name) or allowed)
    return name, kind, args


def call(*argv):
    """Run one verb and return its data. Raises ForgeError. For Python callers."""
    name, kind, args = parse(list(argv))
    board = Board(args.config, args.repo, args.best_effort)
    # These ask the forge about the checkout itself, or name what they want.
    named = args.repo or name.startswith('run ') or getattr(args, 'live', False) or getattr(args, 'title', None)
    if board.config.get('ambiguous') and not named:
        raise ForgeError(CONFIG, board.config['ambiguous'])
    data = getattr(adapter(board), re.sub('[ -]', '_', name))(args)
    return pick(kind, args.fields, data) if kind else data


def main(argv):
    if argv and argv[0] in ('-h', '--help'):
        print(__doc__.strip())
        return 0
    try:
        data = call(*argv)
    except ForgeError as error:
        if error.data is not None:
            print(json.dumps(error.data, ensure_ascii=False))
        if str(error):
            print(f'[forge] {error}', file=sys.stderr)
        return error.code
    if isinstance(data, str):
        print(data, end='' if not data or data.endswith('\n') else '\n')
    elif data is not None:
        print(json.dumps(data, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
