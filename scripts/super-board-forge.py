#!/usr/bin/env python3
"""One command for every forge a board can live on. Spec: docs/adr/0001.

    super-board-forge.py <noun> <verb> [arguments] [--config <cfg>] [--repo <name>]
                         [--fields a,b] [--best-effort]

The verb comes before any flag, so a permission rule can match it. Output is JSON
with GitHub's field names; data a forge does not have is null. There is no raw API
verb: a missing operation becomes a new verb, added when a caller needs it.

Verbs
  board inspect               GitLab: is everything a run needs from the network in order? 66 when not,
                              with problems, warnings and fixes. --access: only the login and the project
  board inspect --columns     the board's columns, and the ids a move needs
  board inspect --id          the board's own id
  board inspect --title <t>   the board with this title, for a --config of its own; null on a
                              forge without board titles. --owner <o>: whose boards to search
  board setup                 GitLab: create the column labels and the issue board. Safe to repeat
  card list                   every card with its column; --item-list: see below
  card status <n>             the column of one card; 3 when it is not on the board
  card add <n>                put an issue on the board; prints the card's id. --url: the issue's. On a shared board
                              also "status", its column, for the --from of the move that follows
  card move <n> <column>...   move a card. With --id <card id>: into the first of these columns
                              the board has; --ids: the ids of board inspect --columns, plus
                              "project" from board inspect --id
                              On a shared board, --from <column>: where you saw the card. A card you have not claimed
                              needs it, and 11 when it is somewhere else by now. issue comment, label and close take it too
  issue get <n>               one issue
  issue list                  by --state open|closed|all, --label <l>, --limit n (default 100).
                              With comments: every open issue and its last 8 comments
  issue history               every issue ever filed: number, state, body
  issue create                --title, --body-file, --label (repeat it); prints number and url
  issue edit <n>              --title and --body-file: replace the title, the body, or both
  issue comment <n>           --body or --body-file; a file prints the comment's id and url.
                              --edit <id or url>: replace that comment
  issue label <n>             --add <label> and --remove <label> (repeat them)
  issue claim <n>             take the card for the bot and check nobody else did; 11 when lost.
                              --no-read-back: skip the check. --bot: default is the config's bot
  issue release <n>           remove the bot's claim. No bot: claim and release do nothing
  issue close <n>             done; --dropped: it will not be done
  label ensure <name>         create a label; --color
  issue comments <n>          every comment, with who wrote it and when
  change get <n>              one change
  change list                 by --state open|merged|closed|all, --limit n (default 100).
                              --head-prefix: the numbers of the open changes on such branches.
                              --search <words>: only changes that match
  change diff <n>             the full diff, checked against --meta <file>: the output of
                              change get --fields labels,files,additions,deletions,changedFiles,body
  change create               --title, --body-file; --draft, --base, --head, --label (repeat it).
                              Push the branch first. Prints number, ref and url
  change ready <n>            take it out of draft
  change body <n>             the body and the head it belongs to; --body-file writes it
  change comment <n>          --body or --body-file; a file prints the comment's id and url.
                              --edit <id or url>: replace that comment
  change note <n>             a note on one changed file: --path, --sha <full head>, --body-file.
                              On lines of it: --line, --start-line, --side new|old (default new).
                              --edit <id>: replace the text of a note
  change threads <n>          the notes and review threads: where, who, ids, whether resolved
  change resolve <n> <thread> resolve one thread, by its id in change threads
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
  lock list                   GitLab: every lock of the project, one owner per issue across machines. Output is
                              JSON, with --json or without. OWNED: this clone's. stale is only a warning
  lock inspect                one of them: --issue <n>, or --target <branch> for its merge lock
  lock probe                  for a person: can the bot create, renew and delete a lock here? Says what it would
                              do; --apply does it, on a lock of its own
  lock recover                for a person, a Maintainer: give back the lock of a machine that died. --issue <n> or
                              --target <branch>, --expected-oid <oid> as lock inspect shows it, --reason <text>. Says
                              what it found and would do; --apply --old-worker-stopped <worker id> does it: takes the
                              old bot off and leaves a note. --column <c> also moves the card
  claim take <n>              distributed boards only: take one issue for this session. --run <uuid>, --stage, and
                              --column <c>, where the plan saw it, and --head <sha> of its change. 11 when somebody has
                              it or it is not as planned. Prints the config a lane works with, and its change
  claim stage <stage>         which lane works now: build, qa, review or merge. --config is the claim's, as for the next one
  claim merge <n> --head <s>  lock the target branch of this change, for the merge gate only. --owner <pid>: the gate, which
                              has to live as long as the lock. 11 with {"state":"BUSY"} when another merge into it runs
  claim merge-end             that merge is settled: give the lock of the target back. 79 and it is kept while nobody
                              knows whether the change was merged. Safe to repeat
  claim yield                 hand the card over: checkpoint as above, move it to --column <c>, take the bot off, look that all
                              of it is so, then give the lock back. 79 and the lock is kept when something is in doubt
  claim release               take the bot off the issue and give its lock back; safe to repeat
  claim checkpoint            note on the issue what another machine needs to go on: the pushed branch and SHA, the change, the
                              stage, --tests <results>, --next <step>. 69 when a commit here is not pushed
  auth status                 who the forge CLI is logged in as; 66 when it is not
  auth bot                    GitLab, for a person: create the bot the config names, or give it a new token
                              on this machine. Safe to repeat. --maintainer: that role instead of Developer.
                              --as <bot>: on a shared board, which of distributed.bots this machine is
  auth renew                  GitLab, for a person: renew the bot's token. Refused while the board runs
  help --lane <lane>          what a lane agent must know about this board's forge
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
from contextlib import nullcontext
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from types import SimpleNamespace

NOT_FOUND, CLAIM_LOST, USAGE, CONFIG, REFUSED, HALTED = 3, 11, 64, 66, 69, 79
FORGES = ('github', 'gitlab')
ADAPTERS = {'github': 'super-board-forge-github.py', 'gitlab': 'super-board-forge-gitlab.py'}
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
    sys.dont_write_bytecode = True  # a run needs a clean tree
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


def gitlab_block(config, path):
    """The gitlab block with a clean url. It never holds a login."""
    block = config.get('gitlab') if isinstance(config.get('gitlab'), dict) else {}
    url, project = str(block.get('url', '')).rstrip('/'), block.get('project')
    found = re.fullmatch(r'https?://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::([0-9]{1,5}))?(?:/[\w.~-]+)*', url, re.ASCII)
    if not found or int(found[1] or 1) not in range(1, 65536):
        # Not repeated here: it may hold a token.
        raise ForgeError(CONFIG, f'{path}: gitlab.url must be http(s)://host[:port][/subpath], with no user, token or query in it')
    if not re.fullmatch(r'[\w.-]+(?:/[\w.-]+)+', str(project), re.ASCII):
        raise ForgeError(CONFIG, f'{path}: gitlab.project is {project!r}; use the full path, like group/team/app')
    return {**block, 'url': url, 'project': project}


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
    if forge_of(config) == 'gitlab':
        config['gitlab'] = gitlab_block(config, path)
    return config


def forge_of(config):
    return config.get('forge', 'github')


def board_key(config):
    """The forge and repo a config names."""
    if forge_of(config) == 'gitlab':
        return 'gitlab', config['gitlab']['url'].lower(), config['gitlab']['project'].lower()
    remote = (config.get('repo') or {}).get('remote')
    return 'github', (github_name(remote) or remote or '').lower()


def find_config(explicit=None, root=None, repo=None):
    """The config to use, or {} when the project has none. explicit: a path, or a config already read. Configs of one forge that
    name different repos give {'forge', 'ambiguous'}: enough for the halt file and for
    a call with --repo, an error for anything else. On GitLab --repo picks the config,
    which also says which server and which bot."""
    if explicit:
        return explicit if isinstance(explicit, dict) else read_config(explicit)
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
        same = [config for config in configs if repo and forge_of(config) == 'gitlab' and board_key(config)[2] == repo.lower()]
        if len({board_key(config) for config in same}) == 1:
            return same[0]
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
        self.config, self.config_file = find_config(config, repo=repo), None if isinstance(config, dict) else config
        self.forge = forge_of(self.config)
        self.repo_override = repo
        self.best_effort = best_effort
        self.machine = None  # who this machine is, when several share the board
        self.unsettled = False  # a write was sent and nobody knows what became of it
        self.sending = nullcontext  # goes around every single write; super-board-forge-claim.py puts a check there
        path = (self.config.get('repo') or {}).get('path') or ''
        # One halt file per checkout, also when --config points at another one.
        if config and os.path.isabs(path) and os.path.isdir(path):
            os.environ.setdefault('SB_REPO_PATH', path)

    def bot(self, given=None):
        """Who claims cards; '' when this board has no bot. On a shared board it is this machine's own."""
        if self.machine:
            return self.machine['bot']
        return given or (self.config.get('notifications') or {}).get('bot_identity') or self.config.get('bot_identity') or ''

    def gitlab(self):
        """The url and project of a GitLab board."""
        if 'gitlab' not in self.config:
            raise ForgeError(CONFIG, self.config['ambiguous'])
        return self.config['gitlab']

    def repo(self):
        """The one remote parser: --repo, the config, then origin. 66 when none names a repo.
        A GitLab board is named by its config only."""
        if self.repo_override:
            return self.repo_override
        if self.forge == 'gitlab':
            return self.gitlab()['project']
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
    found = load(ADAPTERS[board.forge]).Adapter(board, SimpleNamespace(**globals()))
    if 'distributed' in board.config:
        load('super-board-forge-claim.py').attach(found)
    return found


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


def comment_id(text):
    """An id, or the url of a comment, which ends in it."""
    found = re.fullmatch(r'(?:https?://\S*\D)?([0-9]+)', text)
    if not found:
        raise argparse.ArgumentTypeError(f'{text!r} is not the id or the url of a comment')
    return int(found[1])


def run_id(text):
    if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', text):
        raise argparse.ArgumentTypeError(f'{text!r} is not a UUID in lower case')
    return text


STAGES = ('build', 'qa', 'review', 'merge')
NUMBER = (('number',), {'type': positive})
STEP = [(('--tests',), {'default': ''}), (('--next',), {'required': True})]
BOT = (('--bot',), {})
SEEN = (('--from',), {'dest': 'seen', 'metavar': 'COLUMN'})
LIMIT = (('--limit',), {'type': positive, 'default': 100})
EDIT = (('--edit',), {'type': comment_id})
BODY = [(('--body',), {}), (('--body-file',), {}), EDIT]
LABELS = (('--label',), {'action': 'append', 'default': []})
DRAFT = [(('--title',), {'required': True}), (('--body-file',), {'required': True}), LABELS]

# What each kind of agent calls itself; `help --lane` prints the usage of these.
EVERY_LANE = ('run check', 'run guard', 'run quota', 'issue get', 'issue comments', 'issue comment', 'issue label')
WORKER = (*EVERY_LANE, 'issue claim', 'issue release', 'card status', 'card move', 'card list', 'change get', 'change list', 'change diff', 'change comment',
          'change threads', 'change resolve', 'change note', 'change push', 'repo raw-url', 'auth status', 'claim stage', 'claim checkpoint')
# On a shared board the claim's verbs take the place of the assignee's; elsewhere they do not exist.
ONLY_SHARED, NEVER_SHARED = ('claim stage', 'claim checkpoint'), ('issue claim', 'issue release')
LOCK_CODES = '''
Several machines share this board, and --config is the claim of your card. "state" in the JSON on stdout
is the answer of a lock, and it comes before the codes above:
  11  BUSY: another machine has that issue; leave it alone and go on
  66  INVALID: not your claim, or the branch or change of another card; nothing was sent
  79  LOST or UNKNOWN while run check passes: your card is not yours any more. Write nothing more, leave
      branch and worktree as they are, report lock-lost. The run goes on
'''
LANES = {
    'classify': EVERY_LANE,
    'preflight': (*EVERY_LANE, 'card status', 'card move', 'card list', 'change get', 'change list', 'change diff'),
    'build': (*WORKER, 'change create'),
    'qa': (*WORKER, 'change create', 'issue list'),
    'review': (*WORKER, 'change ready', 'issue close'),
}

# verb: (object whose fields it returns or None, takes --best-effort, arguments)
VERBS = {
    'board inspect': (None, True, [(('--columns',), {'action': 'store_true'}), (('--id',), {'action': 'store_true'}), (('--title',), {}), (('--owner',), {}),
                                   (('--access',), {'action': 'store_true'})]),
    'board setup': (None, False, []),
    'card list': ('card', True, [(('--item-list',), {'action': 'store_true'})]),
    'card status': (None, True, [NUMBER]),
    'card add': (None, True, [NUMBER, (('--url',), {})]),
    'card move': (None, True, [NUMBER, (('columns',), {'nargs': '+'}), (('--id',), {}), (('--ids',), {'type': json.loads, 'default': {}}), SEEN]),
    'issue get': ('issue', True, [NUMBER]),
    'issue list': ('issue', True, [(('--state',), {'choices': ('open', 'closed', 'all'), 'default': 'open'}), LIMIT, (('--label',), {})]),
    'issue history': ('issue', True, []),
    'issue create': (None, True, DRAFT),
    'issue edit': (None, True, [NUMBER, (('--title',), {}), (('--body-file',), {})]),
    'issue comments': (None, True, [NUMBER]),
    'issue comment': (None, True, [NUMBER, *BODY, SEEN]),
    'issue label': (None, True, [NUMBER, (('--add',), {'action': 'append', 'default': []}), (('--remove',), {'action': 'append', 'default': []}), SEEN]),
    'issue claim': (None, True, [NUMBER, BOT, (('--no-read-back',), {'action': 'store_true'})]),
    'issue release': (None, True, [NUMBER, BOT]),
    'issue close': (None, True, [NUMBER, (('--dropped',), {'action': 'store_true'}), SEEN]),
    'label ensure': (None, True, [(('name',), {}), (('--color',), {'required': True})]),
    'change list': ('change', True, [(('--state',), {'choices': ('open', 'merged', 'closed', 'all'), 'default': 'open'}), LIMIT,
                                       (('--head-prefix',), {}), (('--search',), {})]),
    'change get': ('change', True, [NUMBER]),
    'change diff': (None, True, [NUMBER, (('--meta',), {})]),
    'change create': (None, True, [*DRAFT, (('--draft',), {'action': 'store_true'}), (('--base',), {}), (('--head',), {})]),
    'change ready': (None, True, [NUMBER]),
    'change body': (None, True, [NUMBER, (('--body-file',), {})]),
    'change comment': (None, True, [NUMBER, *BODY]),
    'change note': (None, True, [NUMBER, (('--path',), {}), (('--sha',), {'type': full_sha}), (('--line',), {'type': positive}),
                                 (('--start-line',), {'type': positive}), (('--side',), {'choices': ('new', 'old'), 'default': 'new'}),
                                 (('--body-file',), {'required': True}), EDIT]),
    'change threads': (None, True, [NUMBER]),
    'change resolve': (None, True, [NUMBER, (('thread',), {})]),
    'change approval': (None, False, [NUMBER]),
    'change mergeable': (None, True, [NUMBER]),
    'change merge': (None, False, [NUMBER, (('--sha',), {'required': True, 'type': full_sha}), (('--subject',), {}), (('--body-file',), {})]),
    'change history': (None, True, [(('--since',), {'required': True, 'type': day}), (('--max',), {'type': positive, 'default': 200})]),
    'change push': (None, True, [(('--worktree',), {})]),
    'change prune': (None, True, [(('branches',), {'nargs': '+'})]),
    'repo raw-url': (None, True, [(('--sha',), {'required': True}), (('paths',), {'nargs': '+'})]),
    'user permission': (None, True, [(('login',), {})]),
    'repo get': ('repo', True, [(('--live',), {'action': 'store_true'})]),
    'lock list': (None, False, [(('--json',), {'action': 'store_true'})]),
    'lock inspect': (None, False, [(('--issue',), {'type': positive}), (('--target',), {}), (('--json',), {'action': 'store_true'})]),
    'lock probe': (None, False, [(('--apply',), {'action': 'store_true'})]),
    'lock recover': (None, False, [(('--issue',), {'type': positive}), (('--target',), {}), (('--expected-oid',), {'required': True, 'type': full_sha}), (('--reason',), {'required': True}),
                                   (('--column',), {}), (('--old-worker-stopped',), {}), (('--apply',), {'action': 'store_true'})]),
    'claim take': (None, False, [NUMBER, (('--run',), {'required': True, 'type': run_id}), (('--stage',), {'required': True, 'choices': STAGES}), (('--column',), {'required': True}), (('--head',), {'type': full_sha})]),
    'claim stage': (None, False, [(('stage',), {'choices': STAGES})]),
    'claim checkpoint': (None, False, STEP),
    'claim merge': (None, False, [NUMBER, (('--head',), {'required': True, 'type': full_sha}), (('--owner',), {'required': True, 'type': positive})]),
    'claim merge-end': (None, False, []),
    'claim yield': (None, False, [(('--column',), {'required': True}), *STEP]),
    'claim release': (None, False, []),
    'auth status': (None, True, []),
    'auth bot': (None, False, [(('--maintainer',), {'action': 'store_true'}), (('--as',), {'dest': 'bot'})]),
    'auth renew': (None, False, []),
    'help --lane': (None, False, [(('lane',), {'choices': tuple(LANES)})]),
    'run check': (None, False, []),
    'run halt': (None, False, [(('reason',), {})]),
    'run resume': (None, False, [(('--kind',), {}), (('--meta',), {}), (('replacement',), {'nargs': '*'})]),
    'run guard': (None, True, [(('min',), {'nargs': '?', 'type': positive, 'default': 200})]),
    'run quota': (None, True, []),
}


# verb: what it writes to on the forge. None: nothing, it reads or stays on this machine. operator: a person
# sets the board up with it. new: something without a number yet. With distributed on, everything else needs
# the lock of its issue; a verb that is not here does not run.
WRITES = {
    **dict.fromkeys(('board inspect', 'card list', 'card status', 'issue get', 'issue list', 'issue history', 'issue comments', 'change list', 'change get',
                     'change diff', 'change threads', 'change approval', 'change mergeable', 'change history', 'repo raw-url', 'user permission', 'repo get',
                     'lock list', 'lock inspect', 'auth status', 'help --lane', 'run check', 'run halt', 'run resume', 'run guard', 'run quota')),
    **dict.fromkeys(('board setup', 'auth bot', 'auth renew', 'lock probe', 'lock recover'), 'operator'),
    **dict.fromkeys(('issue create', 'label ensure'), 'new'),
    **dict.fromkeys(('card add', 'card move', 'issue edit', 'issue comment', 'issue label', 'issue claim', 'issue release', 'issue close'), 'issue'),
    **dict.fromkeys(('change ready', 'change body', 'change comment', 'change note', 'change resolve', 'change merge'), 'change'),
    **dict.fromkeys(('claim take', 'claim stage', 'claim checkpoint', 'claim merge', 'claim merge-end', 'claim yield', 'claim release'), 'claim'),
    **dict.fromkeys(('change create', 'change push', 'change prune'), 'branch'),
}

# verb: options of which exactly one must be given
ONE_OF = {'board inspect': ('columns', 'id', 'title', 'access'), 'lock inspect': ('issue', 'target'), 'lock recover': ('issue', 'target'), 'issue comment': ('body', 'body_file'), 'change comment': ('body', 'body_file')}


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
    if args.repo is not None and not re.fullmatch(r'\S+/\S+', args.repo):
        # Asking the forge would read as "no such project", and that halts the run.
        raise ForgeError(USAGE, f'--repo is {args.repo!r}; use the full name, like owner/app')
    if args.best_effort and not best_effort:
        raise ForgeError(USAGE, f'{name} does not take --best-effort')
    one_of = ONE_OF.get(name)
    given = sum(getattr(args, option) not in (None, False) for option in one_of or ())
    if one_of and given != 1 and (given or name != 'board inspect'):  # without any: the full check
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


def usage(verb):
    """This verb's lines of the text at the top of this file."""
    found = re.search(rf'^  {re.escape(verb)}(?: .*)?\n(?: {{10,}}.*\n)*', __doc__, re.M)
    return found[0]


def lane_help(lane, forge, config):
    """The one source for what the prompts of super-board-wave.js and super-board-lane.sh say about a forge."""
    shared = getattr(forge, 'owner', None)
    verbs = [verb for verb in LANES[lane] if verb not in (NEVER_SHARED if shared else ONLY_SHARED)]
    flag = f' --config {shlex.quote(os.path.abspath(config))}' if config else ''
    return f'''This board is on {forge.name}. Write a PR as {forge.example_ref} (the `ref` field); issues are #N everywhere.
{forge.name} details, read them when you need one: .claude/skills/super-board/references/forge/{forge.notes}

Every call to the forge, from the project root, never {forge.cli} itself:
  .claude/bin/super-board-forge.py <verb> <arguments>{flag}
The verb comes first. Output is JSON; --fields a,b picks fields (issue: {' '.join(FIELDS['issue'])};
change: {' '.join(FIELDS['change'])}).

Verbs of the {lane} lane
{''.join(usage(verb) for verb in verbs)}{forge.review_help if lane == 'review' else ''}
Exit codes
  64  the call was wrong and nothing was sent: fix the call and go on
  3   not found: that issue, PR, column or card does not exist; handle it for this card
  69  the forge refused: handle it for this card, do not send a write again
  79  halted: stop, make no more forge calls, keep claims, worktree, card and approval
{LOCK_CODES if shared else ''}'''


def call(*argv):
    """Run one verb and return its data. Raises ForgeError. For Python callers."""
    name, kind, args = parse(list(argv))
    board = Board(args.config, args.repo, args.best_effort)
    # These ask the forge about the checkout itself, or name what they want.
    named = args.repo or name.startswith('run ') or getattr(args, 'live', False) or getattr(args, 'title', None)
    if board.config.get('ambiguous') and not named:
        raise ForgeError(CONFIG, board.config['ambiguous'])
    if name == 'help --lane':
        return lane_help(args.lane, adapter(board), args.config)
    forge = adapter(board)
    owner, attribute = getattr(forge, 'owner', None), re.sub('[ -]', '_', name)
    method = getattr(forge, attribute, None) or getattr(owner, attribute, None)
    if not method:
        raise ForgeError(CONFIG, f'{name} needs a board with distributed on' if name.startswith('claim ') else f'{name} is not available on {forge.name}')
    with owner.writing(name, args) if owner else nullcontext():
        data = method(args)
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
