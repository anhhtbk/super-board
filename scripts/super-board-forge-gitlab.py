#!/usr/bin/env python3
"""GitLab side of super-board-forge.py: self-managed CE, Free tier. Imported by it, never
run on its own. How GitLab behaves, and what was tried: docs/gitlab-forge/gitlab.md.

Every call is one glab api call, addressed by the board's config and never by the
checkout's remotes. A required read is a method named read_*: it gets three tries, each
checked for completeness, and its name and arguments go in the halt file so run resume
can repeat it.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shlex
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlencode, urlsplit

# The columns in board order. The labels are fixed: docs/adr/0002.
COLUMNS = {'status::backlog': 'Backlog', 'status::ready': 'Ready', 'status::building': 'Building', 'status::qa': 'QA',
           'status::review': 'Review', 'status::blocked': 'Blocked', 'status::done': 'Done'}
COLORS = ('#6B7280', '#428BCA', '#ED9121', '#8E44AD', '#0E7490', '#C0392B', '#2E7D32')
DROPPED = 'dropped'
# Which lanes a card takes. issue label adds only a label that exists.
ROUTES = {'feature': '#1D76DB', 'bug': '#D73A4A', 'qa': '#8E44AD'}
# What a lane puts on a card for people to see.
MARKS = {'needs-you': '#F1C40F', 'loop:in-build': '#FFA500', 'loop:in-qa': '#FFA500', 'loop:in-review': '#FFA500'}
BOARD = 'super-board'
PAGE = 100
# A host may cut a command off after two minutes, so a longer wait is a halt.
LONGEST_WAIT = 90
SEARCHED = 500
GLAB, GITLAB = (1, 139, 0), (19, 7, 0)
ROLES = {30: 'write', 40: 'maintain', 50: 'admin'}
NAMED = {30: 'Developer', 40: 'Maintainer', 50: 'Owner'}
# A bot's token lives a year, the most GitLab allows, and is announced a month before it ends.
TOKEN_DAYS, SOON = 365, 30

# What would send a call to another server, or as someone else than the config says.
REDIRECTS = ('GITLAB_HOST', 'GITLAB_URI', 'GL_HOST', 'GITLAB_API_HOST', 'GITLAB_REPO', 'GITLAB_GROUP', 'GITLAB_SUBFOLDER',
             'GLAB_API_PROTOCOL', 'GLAB_CA_CERT', 'GLAB_SKIP_TLS_VERIFY', 'GLAB_ENABLE_CI_AUTOLOGIN')
LOGINS = ('GITLAB_TOKEN', 'GITLAB_ACCESS_TOKEN', 'OAUTH_TOKEN', 'GITLAB_JOB_TOKEN')

CARDS_QUERY = '''query($project:ID!,$labels:[String!],$after:String){project(fullPath:$project){
  issues(or:{labelNames:$labels},sort:RELATIVE_POSITION_ASC,first:100,after:$after){count pageInfo{hasNextPage endCursor}
    nodes{iid title webUrl state labels(first:100){nodes{title}} assignees{nodes{username}}}}}}'''

# The dependency graph: bodies and the last comments of every open issue.
OPEN_ISSUES_QUERY = '''query($project:ID!,$after:String){project(fullPath:$project){
  issues(state:opened,sort:CREATED_DESC,first:100,after:$after){count pageInfo{hasNextPage endCursor}
    nodes{iid title description state labels(first:100){nodes{title}} notes(filter:ONLY_COMMENTS,last:8){nodes{body}}}}}}'''

ISSUE_HISTORY_QUERY = '''query($project:ID!,$after:String){project(fullPath:$project){
  issues(sort:CREATED_DESC,first:100,after:$after){count pageInfo{hasNextPage endCursor}
    nodes{iid state description labels(first:100){nodes{title}}}}}}'''

DIFF_STATS_QUERY = '''query($project:ID!,$iids:[String!]){project(fullPath:$project){
  mergeRequests(iids:$iids,first:100){nodes{iid diffHeadSha diffStats{path additions deletions}
    diffStatsSummary{additions deletions fileCount}}}}}'''

HISTORY_QUERY = '''query($project:ID!,$since:Time!,$first:Int!,$after:String){project(fullPath:$project){
  mergeRequests(state:merged,mergedAfter:$since,sort:MERGED_AT_DESC,first:$first,after:$after){pageInfo{hasNextPage endCursor}
    nodes{iid title webUrl mergedAt author{username bot}
      notes(filter:ONLY_COMMENTS,first:100){pageInfo{hasNextPage} nodes{body resolvable resolved author{username bot}
        discussion{id} position{newPath oldPath}}}}}}}'''

# APPEND leaves an assignee who is already there; PUT assignee_ids would replace them.
ASSIGN = '''mutation($project:ID!,$iid:String!,$names:[String!]!,$mode:MutationOperationMode!){
  issueSetAssignees(input:{projectPath:$project,iid:$iid,assigneeUsernames:$names,operationMode:$mode}){errors}}'''

# What GitLab takes for "still a draft" at the start of a title.
DRAFT = re.compile(r'\A\s*(?:(?:\[draft\]|\(draft\)|draft:|draft\s-\s|draft$)\s*)+', re.I)

# Why GitLab will not merge a change now: its detailed_merge_status, and what the gate calls it.
# A state that is in neither list is an unknown one, and nothing merges on it.
BLOCKERS = {'conflict': 'conflict', 'need_rebase': 'need_rebase', 'draft_status': 'draft', 'discussions_not_resolved': 'threads',
            'ci_must_pass': 'pipeline', 'ci_still_running': 'pipeline_running', 'not_open': 'not_open', **{name: name for name in (
                'commits_status', 'not_approved', 'requested_changes', 'merge_request_blocked', 'status_checks_must_pass', 'security_policy_violations',
                'jira_association_missing', 'locked_paths', 'locked_lfs_files', 'title_regex', 'merge_time')}}
SETTLING = ('checking', 'unchecked', 'preparing', 'approvals_syncing')
RUNNING = ('created', 'waiting_for_resource', 'preparing', 'pending', 'running', 'scheduled')

# The checks one by one: the status names only the first that fails.
CHECKS_QUERY = '''query($project:ID!,$iid:String!){project(fullPath:$project){mergeRequest(iid:$iid){mergeabilityChecks{identifier status}}}}'''

AUTHOR_NOTE = '<!-- super-board:author-note v1'

# GitLab's own words for closing an issue: more than GitHub has, and one word may name several.
ISSUE_REF = r'(?:https?://[^\s#]+/-/(?:issues|work_items)/\d+|(?:[\w.-]+(?:/[\w.-]+)+)?#\d+)'
CLOSES = re.compile(r'\b(?:clos(?:e[sd]?|ing)|fix(?:e[sd]|ing)?|resolv(?:e[sd]?|ing)|implement(?:s|ed|ing)?):?\s+'
                    rf'((?:(?:issues?\s+)?{ISSUE_REF}(?:\s*,?\s+and\s+|\s*,\s*|\s+)?)+)', re.I)

# A change that does a part of an issue says Refs #N.
LINKS = re.compile(CLOSES.pattern.replace('(?:', '(?:refs?|', 1), re.I)

BOTS_QUERY = 'query($ids:[ID!]){users(ids:$ids,first:100){nodes{id bot}}}'


class Problem(Exception):
    """A call that brought no usable answer. final: trying again cannot help."""

    def __init__(self, message, final=False, attempts=None, **limit):
        super().__init__(message)
        self.final, self.attempts, self.limit = final, attempts, limit


class Missing(Exception):
    """GitLab answered, and the thing asked for is not there."""


class Unclear(Exception):
    """A write that may or may not have been done."""


class Answer:
    """What one glab api --include call printed."""

    def __init__(self, stdout, stderr):
        self.stderr = stderr.decode('utf-8', 'replace').strip()
        # The status line ends in \n and the headers in \r\n. Nothing at all: no answer came.
        head, _, self.text = (re.split(r'(\r?\n\r?\n)', stdout.decode('utf-8', 'replace'), maxsplit=1) + ['', ''])[:3]
        lines = head.splitlines() or ['']
        status = re.match(r'HTTP/\S+ (\d{3})', lines[0])
        self.status = int(status[1]) if status else 0
        self.headers = {name.strip().lower(): value.strip() for name, _, value in (line.partition(':') for line in lines[1:])}

    def json(self):
        try:
            return json.loads(self.text)
        except ValueError:
            return None

    def errors(self):
        """GraphQL's own errors: they come with HTTP 200."""
        value = self.json()
        found = value.get('errors') if isinstance(value, dict) else None
        return [error for error in found if isinstance(error, dict)] if isinstance(found, list) else []

    def limit(self):
        """(name, seconds to wait) when GitLab refused for a rate limit, else None. Nothing was done then."""
        for error in self.errors():
            extra = error.get('extensions') or {}
            if extra.get('error_type') == 'rate_limited':
                return extra.get('limit') or 'unnamed', seconds(extra.get('retry_after_seconds'))
        named = re.search(r'rate limited by ([\w.-]+)', self.stderr)
        if self.status == 429 or named:
            return self.headers.get('ratelimit-name') or (named[1] if named else 'unnamed'), seconds(self.headers.get('retry-after'))
        return None

    def passing(self):
        """Did GitLab fail, rather than refuse?"""
        return self.status in (0, 408) or self.status >= 500 or any(
            re.search(r'internal server error|time(?:d )?out|try again', str(error.get('message')), re.I) for error in self.errors())

    def said(self):
        value = self.json()
        value = value if isinstance(value, dict) else {}
        words = value.get('message') or value.get('error') or '; '.join(str(error.get('message')) for error in self.errors())
        words = words if isinstance(words, str) else json.dumps(words, ensure_ascii=False)
        return f'HTTP {self.status}: {words or self.stderr or "no reason given"}' if self.status else self.stderr or 'glab said nothing'


def seconds(value):
    return int(value) if re.fullmatch(r'\d+', str(value)) else 60


def version(text):
    found = re.search(r'(\d+)\.(\d+)\.(\d+)', text)
    return tuple(map(int, found.groups())) if found else (0, 0, 0)


def dotted(numbers):
    return '.'.join(map(str, numbers))


def role(level):
    return next((name for least, name in (*sorted(ROLES.items(), reverse=True), (20, 'triage'), (10, 'read')) if level >= least), 'none')


def today():
    """GitLab counts the days of a token in UTC."""
    return datetime.now(timezone.utc).date()


def in_a_year():
    return (today() + timedelta(days=TOKEN_DAYS)).isoformat()


def left(ends):
    """Days until a token ends; None when it never does."""
    return (date.fromisoformat(ends) - today()).days if ends else None


def names(labels):
    """The labels a caller sees: columns are not labels to it."""
    return [{'name': label} for label in labels if label not in COLUMNS]


def titles(node):
    found = [label['title'] for label in node['labels']['nodes']]
    if len(found) == 100:
        raise Problem(f'#{node["iid"]} has 100 labels or more, so its column cannot be read for sure', final=True)
    return found


def state(value):
    """OPEN, CLOSED or MERGED. 'locked' is a merge in progress: read it again."""
    known = {'opened': 'OPEN', 'closed': 'CLOSED', 'merged': 'MERGED'}
    if value not in known:
        raise Problem(f'the state reads {value!r}')
    return known[value]


def reason(value, labels):
    return 'NOT_PLANNED' if value == 'closed' and DROPPED in labels else None


def part_of(diff, old, new):
    """What a raw diff says about one file, from its first hunk on."""
    def written(name):
        """git puts a name with anything unusual in it in quotes, byte by byte."""
        special = {7: 'a', 8: 'b', 9: 't', 10: 'n', 11: 'v', 12: 'f', 13: 'r', 34: '"', 92: '\\'}
        done = ''.join('\\' + special[byte] if byte in special else chr(byte) if 32 <= byte < 127 else f'\\{byte:03o}' for byte in name.encode())
        return f'"{done}"' if done != name else name
    first = f'diff --git {written(f"a/{old}")} {written(f"b/{new}")}'
    for part in re.split(r'^(?=diff --git )', diff, flags=re.M):
        head, _, rest = part.partition('\n')
        if head == first:
            start = re.search(r'^@@ ', rest, re.M)
            return rest[start.start():] if start else ''
    return ''


def locate(diff, side, line):
    """(old, new, type) of one line of a file. type is new for an added line, old for a removed
    one and None for one both sides have, which GitLab takes only with both numbers."""
    old = new = 1

    def is_it():
        return line == (new if side == 'new' else old)
    for row in diff.split('\n'):  # not splitlines, which also cuts at a form feed inside a line
        hunk = re.match(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', row)
        if hunk:
            # An empty side names the line before it.
            old_start, new_start = int(hunk[1]) + (hunk[2] == '0'), int(hunk[3]) + (hunk[4] == '0')
            if line < (new_start if side == 'new' else old_start):
                break
            old, new = old_start, new_start
        elif row[:1] == '+':
            if side == 'new' and is_it():
                return old, new, 'new'
            new += 1
        elif row[:1] == '-':
            if side == 'old' and is_it():
                return old, new, 'old'
            old += 1
        elif row[:1] == ' ':
            if is_it():
                return old, new, None
            old, new = old + 1, new + 1
    # Between two hunks, or after the last one: both sides are the same there.
    away = line - (new if side == 'new' else old)
    return old + away, new + away, None


def body_links(body, url, project, words=CLOSES):
    """The issues of this project a description closes."""
    found, home = set(), f'{url}/{project}/-/'.lower()
    for run in words.findall(body):
        for word in re.findall(ISSUE_REF, run):
            place, _, number = word.rpartition('#') if '#' in word else word.rpartition('/')
            if place.lower() in ('', project.lower(), f'{home}issues', f'{home}work_items'):
                found.add(int(number))
    return found


def covers(rule, branch):
    """Does a protected-branch rule apply? * stands for anything, a slash too; case counts."""
    return bool(re.fullmatch('.*'.join(map(re.escape, rule.split('*'))), branch, re.S))


def person(author):
    author = author or {}
    return {'login': author.get('username'), 'bot': author.get('bot')}


def tail(gid):
    """The number or hash at the end of a GraphQL id."""
    return str(gid).rsplit('/', 1)[-1]


class Adapter:
    name, cli, example_ref, notes = 'GitLab', 'glab', '!12', 'gitlab.md'
    one_numbering = False
    review_help = '''
The merge gate waits up to 30 minutes for a pipeline the project requires. It holds no lock and has sent nothing
until then. If your host ends a command sooner, run the gate in the background, or start the same command again.
'''

    def __init__(self, board, forge):
        self.board, self.forge = board, forge
        self.reader = forge.load('super-board-github-read.py')
        self.git = forge.load('super-board-forge-git.py').Git(self)
        self.environment, self.logins, self.as_user = None, {}, False

    def fail(self, code, message, data=None):
        raise self.forge.ForgeError(code, message, data)

    # ── one call ────────────────────────────────────────────────────────
    @property
    def url(self):
        return self.board.gitlab()['url']

    def path(self):
        return f'projects/{quote(self.board.repo(), safe="")}'

    def env(self):
        """The environment of every glab call. Nothing is saved, and glab's own login stays as it is."""
        if self.environment is None:
            bot, parts = '' if self.as_user else self.board.bot(), urlsplit(self.url)
            drop = REDIRECTS + (LOGINS if bot else ())
            env = {name: value for name, value in os.environ.items() if name not in drop}
            env.update(GITLAB_HOST=parts.netloc, GLAB_API_PROTOCOL=parts.scheme, GLAB_NO_PROMPT='1', NO_COLOR='1', GLAB_CHECK_UPDATE='false')
            if parts.path:
                env['GITLAB_SUBFOLDER'] = parts.path.strip('/')
            authority = self.forge.git('config', '--type=path', '--get-urlmatch', 'http.sslCAInfo', self.url)
            if authority:
                env['GLAB_CA_CERT'] = authority
            if bot:
                env['GITLAB_TOKEN'] = self.token()
            self.environment = env
        return self.environment

    def git_login(self, cwd=None):
        """The git options that make one command work as the bot, whatever the user has set up. Nothing
        is saved. A CA that git knows for this address applies by itself. Without a bot: none."""
        if not self.board.bot():
            return []
        if cwd not in self.logins:
            self.logins[cwd] = self.bot_login(cwd)
        return self.logins[cwd]

    def bot_login(self, cwd):
        self.token()
        git, clean = self.forge.git, f'{self.url}/{self.board.repo()}.git'
        self.check_netrc()
        written = {url for name in ('url', 'pushurl') for url in git('config', '--get-all', f'remote.origin.{name}', cwd=cwd).splitlines()}

        def goes_to(*options):
            return {url for push in ([], ['--push']) for url in git(*options, 'remote', 'get-url', *push, '--all', 'origin', cwd=cwd).splitlines()}
        there = goes_to()
        if not there or not all(re.search(rf'[/:]{re.escape(self.board.repo())}(?:\.git)?/?$', url, re.I) for url in there):
            self.fail(self.forge.CONFIG, f'origin is not {self.board.repo()}, the project of this board; the bot pushes nowhere else')
        helper = f'!f() {{ test "$1" = get && echo username=oauth2 && printf password= && tr -d "[:space:]" < {shlex.quote(str(self.token_file()))} && echo; }}; f'
        settings = ['credential.helper=', f'credential.{clean}.helper={helper}', f'http.{clean}.proactiveAuth=basic', f'http.{clean}.extraHeader=',
                    *(f'url.{clean}.{name}={url}' for url in sorted(written) for name in ('insteadOf', 'pushInsteadOf'))]
        options = [part for setting in settings for part in ('-c', setting)]
        if goes_to(*options) != {clean}:
            self.fail(self.forge.CONFIG, f'a url.*.insteadOf rule in your git config sends origin elsewhere than {clean}; remove it for this address')
        return options

    def check_netrc(self):
        """Before 2.46 git cannot be told to skip .netrc, and would push as whoever it names."""
        version = re.search(r'(\d+)\.(\d+)', self.forge.git('--version'))
        if version and (int(version[1]), int(version[2])) >= (2, 46):
            return
        for path in (Path.home() / '.netrc', Path.home() / '_netrc'):
            try:
                words = path.read_text(encoding='utf-8', errors='replace').split()
            except OSError:
                continue
            host = urlsplit(self.url).hostname
            if 'default' in words or any(pair == ('machine', host) for pair in zip(words, words[1:])):
                self.fail(self.forge.CONFIG, f'{path} has a login for {host}, and this git would push with it instead of the bot\'s: '
                          'update git to 2.46 or newer, or remove that entry')

    def token_file(self):
        """The bot's token, one file per project, outside the repo."""
        block = self.board.gitlab()
        return Path.home() / '.config/super-board' / (quote(f'{block["url"].split("://", 1)[1]}/{block["project"]}', safe='') + '.token')

    def identity_file(self):
        """Who this machine is on a shared board; never copied to another one."""
        return self.token_file().with_suffix('.worker.json')

    def token(self):
        path = self.token_file()
        try:
            token = path.read_text(encoding='utf-8').strip()
        except (OSError, ValueError):
            token = ''
        if not token or re.search(r'\s', token):
            self.fail(self.forge.CONFIG, f'the bot {self.board.bot()} has no usable token in {path}; run /super-board onboard to issue one, or auth bot')
        return token

    def glab(self, arguments, data=None):
        """One glab api call. A lost connection is an Answer with status 0."""
        command = ['glab', 'api', '--include', *arguments]
        if data is not None:
            command += ['--input', '-', '-H', 'Content-Type: application/json']
        try:
            result = subprocess.run(command, input=b'' if data is None else json.dumps(data).encode(), capture_output=True, timeout=30, env=self.env())
        except subprocess.TimeoutExpired:
            return Answer(b'', b'no answer within 30 s')
        except OSError as error:
            self.fail(self.forge.CONFIG, f'glab could not run: {error}. Install glab 1.139.0 or newer')
        answer = Answer(result.stdout, result.stderr)
        if not answer.status and re.search(r'x509|failed to verify certificate|certificate signed by', answer.stderr):
            self.fail(self.forge.CONFIG, f'the certificate of {self.url} is not trusted: {answer.stderr}\n'
                      + self.name_the_authority())
        return answer

    def send(self, arguments, data):
        """One call that writes. The check of the claim goes around it, and around no waiting."""
        with self.board.sending():
            return self.glab(arguments, data)

    def ask(self, arguments, data=None, call=None):
        """One call, sent again once when GitLab refused it for a rate limit: nothing was done then."""
        call = call or self.glab
        answer = call(arguments, data)
        limit = answer.limit()
        if limit and limit[1] <= LONGEST_WAIT and not self.board.best_effort:
            wait = limit[1] + random.uniform(1, 5)
            print(f'[forge] rate limit {limit[0]}: waiting {wait:.0f} s, then one more try', file=sys.stderr)
            time.sleep(wait * self.pace())
            answer = call(arguments, data)
            limit = answer.limit()
        if limit:
            again = int(time.time()) + limit[1]
            raise Problem(f'GitLab refused a call for its rate limit {limit[0]}; the next try is allowed at {clock(again)}. Ask an admin to add '
                          'this user to the allowlist of that limit, or lower max_workers', final=True, limit=limit[0], retry_at=again)
        return answer

    @staticmethod
    def pace():
        """Tests make waiting free."""
        return max(0.0, float(os.environ.get('SB_GITHUB_RETRY_DELAY', '1')))

    # ── reading ─────────────────────────────────────────────────────────
    def get(self, path, **query):
        """One page over REST: (value, headers)."""
        answer = self.ask([path + (f'?{urlencode(query)}' if query else '')])
        if answer.status == 404 and 'Project Not Found' not in answer.text:
            raise Missing(answer.said())
        if answer.status != 200:
            raise Problem(answer.said(), final=not answer.passing())
        return answer, answer.headers

    def one(self, path, kind=dict, **query):
        answer, _ = self.get(path, **query)
        value = answer.json()
        if not isinstance(value, kind):
            raise Problem(f'{path} is not the JSON it should be')
        return value

    def many(self, path, most=None, **query):
        """Every item of a REST list, or the first most of them."""
        items, page = [], '1'
        while page and (most is None or len(items) < most):
            answer, headers = self.get(path, per_page=PAGE, page=page, **query)
            value = answer.json()
            if not isinstance(value, list) or 'x-next-page' not in headers:
                raise Problem(f'page {page} of {path} is incomplete')
            items += value
            if headers['x-next-page'] and not value:
                raise Problem(f'page {page} of {path} is empty but not the last')
            page = headers['x-next-page']
        if len({item.get('id') for item in items}) != len(items):
            raise Problem(f'{path} changed while it was read')
        return items if most is None else items[:most]

    def graphql(self, query, **variables):
        answer = self.ask(['graphql'], {'query': query, 'variables': variables})
        value = answer.json()
        if answer.status != 200 or answer.errors() or not isinstance(value, dict) or not isinstance(value.get('data'), dict):
            raise Problem(answer.said(), final=not answer.passing() and (answer.status != 200 or bool(answer.errors())))
        return value['data']

    def project(self, query, **variables):
        """A query on this board's project."""
        data = self.graphql(query, project=self.board.repo(), **variables)
        if data.get('project') is None:
            # GraphQL does not say why; REST follows a renamed project and names its new path.
            self.read_project()
            raise Problem('GraphQL returned no project')
        return data['project']

    def connection(self, name, query, **variables):
        """Every node of a paged list, in the order GitLab gives. glab's own paging can stop early."""
        nodes, seen, after = [], set(), None
        while True:
            found = self.project(query, after=after, **variables)[name]
            nodes += found['nodes']
            after = found['pageInfo']['endCursor']
            if not found['pageInfo']['hasNextPage']:
                break
            if not after or after in seen:
                raise Problem(f'the pages of {name} repeat')
            seen.add(after)
        if len({node['iid'] for node in nodes}) != len(nodes) or len(nodes) != found['count']:
            raise Problem(f'read {len(nodes)} {name} of {found["count"]}')
        return nodes

    def attempt(self, name, arguments):
        """One try of a read_* method; any shape it did not expect is an incomplete answer."""
        try:
            return getattr(self, f'read_{name}')(*arguments)
        except (KeyError, TypeError, AttributeError, IndexError, ValueError) as error:
            raise Problem(f'the answer is incomplete: {type(error).__name__} {error}') from error
        except Missing as error:
            self.fail(self.forge.NOT_FOUND, str(error))

    def tries(self, name, arguments, check):
        for number in range(1, 4):
            check()
            try:
                value = self.attempt(name, arguments)
                check()
                return value
            except Problem as problem:
                if problem.final or number == 3:
                    problem.attempts = number
                    raise
                print(f'[forge] GitLab read failed: {problem}; retry {number + 1}/3', file=sys.stderr)
                time.sleep(self.pace() * number)

    def read(self, name, *arguments):
        """A required read: the value, or the end of the run."""
        if self.board.best_effort:
            try:
                return self.attempt(name, arguments)
            except Problem as problem:
                self.fail(self.forge.REFUSED, str(problem))
        try:
            return self.tries(name, arguments, self.check)
        except Problem as problem:
            self.halt(str(problem) if problem.limit else f'GitLab read failed: {problem}; stopped after {problem.attempts} failed '
                      f'attempt{"s" if problem.attempts > 1 else ""}', problem.attempts,
                      {'read': name, 'arguments': arguments, 'repo': self.board.repo()}, **problem.limit)

    # ── writing ─────────────────────────────────────────────────────────
    def deliver(self, arguments, data):
        """One write: what GitLab answered once it took it. A refusal ends here; anything else is Unclear."""
        self.check()
        try:
            answer = self.ask(arguments, data, self.send)
        except Problem as problem:
            if self.board.best_effort:
                self.fail(self.forge.REFUSED, str(problem))
            # Nothing was written, so resuming only has to see that GitLab answers again.
            self.halt(str(problem), 1, {'read': 'user', 'arguments': [], 'repo': self.board.repo()}, **problem.limit)
        if answer.passing():
            self.board.unsettled = True
            raise Unclear(answer.said())
        if answer.status == 401:
            self.fail(self.forge.CONFIG, f'{self.url} does not accept this login: {answer.said()}')
        if answer.status == 405 or 'Project Not Found' in answer.text:
            self.read('project')  # names the new path of a renamed project
        if answer.status == 404 or any('does not exist' in str(error.get('message')) for error in answer.errors()):
            self.fail(self.forge.NOT_FOUND, answer.said())
        if answer.status >= 300 or answer.errors():
            self.fail(self.forge.REFUSED, answer.said())
        value = answer.json()
        if not isinstance(value, dict):
            self.board.unsettled = True
            raise Unclear('the answer is not the JSON it should be')
        return value

    def write(self, method, path, data, unknown):
        """A write that is never sent twice: when its outcome is unknown, the run ends."""
        try:
            return self.deliver(['-X', method, path], data)
        except Unclear as problem:
            self.unclear(problem, unknown)

    def unclear(self, problem, unknown):
        if self.board.best_effort:
            self.fail(self.forge.REFUSED, str(problem))
        self.halt(f'{unknown}: {problem}')

    def assigned(self, number, name, mode):
        """assign, and the card afterwards. When the answer was lost the card tells, but only that it was done:
        what it does not show may still be on its way."""
        before, lost = self.board.unsettled, None
        try:
            self.assign(number, name, mode)
        except Unclear as problem:
            lost = problem
            print(f'[forge] the answer to a change of the assignee was lost: {problem}', file=sys.stderr)
        now = self.read('now', number)
        if lost and (name in now['assignees']) != (mode == 'APPEND'):
            self.owner.unverified(f'nobody knows whether {name} was {"assigned to" if mode == "APPEND" else "taken off"} #{number}: {lost}')
        self.board.unsettled = before
        return now

    def assign(self, number, name, mode):
        """APPEND or REMOVE one person, and nobody else."""
        value = self.deliver(['graphql'], {'query': ASSIGN, 'variables': {
            'project': self.board.repo(), 'iid': str(number), 'names': [name], 'mode': mode}})
        errors = ((value.get('data') or {}).get('issueSetAssignees') or {}).get('errors')
        if errors:
            self.fail(self.forge.REFUSED, '; '.join(map(str, errors)))

    def text_of(self, path):
        try:
            return Path(path).read_text(encoding='utf-8')
        except (OSError, ValueError) as error:
            self.fail(self.forge.USAGE, f'cannot read --body-file: {error}')

    @staticmethod
    def plain(text):
        """GitLab runs a line that starts with /merge, /close or the like, in every text it is sent.
        One space in front makes it text again."""
        return re.sub(r'(^|[\r\n])/(?=\w)', r'\1 /', text)

    # ── the halt file ───────────────────────────────────────────────────
    def halted(self):
        path = self.reader.halt_path()
        self.fail(self.forge.HALTED, f'HALT: {self.saved(path).get("reason")}. Saved at {path}')

    def saved(self, path):
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            record = None
        return record if isinstance(record, dict) else {'reason': 'the halt file cannot be read'}

    def check(self):
        if not self.board.best_effort:
            self.run_check(None)

    def halt(self, reason, attempts=1, operation=None, **limit):
        try:
            self.reader.halt(reason, attempts, operation, **limit)
        except self.reader.ReadHalted:
            self.halted()

    def run_check(self, args):
        if self.reader.halt_path().exists():
            self.halted()

    def run_halt(self, args):
        self.halt(args.reason)

    def run_resume(self, args):
        """Clear the halt file once its reason is gone. A person decides that for an unclear write."""
        if args.kind or args.meta or args.replacement:
            self.fail(self.forge.USAGE, 'run resume takes no other read on GitLab: it repeats the one that failed')
        path = self.reader.halt_path()
        if not path.exists():
            return
        record = self.saved(path)
        again, operation = record.get('retry_at'), record.get('operation')
        if isinstance(again, int) and time.time() < again:
            self.fail(self.forge.HALTED, f'rate limit {record.get("limit")}: the next try is allowed at {clock(again)}')
        if not isinstance(operation, dict) or not hasattr(self, f'read_{operation.get("read")}'):
            self.fail(self.forge.HALTED, f'{record["reason"]}. Compare it with GitLab by hand, then move {path} away')
        if self.board.config.get('ambiguous'):
            self.board.config = self.forge.find_config(repo=operation.get('repo'))
        self.board.repo_override = operation.get('repo') or self.board.repo_override
        try:
            self.tries(operation['read'], operation.get('arguments') or [], lambda: None)
        except Problem as problem:
            self.fail(self.forge.HALTED, f'still failing: {problem}. Saved at {path}')
        path.replace(path.with_name(f'github-halt-{time.time_ns()}.json'))

    def run_guard(self, args):
        """GitLab has no quota to read ahead of time."""
        self.check()

    def run_quota(self, args):
        return ''

    # ── who and where ───────────────────────────────────────────────────
    def read_user(self):
        try:
            return self.one('user')['username']
        except Missing as error:
            raise Problem(f'{error}. Is gitlab.url the address of a GitLab?', final=True) from None

    def read_project(self):
        project = self.one(self.path())
        now = project['path_with_namespace']
        if now.lower() != self.board.repo().lower():
            self.fail(self.forge.CONFIG, f'the project {self.board.repo()} was renamed to {now}: set gitlab.project to the new path')
        return {'nameWithOwner': now, 'owner': {'login': now.rsplit('/', 1)[0]}, 'defaultBranchRef': {'name': project['default_branch']}}

    # ── locks across machines ───────────────────────────────────────────
    def read_lock_account(self):
        """(project id, project path, bot id, bot name): the ids a lock carries."""
        try:
            me, project = self.one('user'), self.one(self.path())
        except Missing as error:
            raise Problem(str(error), final=True) from None
        return project['id'], project['path_with_namespace'], me['id'], me['username']

    def locks(self):
        """The locks of this board. They write no halt file: a lost lock stops one card, not the run."""
        return self.forge.load('super-board-forge-lock.py').connect(self)

    def lock_list(self, args):
        return self.locks().list()

    def lock_inspect(self, args):
        locks = self.locks()
        return locks.inspect(locks.issue(args.issue) if args.issue is not None else locks.target(args.target))

    def lock_probe(self, args):
        if not args.apply:
            return {'applied': False, 'steps': ['create', 'read', 'renew', 'delete']}
        return {'applied': True, **self.locks().probe()}

    def lock_recover(self, args):
        if not self.forge.load('super-board-forge-shared.py').enabled(self.board.config):
            self.fail(self.forge.CONFIG, 'lock recover is for a shared board, one with distributed on')
        return self.forge.load('super-board-forge-shared.py').Recovery(self, args).run()

    def read_holders(self, number):
        return {user['id']: user['username'] for user in self.one(f'{self.path()}/issues/{number}')['assignees']}

    def read_answer(self, path):
        """What GitLab says to one GET, a refusal included: board inspect tells refusals apart."""
        answer = self.ask([path])
        if answer.passing():
            raise Problem(answer.said())
        return answer

    def read_me(self):
        """Who this login is, and its role number in the project. An admin of the instance needs no membership."""
        me = self.one('user')
        return me['username'], 50 if me.get('is_admin') else self.read_role(me['id'])

    def read_role(self, user_id):
        try:
            return self.one(f'{self.path()}/members/all/{user_id}')['access_level']
        except Missing:
            return 0

    def auth_status(self, args):
        """Who glab works as. Not a required read: no halt file for a login that is missing."""
        try:
            return {'login': self.attempt('user', ())}
        except Problem as problem:
            self.fail(self.forge.CONFIG, f'glab is not logged in to {self.url}: {problem}')

    def repo_get(self, args):
        if not args.live and 'defaultBranchRef' not in args.fields:
            name = self.board.repo()
            return {'nameWithOwner': name, 'owner': {'login': name.rsplit('/', 1)[0]}}
        return self.read('project')

    def repo_raw_url(self, args):
        return self.git.raw_urls(f'{self.url}/{self.board.repo()}/-/raw', args.sha, args.paths)

    def read_permission(self, login):
        users = [user for user in self.one('users', list, username=login) if user['username'].lower() == login.lower()]
        if not users:
            raise Missing(f'GitLab has no user {login}')
        try:
            level = self.one(f'{self.path()}/members/all/{users[0]["id"]}')['access_level']
        except Missing:
            return 'none'
        return role(level)

    def user_permission(self, args):
        return {'permission': self.read('permission', args.login)}

    # ── board and cards ─────────────────────────────────────────────────
    def column(self, number, status, labels):
        """The column of an issue, or None when it is not on the board."""
        found = [label for label in COLUMNS if label in labels]
        if not found:
            return None
        if status == 'closed':
            return 'Done'
        if len(found) > 1:
            found = [self.read_added_last(number, found)]
        if found == ['status::done']:
            print(f'[forge] warning: #{number} is open but has the label status::done; it counts as Backlog', file=sys.stderr)
            return 'Backlog'
        return COLUMNS[found[0]]

    def read_added_last(self, number, labels):
        """By event id: created_at was seen out of order."""
        events = self.many(f'{self.path()}/issues/{number}/resource_label_events')
        added = [(event['id'], event['label']['name']) for event in events if event['action'] == 'add' and event['label'] and event['label']['name'] in labels]
        if not added:
            raise Problem(f'cannot tell which column label of #{number} is the newest')
        return max(added)[1]

    def read_cards(self):
        cards = []
        for node in self.connection('issues', CARDS_QUERY, labels=list(COLUMNS)):
            labels = titles(node)
            cards.append({'number': int(node['iid']), 'title': node['title'], 'url': node['webUrl'], 'type': 'Issue', 'labels': names(labels),
                          'assignees': [{'login': user['username']} for user in node['assignees']['nodes']],
                          'status': self.column(node['iid'], node['state'], labels)})
        return [card for card in cards if card['status']]

    def card_list(self, args):
        return self.read('cards')

    def read_card(self, number):
        issue = self.one(f'{self.path()}/issues/{number}')
        return self.column(number, issue['state'], issue['labels'])

    def read_labels_of(self, number):
        """(open or closed, the labels it has, its column) of an issue."""
        issue = self.one(f'{self.path()}/issues/{number}')
        return issue['state'], issue['labels'], self.column(number, issue['state'], issue['labels'])

    def read_now(self, number):
        """What a claim of an issue hangs on, in one look."""
        issue = self.one(f'{self.path()}/issues/{number}')
        return {'state': state(issue['state']), 'column': self.column(number, issue['state'], issue['labels']), 'assignees': [user['username'] for user in issue['assignees']]}

    def card_add(self, args):
        column = self.read('labels_of', args.number)[2] or self.place_card(args.number, 'Backlog', self.read('columns'))
        return {'id': None, **({'status': column} if hasattr(self, 'owner') else {})}

    def card_move(self, args):
        if len(args.columns) != 1 and not args.id:
            self.fail(self.forge.USAGE, 'card move takes one column, or several with --id')
        has = self.read('columns')
        column = next((name for name in args.columns if name in has), None)
        if column is None:
            self.fail(self.forge.NOT_FOUND, f'this board has no column named {" or ".join(args.columns)}')
        status, _, now = self.read('labels_of', args.number)
        if not now:
            self.fail(self.forge.NOT_FOUND, f'#{args.number} is not on the board')
        if status == 'closed' and column != 'Done':
            self.fail(self.forge.USAGE, f'card is Done: #{args.number} is closed and does not go to {column}')
        return {'status': self.place_card(args.number, column, has)}

    def place_card(self, number, column, has):
        """Give an issue one column label. Returns the column it is in at the end: of two moves at once, the later."""
        if column not in has:
            self.fail(self.forge.NOT_FOUND, f'this board has no column named {column}')
        path, label = f'{self.path()}/issues/{number}', next(label for label, name in COLUMNS.items() if name == column)
        unknown = f'Column move outcome unknown for issue #{number}; reconcile before retrying'
        # The new label must not be among the removed ones: GitLab would take it off again.
        data = {'add_labels': label, 'remove_labels': ','.join(other for other in COLUMNS if other != label)}
        self.write('PUT', path, {**data, **({'state_event': 'close'} if column == 'Done' else {})}, unknown)
        for _ in range(3):
            _, labels, now = self.read('labels_of', number)
            found = [other for other in COLUMNS if other in labels]
            if len(found) == 1:
                return now
            if not found:
                break
            newest = self.read('added_last', number, found)
            self.write('PUT', path, {'remove_labels': ','.join(other for other in found if other != newest)}, unknown)
        self.fail(self.forge.REFUSED, f'GitLab did not keep one column label on #{number}')

    def card_status(self, args):
        status = self.read('card', args.number)
        if not status:
            self.fail(self.forge.NOT_FOUND, f'#{args.number} is not on the board')
        return {'status': status}

    def read_columns(self):
        found = {label['name'] for label in self.many(f'{self.path()}/labels', search='status::')}
        return [column for label, column in COLUMNS.items() if label in found]

    def board_inspect(self, args):
        if args.columns:
            return {'columns': self.read('columns'), 'ids': None}
        # The board is the project itself: it has no id and no title of its own.
        if args.title or args.id:
            return {'project': None} if args.title else {'id': None}
        return self.inspect(args)

    def inspect(self, args):
        """Everything a run needs from the network, and nothing is changed. Access is checked up to the first
        failure, since the rest hangs on it; what is found after that comes back together. No halt file: no run
        has begun."""
        report = {'login': None, 'role': None, 'expires_at': None, 'merge_role': None, 'can_create_bot': None, 'problems': [], 'warnings': [], 'advice': []}

        def bad(check, problem, fix=''):
            report['problems'].append({'check': check, 'problem': problem, 'fix': fix})
        try:
            shared = self.forge.load('super-board-forge-shared.py') if hasattr(self, 'owner') and not args.access else None
            if (not shared or shared.local(self, report, bad)) and self.inspect_access(report, bad) and not args.access:
                self.inspect_board(report, bad)
                if shared:
                    shared.remote(self, bad)
        except Problem as problem:
            if 'glab auth login' in str(problem):  # glab knows this login, and its token is gone from the keyring
                bad('login', f'glab has lost its login for {self.url}: {" ".join(str(problem).split())}', self.new_login())
            else:
                bad('answer', f'{self.url} did not answer as it should: {problem}', 'check gitlab.url and the network, then try again')
        except self.forge.ForgeError as error:
            bad('setup', str(error))
        if report['problems']:
            self.fail(self.forge.CONFIG, '\n'.join(f'{found["check"]}: {found["problem"]}' + (f'\n  fix: {found["fix"]}' if found['fix'] else '')
                                                   for found in report['problems']), report)
        return report

    def look(self, name, *arguments):
        """A read with its three tries, that never ends a run."""
        return self.tries(name, arguments, lambda: None)

    def verb(self, words):
        config = self.board.config_file
        return f'.claude/bin/super-board-forge.py {words}' + (f' --config {shlex.quote(str(config))}' if config else '')

    def new_login(self):
        """What to do when the login itself is the trouble."""
        if self.board.bot():
            return f'issue the bot a new token, with your own glab login: {self.verb("auth bot")}'
        parts = urlsplit(self.url)
        return f'the user runs: ! glab auth login --hostname {parts.netloc} --api-protocol {parts.scheme}, with a token of scope api'

    def inspect_access(self, report, bad):
        """The five checks of onboard step 2. True when all of them passed."""
        bot = self.board.bot()
        twins = [path.name for path in self.same_project()]
        if twins:
            return bad('config', f'{", ".join(twins)} and this config name the same GitLab project', 'keep one of them: one project has one board')
        try:
            said = subprocess.run(['glab', '--version'], capture_output=True, text=True, timeout=30).stdout
        except (OSError, subprocess.TimeoutExpired):
            said = ''
        if version(said) < GLAB:
            return bad('glab', f'glab {dotted(GLAB)} or newer is needed, and this is {said.strip() or "none"}', 'install or update glab: https://gitlab.com/gitlab-org/cli#installation')
        token = self.look('answer', 'personal_access_tokens/self')
        if token.status == 401:
            expired = 'expired' in token.text
            return bad('login', f'the token of {bot or "your glab login"} for {self.url} {"has expired" if expired else "is missing, wrong or revoked"}', self.new_login())
        value = token.json() if isinstance(token.json(), dict) else {}
        # An OAuth login (glab auth login --web) has no token of this kind: 400. glab renews it by itself.
        if token.status == 200:
            report['expires_at'] = value.get('expires_at')
        if (token.status == 200 and 'api' not in value.get('scopes', [])) or value.get('error') == 'insufficient_scope':
            return bad('scope', 'the token has no scope api', self.new_login())
        answer = self.look('answer', 'version')
        found = answer.json().get('version') if answer.status == 200 and isinstance(answer.json(), dict) else None
        if not found:
            return bad('url', f'{self.url} does not answer like a GitLab: {answer.said()}', 'correct gitlab.url')
        if version(found) < GITLAB:
            return bad('gitlab', f'GitLab {dotted(GITLAB)} or newer is needed, and this is {found}', 'ask an admin of the instance to update it')
        report['login'] = self.look('user')
        if bot and report['login'].lower() != bot.lower():
            return bad('identity', f'the token in {self.token_file()} is of {report["login"]}, but the config names {bot}',
                       f'run /super-board onboard; {self.new_login()}')
        project = self.look('answer', self.path())
        if project.status in (403, 404):
            return bad('project', f'{report["login"]} finds no project {self.board.repo()}: {project.said()}',
                       self.join() if bot else 'correct gitlab.project, or ask a Maintainer to add you')
        self.look('project')  # names the new path of a renamed project
        _, level = self.look('me')
        report.update(role=role(level), can_create_bot=level >= 40)
        if level < 30:
            return bad('role', f'{report["login"]} is less than a Developer in {self.board.repo()}', self.join() if bot else 'ask a Maintainer for the role Developer')
        return True

    def join(self, words='auth bot'):
        return f'with your own glab login, a Maintainer: {self.verb(words)}'

    def same_project(self):
        """Other configs of this checkout for the same project. A staged copy of one has its name."""
        file = (self.board.config.get('claim') or {}).get('board') or self.board.config_file
        mine, key = Path(file or '').name, self.forge.board_key(self.board.config)
        paths = {path.name: path for folder in self.state_folders() for path in (folder / 'configs').glob('*.json')}
        same = [path for _, path in sorted(paths.items()) if self.forge.board_key(self.forge.read_config(path)) == key]
        return [path for path in same if path.name != mine] if mine else same[1:]

    def state_folders(self):
        """.claude/super-board of this checkout, and of the main one when this is a worktree."""
        git = self.forge.git
        top, common = git('rev-parse', '--show-toplevel'), git('rev-parse', '--path-format=absolute', '--git-common-dir')
        return {Path(top or '.').resolve() / self.forge.STATE, (Path(common).parent if common else Path('.')).resolve() / self.forge.STATE}

    def inspect_board(self, report, bad):
        config, bot = self.board.config, self.board.bot()
        has = {label['name'] for label in self.look('labels')}
        lacks = [label for label in (*COLUMNS, DROPPED, *ROUTES) if label not in has]
        if lacks:
            bad('labels', f'the project has no label {", ".join(lacks)}', self.verb('board setup'))
        (squash, method), page = self.look('settings'), f'{self.url}/{self.board.repo()}/-/settings/merge_requests'
        if squash == 'never':
            bad('squash', 'the project never squashes, and the gate lands each change as one commit', f'allow squashing at {page} ("Squash commits when merging")')
        if method != 'merge':
            report['advice'].append(f'the merge method is {method}: a change that falls behind its target must be rebased first, so cards may take longer. {page}')
        base = config.get('base_branch')
        if base:
            least, (_, level) = self.look('least', base), self.look('me')
            report['merge_role'] = role(least) if least else None
            if (config.get('merge_policy') or {}).get('default') != 'human' and (not least or level < least):
                raising = self.join('auth bot --maintainer') if bot and least == 40 else f'give {report["login"]} the role {NAMED[least]}' if least else None
                bad('merge', f'{report["login"]} may not merge into {base}: ' + (f'it takes the role {NAMED[least]}' if least else 'its protection lets no role merge'),
                    '; or '.join(filter(None, (raising, 'pick another base_branch', 'set merge_policy.default to "human"'))))
        days = left(report['expires_at'])
        if days is not None and days < SOON:
            report['warnings'].append(f'the token of {report["login"]} ends on {report["expires_at"]}, in {days} days. '
                                      + (f'While the board is stopped: {self.verb("auth renew")}' if bot else f'Make a new one, then {self.new_login()}'))
        if bot:
            # Only the bot pushes over HTTP with a token; a person pushes the way they always do.
            result = self.git.run('ls-remote', 'origin', 'HEAD')
            if result.returncode:
                said = result.stderr.strip()
                if re.search(r'certificate|SSL|TLS', said):
                    bad('git', f'git does not trust the certificate of {self.url}: {said}', self.name_the_authority())
                else:
                    bad('git', f'the bot cannot use git over HTTP: {said}', 'ask an admin whether Git access over HTTP(S) is turned on')

    def read_settings(self):
        project = self.one(self.path())
        return project['squash_option'], project['merge_method']

    def read_mirrored(self):
        return self.one(self.path()).get('mirror') is True

    def read_robot(self, number):
        return self.bots([{'id': number}]).get(number)

    def name_the_authority(self):
        return f'if your GitLab uses an internal CA, name its file: git config --global http.{self.url}/.sslCAInfo <file>'

    # ── the bot ─────────────────────────────────────────────────────────
    def act_as(self, user):
        """Make the next calls with the user's own glab login, or as the bot."""
        self.as_user, self.environment = user, None

    def need_bot(self):
        """Its username. These two verbs run while no board does: they need no halt file and leave none."""
        self.board.best_effort = True
        return self.board.bot() or self.fail(self.forge.USAGE, 'the config names no bot: set notifications.bot_identity to the username it gets, like '
                                             + self.board.repo().rsplit('/', 1)[1].lower() + '-super-board')

    def shared(self, name=None):
        """Is this board shared by several machines? Then the bot of this one is settled here: --as, what its identity
        says, or the config, and always one of distributed.bots."""
        board = self.board
        if not self.forge.load('super-board-forge-shared.py').enabled(board.config):
            return self.fail(self.forge.USAGE, '--as is for a shared board, one with distributed on; here notifications.bot_identity names the bot') if name else False
        if board.machine and name and board.machine['bot'].lower() != name.lower():
            self.fail(self.forge.CONFIG, f'this machine already works as {board.machine["bot"]} ({self.identity_file()})')
        bots = board.config['distributed'].get('bots') or []
        mine = next((bot for bot in bots if bot.lower() == (name or board.bot()).lower()), None)
        if not mine:
            self.fail(self.forge.CONFIG, f'{name or board.bot() or "no bot"} is not in distributed.bots ({", ".join(bots) or "empty"}): add a bot for this machine there, and name it with --as')
        board.machine = board.machine or {'bot': mine}
        return True

    def read_accounts(self):
        return self.many(f'{self.path()}/service_accounts')

    def auth_bot(self, args):
        """The bot, its role and its token, each made only when it is not there. On a shared board also who this machine is."""
        shared = self.shared(args.bot)
        name = self.need_bot()
        self.act_as(user=True)
        me, level = self.read('me')
        if level < 40:
            self.fail(self.forge.CONFIG, f'only a Maintainer of {self.board.repo()} can set up its bot, and {me} is none. '
                      'Without one, leave notifications.bot_identity empty: the board then works as you')
        path, unknown = f'{self.path()}/service_accounts', 'unknown'
        account = next((one for one in self.read('accounts') if one['username'].lower() == name.lower()), None)
        created = not account
        if shared and account and not self.identity_file().exists() and not self.good_token(name):
            self.fail(self.forge.CONFIG, f'{name} exists already and this machine has no token of it, so it may be the bot of another machine. Each machine needs its own: '
                      'add a new name to distributed.bots and give that one with --as')
        if created:
            try:
                account = self.write('POST', path, {'name': 'super-board', 'username': name}, unknown)
            except self.forge.ForgeError as error:
                if 'taken' not in str(error):
                    raise
                self.fail(self.forge.REFUSED, f'the username {name} is taken by an account that is not a bot of this project: put another one in notifications.bot_identity')
        if shared:
            self.forge.load('super-board-forge-lock.py').make_worker(self.forge, self.identity_file(), bot=account['username'])
        wanted, has = 40 if args.maintainer else 30, self.read('role', account['id'])
        if not has:
            self.write('POST', f'{self.path()}/members', {'user_id': account['id'], 'access_level': wanted}, unknown)
        elif has < wanted:
            self.write('PUT', f'{self.path()}/members/{account["id"]}', {'access_level': wanted}, unknown)
        ends = self.good_token(account['username'])
        if not ends:
            with self.new_token() as keep:
                ends = keep(self.write('POST', f'{path}/{account["id"]}/personal_access_tokens',
                                       {'name': 'super-board', 'scopes': ['api'], 'expires_at': in_a_year()}, unknown))
        return {'username': account['username'], 'created': created, 'role': role(max(has, wanted)), 'expires_at': ends, 'token_file': str(self.token_file()),
                **({'identity_file': str(self.identity_file())} if shared else {})}

    def good_token(self, name):
        """When the token on this machine ends, if it is this bot's and good for a month more; else None."""
        try:
            self.act_as(user=False)
            token = self.read('answer', 'personal_access_tokens/self')
            if token.status == 200 and self.read('user').lower() == name.lower() and 'api' in token.json().get('scopes', []):
                ends = token.json().get('expires_at')
                days = left(ends)
                return ends if days is not None and days >= SOON else None
        except self.forge.ForgeError as error:
            if error.code != self.forge.CONFIG:
                raise
        finally:
            self.act_as(user=True)
        return None

    @contextmanager
    def new_token(self):
        """A place for a token, opened before GitLab is asked for one: a token that cannot be kept is lost."""
        path = self.token_file()
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            handle, new = tempfile.mkstemp(dir=path.parent)  # only its owner may read it
        except OSError as error:
            self.fail(self.forge.CONFIG, f'cannot write {path}: {error}. No token was asked for')

        def keep(answer):
            os.write(handle, f'{answer["token"]}\n'.encode())
            os.fsync(handle)
            os.replace(new, path)
            return answer['expires_at']
        try:
            yield keep
        finally:
            os.close(handle)
            Path(new).unlink(missing_ok=True)

    def auth_renew(self, args):
        """Trade the bot's token for a new one. GitLab ends the old one, and sending that once more would end
        the new one as well: so nothing else may be using it, and it is gone from disk whatever happens."""
        name = self.need_bot()
        running = self.running()
        if running:
            self.fail(self.forge.REFUSED, f'the board is running ({running}); stop it with /super-board stop, then renew')
        self.env()  # the old token, from here on only in memory
        with self.new_token() as keep:
            try:
                ends = keep(self.deliver(['-X', 'POST', 'personal_access_tokens/self/rotate'], {'expires_at': in_a_year()}))
            except self.forge.ForgeError as error:
                if error.code == self.forge.CONFIG:
                    self.fail(error.code, f'{error}. {self.new_login()}')
                raise
            except BaseException as error:
                self.token_file().unlink(missing_ok=True)
                if not isinstance(error, (Unclear, KeyError, OSError)):
                    raise
                self.fail(self.forge.REFUSED, f'it is not known whether GitLab renewed the token ({type(error).__name__}), so the old one was removed. {self.new_login()}')
        return {'username': name, 'expires_at': ends, 'token_file': str(self.token_file())}

    def running(self):
        """What says that this board runs, or ''."""
        for folder in sorted(self.state_folders()):
            found = [path for path in sorted((folder / 'inflight').glob('*')) if path.is_file() and path.name[0] != '.'] + [folder / 'codex-wave.pid']
            if found[0].exists():
                return f'{found[0]} exists; if no run is left, remove it'
        if self.board.machine:  # a shared board: its claims are not in that folder
            for row in self.locks().local():
                if row['supervised']:
                    return f'{row["name"]} is claimed by process {row["owner"]["pid"]}'
        if self.board.config.get('worker_backend') == 'claude-p':  # between two cards it leaves no file
            try:
                if subprocess.run(['pgrep', '-f', r'super-board-run\.sh'], capture_output=True).returncode == 0:
                    return 'super-board-run.sh is at work'
            except OSError:
                pass
        return ''

    def board_setup(self, args):
        """Labels first, then the board that shows them. What is there stays as it is."""
        made, labels = [], {label['name']: label['id'] for label in self.read('labels')}
        for name, color in {**dict(zip(COLUMNS, COLORS)), DROPPED: '#868686', **ROUTES, **MARKS}.items():
            if name not in labels:
                labels[name] = self.write('POST', f'{self.path()}/labels', {'name': name, 'color': color}, f'Label outcome unknown for {name}; inspect before retrying')['id']
                made.append(f'label {name}')
        unknown = f'Outcome unknown for the issue board {BOARD}; inspect before retrying'
        board = next((board for board in self.read('boards') if board['name'] == BOARD), None)
        if not board:
            board = self.write('POST', f'{self.path()}/boards', {'name': BOARD}, unknown)
            made.append(f'board {BOARD}')
        shown = {(entry.get('label') or {}).get('name') for entry in board.get('lists') or []}
        for name in list(COLUMNS)[:-1]:  # GitLab's own Closed list is Done
            if name not in shown:
                self.write('POST', f'{self.path()}/boards/{board["id"]}/lists', {'label_id': labels[name]}, unknown)
                made.append(f'list {COLUMNS[name]}')
        return {'created': made, 'url': f'{self.url}/{self.board.repo()}/-/boards/{board["id"]}'}

    def read_boards(self):
        return self.many(f'{self.path()}/boards')

    def read_labels(self):
        return self.many(f'{self.path()}/labels')

    # ── issues ──────────────────────────────────────────────────────────
    def notes_of(self, noun, number):
        """The comments people and bots wrote, oldest first. GitLab's own log lines are left out."""
        return [note for note in self.many(f'{self.path()}/{noun}/{number}/notes', sort='asc', order_by='created_at') if not note['system']]

    def comments_of(self, noun, number):
        page = f'{self.url}/{self.board.repo()}/-/{noun}/{number}'
        return [{'id': note['id'], 'author': {'login': note['author']['username']}, 'body': note['body'], 'createdAt': note['created_at'],
                 'url': f'{page}#note_{note["id"]}'} for note in self.notes_of(noun, number) if not note['resolvable']]

    @staticmethod
    def as_issue(issue):
        return {'number': issue['iid'], 'title': issue['title'], 'body': issue['description'] or '', 'url': issue['web_url'],
                'state': state(issue['state']), 'stateReason': reason(issue['state'], issue['labels']), 'closed': issue['state'] == 'closed',
                'labels': names(issue['labels']), 'assignees': [{'login': user['username']} for user in issue['assignees']]}

    def read_issue(self, number, comments=False):
        issue = self.as_issue(self.one(f'{self.path()}/issues/{number}'))
        return {**issue, 'comments': self.comments_of('issues', number)} if comments else issue

    def issue_get(self, args):
        return self.read('issue', args.number, 'comments' in args.fields)

    def read_issues(self, status, label, limit):
        query = {'state': {'open': 'opened'}.get(status, status), **({'labels': label} if label else {})}
        return [self.as_issue(issue) for issue in self.many(f'{self.path()}/issues', limit, scope='all', **query)]

    def read_open_issues(self):
        return [{'number': int(node['iid']), 'title': node['title'], 'body': node['description'] or '', 'state': state(node['state']),
                 'labels': names(titles(node)), 'comments': [{'body': note['body']} for note in node['notes']['nodes']]}
                for node in self.connection('issues', OPEN_ISSUES_QUERY)]

    def issue_list(self, args):
        if 'comments' not in args.fields:
            return self.read('issues', args.state, args.label, args.limit)
        if args.state != 'open' or args.label or set(args.fields) - {'number', 'title', 'body', 'state', 'labels', 'comments'}:
            self.fail(self.forge.USAGE, 'issue list with comments reads all open issues, with the fields number title body state labels comments')
        return self.read('open_issues')

    def read_history_of_issues(self):
        return [{'number': int(node['iid']), 'state': state(node['state']), 'stateReason': reason(node['state'], titles(node)), 'body': node['description'] or ''}
                for node in self.connection('issues', ISSUE_HISTORY_QUERY)]

    def issue_history(self, args):
        return self.read('history_of_issues')

    def read_evidence(self, noun, number):
        """Every comment with what an approval is judged by: a person or a bot, edited or not, and
        reply_to, the comment it answers. Notes on lines are talk about code, and left out."""
        notes = []
        for discussion in self.many(f'{self.path()}/{noun}/{number}/discussions'):
            first = discussion['notes'][0]['id']
            notes += [{**note, 'reply_to': None if note['id'] == first else first} for note in discussion['notes']
                      if not note['system'] and not note.get('position')]
        notes.sort(key=lambda note: note['id'])
        bots = self.bots([note['author'] for note in notes]) if notes else {}
        edited = self.edited([note['id'] for note in notes if note['updated_at'] != note['created_at']])
        return [{'id': note['id'], 'body': note['body'], 'created_at': note['created_at'],
                 'updated_at': note['updated_at'] if note['id'] in edited else note['created_at'], **({'reply_to': note['reply_to']} if note['reply_to'] else {}),
                 'user': {'login': note['author']['username'], 'id': note['author']['id'],
                          'type': {True: 'Bot', False: 'User'}.get(bots.get(note['author']['id']))}} for note in notes]

    def edited(self, ids):
        """Which of these notes someone edited. A reply or an emoji moves updated_at too, but only an edit has an editor."""
        found = set()
        for start in range(0, len(ids), 50):
            some = ids[start:start + 50]
            data = self.graphql('query{' + ' '.join(f'n{number}:note(id:"gid://gitlab/Note/{number}"){{id lastEditedBy{{username}}}}' for number in some) + '}')
            found |= {number for number in some if not data[f'n{number}'] or data[f'n{number}']['lastEditedBy']}
        return found

    def issue_comments(self, args):
        return self.read('evidence', 'issues', args.number)

    def change_comments(self, args):
        return self.read('evidence', 'merge_requests', args.number)

    def routing(self, labels):
        """Labels a caller may set, and that exist: GitLab would create a mistyped one without a word."""
        if columns := [label for label in labels if label in COLUMNS]:
            self.fail(self.forge.USAGE, f'{", ".join(columns)} is a column: use card move')
        if labels and (missing := set(labels) - {label['name'] for label in self.read('labels')}):
            self.fail(self.forge.NOT_FOUND, f'no label named {", ".join(sorted(missing))}; create it with label ensure')
        return ','.join(labels)

    def issue_create(self, args):
        data = {'title': args.title, 'description': self.plain(self.text_of(args.body_file)), 'labels': self.routing(args.label)}
        made = self.write('POST', f'{self.path()}/issues', data, f'Issue creation outcome unknown for "{args.title}"; look for it before retrying')
        return {'number': made['iid'], 'url': made['web_url']}

    def comment(self, noun, args, unknown):
        text = self.plain(args.body if args.body is not None else self.text_of(args.body_file))
        path = f'{self.path()}/{noun}/{args.number}/notes'
        made = self.write('PUT', f'{path}/{args.edit}', {'body': text}, unknown) if args.edit else self.write('POST', path, {'body': text}, unknown)
        if args.body is not None and not args.edit:
            return None
        return {'id': made['id'], 'url': f'{self.url}/{self.board.repo()}/-/{noun}/{args.number}#note_{made["id"]}'}

    def issue_comment(self, args):
        return self.comment('issues', args, f'Comment outcome unknown for #{args.number}; inspect before retrying')

    def leave_note(self, number, text):
        """A note on an issue. Whoever leaves it looks for it afterwards, so a lost answer is no failure yet."""
        try:
            self.deliver(['-X', 'POST', f'{self.path()}/issues/{number}/notes'], {'body': text})
        except Unclear as problem:
            print(f'[forge] the answer to a note on #{number} was lost: {problem}', file=sys.stderr)

    def edit_issue(self, number, data, what):
        return self.write('PUT', f'{self.path()}/issues/{number}', data, f'{what} outcome unknown for issue #{number}; reconcile before retrying')

    def issue_edit(self, args):
        data = {**({'title': args.title} if args.title else {}), **({'description': self.plain(self.text_of(args.body_file))} if args.body_file else {})}
        if not data:
            self.fail(self.forge.USAGE, 'issue edit needs --title or --body-file')
        self.edit_issue(args.number, data, 'Edit')

    def issue_close(self, args):
        """GitLab has no reason for closing: the label says it was dropped."""
        if args.dropped:
            self.routing([DROPPED])
        self.edit_issue(args.number, {'state_event': 'close', 'add_labels' if args.dropped else 'remove_labels': DROPPED}, 'Close')

    def issue_label(self, args):
        if not args.add and not args.remove:
            self.fail(self.forge.USAGE, 'issue label needs --add or --remove')
        self.routing([*args.add, *args.remove])
        has = self.edit_issue(args.number, {'add_labels': ','.join(args.add), 'remove_labels': ','.join(args.remove)}, 'Label')['labels']
        if set(args.add) - set(has) or set(args.remove) & set(has):
            self.fail(self.forge.REFUSED, f'GitLab answered yes, but #{args.number} now has the labels {", ".join(has) or "(none)"}')

    def read_assignees(self, number):
        return [user['username'] for user in self.one(f'{self.path()}/issues/{number}')['assignees']]

    def issue_claim(self, args):
        """--no-read-back is not taken up: GitLab also says yes to a claim that did nothing."""
        bot = self.board.bot(args.bot)
        if not bot:
            return
        if there := self.read('assignees', args.number):
            self.fail(self.forge.CLAIM_LOST, f'#{args.number} is already assigned to {", ".join(there)}')
        try:
            self.assign(args.number, bot, 'APPEND')
        except Unclear as problem:
            # A lost claim, not a halt; the assignee stays, as it may be the winner's.
            self.fail(self.forge.CLAIM_LOST, f'claim on #{args.number} is unclear: {problem}')
        now = self.read('assignees', args.number)
        others = [name for name in now if name.lower() != bot.lower()]
        if now and not others:
            return
        if len(others) < len(now):
            self.issue_release(args)
        self.fail(self.forge.CLAIM_LOST, f'claim on #{args.number} lost to {", ".join(others) or "nobody: the claim did not stick"}')

    def issue_release(self, args):
        bot = self.board.bot(args.bot)
        if not bot:
            return
        try:
            self.assign(args.number, bot, 'REMOVE')
        except Unclear as problem:
            self.unclear(problem, f'Release outcome unknown for issue #{args.number}; reconcile before retrying')

    def label_ensure(self, args):
        if args.name.lower().startswith('status::'):
            self.fail(self.forge.USAGE, f'{args.name} names a column: only board setup creates those')
        def exists():
            return args.name in {label['name'] for label in self.read('labels')}
        if exists():
            return
        try:
            self.write('POST', f'{self.path()}/labels', {'name': args.name, 'color': f'#{args.color.lstrip("#")}'},
                       f'Label outcome unknown for {args.name}; inspect before retrying')
        except self.forge.ForgeError as error:
            if error.code != self.forge.REFUSED or self.board.best_effort or not exists():  # another agent may have made it first
                raise

    # ── changes ─────────────────────────────────────────────────────────
    def as_change(self, change):
        status = state(change['state'])
        # A fast-forward leaves only the branch's own head; before the merge all three may be null or ''.
        merged = change['merge_commit_sha'] or change['squash_commit_sha'] or change['sha']
        return {'number': change['iid'], 'ref': f'!{change["iid"]}', 'title': change['title'], 'body': change['description'] or '',
                'url': change['web_url'], 'state': status, 'labels': names(change['labels']), 'headRefName': change['source_branch'],
                'headRefOid': change['sha'], 'baseRefName': change['target_branch'], 'mergeCommit': {'oid': merged} if status == 'MERGED' else None}

    def links(self, text):
        """The issues a description names as its own, done or in part."""
        return body_links(text, self.url, self.board.repo(), LINKS)

    def ties(self, change):
        """What ties a change to an issue: its branch, whose project that is in, and the issues it is linked to."""
        issues = self.links(change['description'] or '')
        # That list is empty for another target than the default branch, and for a few seconds after opening.
        issues |= {issue['iid'] for issue in self.many(f'{self.path()}/merge_requests/{change["iid"]}/closes_issues') if issue['project_id'] == change['project_id']}
        return {'number': change['iid'], 'branch': change['source_branch'], 'sha': change['sha'], 'issues': sorted(issues)}

    def read_tied(self, number):
        """The open changes whose branch is named for an issue. A fork's branch may have any name."""
        return [self.ties(change) for change in self.many(f'{self.path()}/merge_requests', state='opened', scope='all')
                if change['source_project_id'] == change['project_id'] and self.owner.issue_of(change['source_branch']) == number]

    def read_tie(self, number):
        """The issue a change belongs to: its branch is named for it, in this project, and it is linked to it. None: to none."""
        change = self.one(f'{self.path()}/merge_requests/{number}')
        issue = self.owner.issue_of(change['source_branch']) if change['source_project_id'] == change['project_id'] else None
        return issue if issue in self.ties(change)['issues'] else None

    def read_aim(self, number):
        change = self.one(f'{self.path()}/merge_requests/{number}')
        return {name: change[name] for name in ('target_branch', 'sha')}

    def with_files(self, changes):
        """Add the file list and line counts, which only GraphQL has."""
        stats = {}
        for start in range(0, len(changes), PAGE):
            iids = [str(change['number']) for change in changes[start:start + PAGE]]
            stats.update({int(node['iid']): node for node in self.project(DIFF_STATS_QUERY, iids=iids)['mergeRequests']['nodes']})
        done = []
        for change in changes:
            found = stats[change['number']]
            files, total = found['diffStats'], found['diffStatsSummary']
            if found['diffHeadSha'] != change['headRefOid'] or len(files) != total['fileCount']:
                raise Problem(f'the file list of !{change["number"]} is incomplete or not of its head')
            done.append({**change, 'files': files, 'additions': total['additions'], 'deletions': total['deletions'], 'changedFiles': total['fileCount']})
        return done

    def read_change(self, number, files=False, comments=False):
        change = self.as_change(self.one(f'{self.path()}/merge_requests/{number}'))
        if files:
            change = self.with_files([change])[0]
        return {**change, 'comments': self.comments_of('merge_requests', number)} if comments else change

    @staticmethod
    def wants_files(args):
        return bool({'files', 'additions', 'deletions', 'changedFiles'} & set(args.fields))

    def change_get(self, args):
        return self.read('change', args.number, self.wants_files(args), 'comments' in args.fields)

    def read_changes(self, status, limit, files, prefix=None, search=None):
        """The newest changes; of an --head-prefix every one, of a --search the newest that match."""
        # GitLab's own search has a tight limit, so the newest changes are read and searched here.
        most = SEARCHED + 1 if search else None if prefix is not None else limit
        query = {'state': {'open': 'opened'}.get(status, status), 'order_by': 'merged_at' if search and status == 'merged' else 'created_at',
                 'sort': 'desc', 'scope': 'all'}
        changes = [self.as_change(change) for change in self.many(f'{self.path()}/merge_requests', most, **query)]
        if prefix is not None:
            changes = [change for change in changes if change['headRefName'].startswith(prefix)]
        if search:
            if len(changes) > SEARCHED:
                print(f'[forge] only the last {SEARCHED} changes were searched and there are more: no match does not mean there is none', file=sys.stderr)
            words = search.casefold().split()
            changes = [change for change in changes[:SEARCHED]
                       if all(word in f'{change["title"]}\n{change["body"]}'.casefold() for word in words)][:limit]
        return self.with_files(changes) if files else changes

    def change_list(self, args):
        if 'comments' in args.fields:
            self.fail(self.forge.USAGE, 'change list has no comments; read them with change get')
        if args.head_prefix is not None and args.state != 'open':
            self.fail(self.forge.USAGE, 'change list --head-prefix reads open changes only')
        return self.read('changes', args.state, args.limit, self.wants_files(args), args.head_prefix, args.search)

    def read_raw_diff(self, number):
        return self.get(f'{self.path()}/merge_requests/{number}/raw_diffs')[0].text

    def change_diff(self, args):
        meta = None
        if args.meta:
            try:
                meta = json.loads(Path(args.meta).read_text(encoding='utf-8'))
                meta = {name: meta[name] for name in ('files', 'additions', 'deletions')}
            except (OSError, ValueError, KeyError, TypeError) as error:
                self.fail(self.forge.USAGE, f'cannot read --meta: {error}')
        # The JSON list of diffs leaves some files empty without saying so; the raw text does not.
        for number in range(1, 4):
            counts = meta or self.read('change', args.number, True)
            try:
                return self.reader.validate(self.read('raw_diff', args.number), 'diff', counts)
            except ValueError as error:
                problem = error
            if self.board.best_effort:
                break
            time.sleep(self.pace() * number)
        # Not a halt: one change too large for GitLab must not stop the board.
        self.fail(self.forge.REFUSED, f'the diff of !{args.number} is not whole: {problem}', {'reason': 'diff_cut'})

    def change_body(self, args):
        if args.body_file is not None:
            self.edit_change(args.number, {'description': self.plain(self.text_of(args.body_file))}, 'Body update')
            return None
        change = self.read('change', args.number)
        return {name: change[name] for name in ('headRefOid', 'body')}

    def edit_change(self, number, data, what):
        return self.write('PUT', f'{self.path()}/merge_requests/{number}', data, f'{what} outcome unknown for !{number}; read it before retrying')

    def change_create(self, args):
        """Never glab mr create: it reads the checkout's remotes, and stops at an SSH one on another port."""
        head = args.head or self.forge.git('symbolic-ref', '-q', '--short', 'HEAD')
        if not head:
            self.fail(self.forge.USAGE, 'no branch is checked out here (detached HEAD); name one with --head')
        data = {'title': f'Draft: {DRAFT.sub("", args.title)}' if args.draft else args.title,
                'description': self.plain(self.text_of(args.body_file)), 'labels': self.routing(args.label),
                'source_branch': head, 'target_branch': args.base or self.read('project')['defaultBranchRef']['name']}
        for left in range(14, -1, -1):
            try:
                made = self.write('POST', f'{self.path()}/merge_requests', data, f'Outcome unknown for opening "{args.title}"; look for it before retrying')
                break
            except self.forge.ForgeError as error:
                if not left or self.board.best_effort or 'source_branch' not in str(error) or 'does not exist' not in str(error):
                    raise
            time.sleep(self.pace() * 2)  # GitLab lists a pushed branch in the background; this refusal made nothing
        return {'number': made['iid'], 'ref': f'!{made["iid"]}', 'url': made['web_url']}

    def read_draft(self, number):
        change = self.one(f'{self.path()}/merge_requests/{number}')
        return change['title'], change['draft']

    def change_ready(self, args):
        title, draft = self.read('draft', args.number)
        if draft and self.edit_change(args.number, {'title': DRAFT.sub('', title)}, 'Draft state')['draft']:
            self.fail(self.forge.REFUSED, f'GitLab still takes !{args.number} for a draft')

    def change_comment(self, args):
        return self.comment('merge_requests', args, f'Comment outcome unknown for !{args.number}; inspect before retrying')

    def change_note(self, args):
        unknown = f'Note outcome unknown for !{args.number}; read change threads before retrying'
        text, path = self.plain(self.text_of(args.body_file)), f'{self.path()}/merge_requests/{args.number}'
        if args.edit:
            made = self.write('PUT', f'{path}/notes/{args.edit}', {'body': text}, unknown)
        elif not args.path or not args.sha:
            self.fail(self.forge.USAGE, 'a new note needs --path and --sha')
        elif args.start_line and not args.line:
            self.fail(self.forge.USAGE, '--start-line needs --line')
        else:
            position = self.position(args)
            try:
                made = self.deliver(['-X', 'POST', f'{path}/discussions'], {'body': text, 'position': position})['notes'][0]
            except Unclear as problem:
                made = self.note_like(args.number, text, position) or self.unclear(problem, unknown)
            except self.forge.ForgeError as error:
                if 'line_code' in str(error):  # no such line, or a file name GitLab cannot handle
                    self.fail(error.code, f'GitLab cannot place a note on line {args.line} of {args.path}; leave out --line to note the whole file')
                raise
        return {'id': made['id'], 'url': f'{self.url}/{self.board.repo()}/-/merge_requests/{args.number}#note_{made["id"]}'}

    def note_like(self, number, text, position):
        """The note GitLab saved although it answered 500. It does that to every note on lines when
        one file of the change has both a space and a letter like é in its name."""
        try:
            notes = [note for discussion in self.attempt('discussions', (number,)) for note in discussion['notes']]
        except Problem:
            return None
        where = ('new_path', 'new_line', 'old_line', 'head_sha')
        return next((note for note in reversed(notes) if note['body'].strip() == text.strip() and note.get('position')
                     and all(note['position'].get(name) == position.get(name) for name in where)), None)

    def read_discussions(self, number):
        return self.many(f'{self.path()}/merge_requests/{number}/discussions')

    def read_versions(self, number):
        return self.many(f'{self.path()}/merge_requests/{number}/versions')

    def read_version(self, number, version):
        return self.one(f'{self.path()}/merge_requests/{number}/versions/{version}')['diffs']

    def position(self, args):
        """Where a note hangs, in GitLab's terms."""
        for _ in range(15):
            newest = (self.read('versions', args.number) or [{'head_commit_sha': None}])[0]
            if newest['head_commit_sha'] == args.sha or self.board.best_effort:
                break
            time.sleep(self.pace() * 2)  # after a push GitLab works the diff out in the background
        if newest['head_commit_sha'] != args.sha:
            self.fail(self.forge.REFUSED, f'commit {args.sha} is not the head of !{args.number}: its newest diff is of {newest["head_commit_sha"]}')
        # GitLab takes a note on any path, also one that is not there.
        file = next((file for file in self.read('version', args.number, newest['id']) if args.path in (file['new_path'], file['old_path'])), None)
        if not file:
            self.fail(self.forge.REFUSED, f'!{args.number} does not change {args.path}')
        position = {**{f'{name}_sha': newest[f'{name}_commit_sha'] for name in ('base', 'start', 'head')},
                    'position_type': 'text' if args.line else 'file', 'old_path': file['old_path'], 'new_path': file['new_path']}
        if not args.line:
            return position
        # The lines in the JSON of a version can all be empty, without a word; the raw text is complete.
        lines_of = part_of(self.read('raw_diff', args.number), file['old_path'], file['new_path'])
        if not lines_of:
            self.fail(self.forge.REFUSED, f'!{args.number} changes no lines of {args.path}; leave out --line to note the whole file')

        def point(line):
            old, new, kind = locate(lines_of, args.side, line)
            lines = {**({'old_line': old} if kind != 'new' else {}), **({'new_line': new} if kind != 'old' else {})}
            return lines, {'line_code': f'{hashlib.sha1(file["new_path"].encode()).hexdigest()}_{old}_{new}', 'type': kind, **lines}
        lines, end = point(args.line)
        position.update(lines)
        if args.start_line:
            position['line_range'] = {'start': point(args.start_line)[1], 'end': end}
        return position

    def change_resolve(self, args):
        path = f'{self.path()}/merge_requests/{args.number}/discussions/{quote(args.thread, safe="")}'
        done = self.write('PUT', path, {'resolved': True}, f'Resolve outcome unknown for thread {args.thread}; read change threads before retrying')
        if not all(note['resolved'] for note in done['notes'] if note['resolvable']):
            self.fail(self.forge.REFUSED, f'GitLab answered yes, but thread {args.thread} is not resolved')

    # ── merging ─────────────────────────────────────────────────────────
    def read_approval(self, number):
        path = f'{self.path()}/merge_requests/{number}'

        def snapshot():
            change = self.one(path)
            return {name: change[name] for name in ('sha', 'state', 'description', 'target_branch', 'project_id')}
        change = snapshot()
        issues = {issue['iid'] for issue in self.many(f'{path}/closes_issues') if issue['project_id'] == change['project_id']}
        if snapshot() != change:
            raise Problem(f'!{number} changed while it was read')
        # That list is empty for another target than the default branch, and for a few seconds after opening.
        issues |= body_links(change['description'] or '', self.url, self.board.repo())
        return {'headRefOid': change['sha'], 'state': state(change['state']), 'issues': sorted(issues)}

    def change_approval(self, args):
        return self.read('approval', args.number)

    def read_approvers(self, number):
        path = f'{self.path()}/merge_requests/{number}'
        least = self.read_least(self.one(path)['target_branch'])
        return {'roles': [name for level, name in ROLES.items() if least and level >= least],
                'pressed': [entry['user']['username'] for entry in self.one(f'{path}/approvals')['approved_by']]}

    def read_least(self, branch):
        """The lowest role number that may merge into a branch, or None when no role may."""
        rules = [rule for rule in self.many(f'{self.path()}/protected_branches') if covers(rule['name'], branch)]
        # Of several rules GitLab applies the most open one, and who may push may merge.
        levels = [entry['access_level'] for rule in rules for entry in rule['merge_access_levels'] + rule['push_access_levels']
                  if not any(entry.get(who) for who in ('deploy_key_id', 'user_id', 'group_id')) and 0 < (entry['access_level'] or 0) <= 50] if rules else [30]
        return max(30, min(levels)) if levels else None

    def approvers(self, args):
        """Not a verb: the roles whose done counts for this change, and who pressed Approve, which never does."""
        return self.read('approvers', args.number)

    def read_mergeable(self, number):
        """(would GitLab merge it, why not, the change, the author notes to resolve first)."""
        path = f'{self.path()}/merge_requests/{number}'
        change, project = self.one(path), self.one(self.path())
        status, can = change['detailed_merge_status'], change['user']['can_merge']
        if state(change['state']) != 'OPEN':
            return False, 'not_open', change, []
        if not can:  # the status does not look at who asks
            return False, 'no_permission', change, []
        if project['squash_option'] == 'never':
            return False, 'squash_never', change, []
        if status == 'mergeable':
            return True, None, change, []
        if status in SETTLING:
            return None, status, change, []
        why = BLOCKERS.get(status)
        if not why:
            raise Problem(f'!{number} has the merge status {status!r}, which super-board does not know', final=True)
        if why != 'threads':
            return False, why, change, []
        open_ones = [discussion for discussion in self.read_discussions(number)
                     if any(note['resolvable'] and not note['resolved'] for note in discussion['notes'])]
        ours = {self.read_user()} | (self.owner.bots() if self.board.machine else set())
        if not open_ones or not all(self.own_note(discussion, ours) for discussion in open_ones):
            return (False, why, change, []) if open_ones else (None, 'checking', change, [])
        # Only our own notes are in the way. What else is wrong stands behind them.
        checks = self.project(CHECKS_QUERY, iid=str(number))['mergeRequest']['mergeabilityChecks']
        states = {check['identifier'].lower(): check['status'] for check in checks}
        if 'CHECKING' in states.values():
            return None, 'checking', change, []
        failed = [name for name, value in states.items() if value == 'FAILED' and name != 'discussions_not_resolved']
        if unknown := [name for name in failed if name not in BLOCKERS]:
            raise Problem(f'!{number} fails the merge check {unknown[0]!r}, which super-board does not know', final=True)
        if failed:
            why = next((name for name in ('conflict', 'need_rebase') if name in failed), BLOCKERS[failed[0]])
            running = why == 'pipeline' and (change.get('head_pipeline') or {}).get('status') in RUNNING
            return False, 'pipeline_running' if running else why, change, []
        return True, None, change, [discussion['id'] for discussion in open_ones]

    @staticmethod
    def own_note(discussion, ours):
        """An author note super-board wrote and nobody answered."""
        return all(note['author']['username'] in ours and AUTHOR_NOTE in note['body'] for note in discussion['notes'] if not note['system'])

    def mergeable(self, number, wait=lambda found: found[0] is None):
        """GitLab works the answer out in the background, so ask until it has one."""
        for _ in range(15):
            found = self.read('mergeable', number)
            if not wait(found) or self.board.best_effort:
                return found
            time.sleep(self.pace() * 2)
        return found

    def unsettled(self, number, why):
        self.halt(f'GitLab still says {why!r} when asked if !{number} can be merged; the state is not known', 15,
                  {'read': 'mergeable', 'arguments': [number], 'repo': self.board.repo()})

    def change_mergeable(self, args):
        yes, why, change, _ = self.mergeable(args.number)
        if yes is None and not self.board.best_effort:
            self.unsettled(args.number, why)
        return {'mergeable': yes, 'reason': why, 'headRefOid': change['sha']}

    def change_merge(self, args):
        """Squash exactly args.sha into the target. Sent once, and believed only when GitLab shows the result."""
        self.check()
        yes, why, change, own = self.mergeable(args.number)
        self.same_head(change, args.sha)
        if yes is None:
            self.unsettled(args.number, why)
        if change['state'] == 'merged':  # by someone else: this call sent nothing
            return print('already merged at that commit', file=sys.stderr)
        if not yes:
            self.refuse_merge(args.number, why)
        for thread in own:
            self.change_resolve(self.forge.SimpleNamespace(number=args.number, thread=thread))
        if own:
            yes, why, change, own = self.mergeable(args.number, lambda found: found[0] is None or bool(found[3]))
            self.same_head(change, args.sha)
            if not yes or own:
                self.refuse_merge(args.number, why or 'threads')
        text = self.text_of(args.body_file) if args.body_file else ''
        message = '\n\n'.join(part for part in (args.subject or (text and change['title']), text) if part)
        data = {'sha': args.sha, 'squash': True, 'should_remove_source_branch': True, 'auto_merge': False,
                **({'squash_commit_message': self.plain(message)} if message else {})}
        try:
            made = self.deliver(['-X', 'PUT', f'{self.path()}/merge_requests/{args.number}/merge'], data)
        except Unclear as problem:
            return self.reconcile(args, str(problem))
        except self.forge.ForgeError as error:
            if error.code not in (self.forge.CONFIG, self.forge.REFUSED) or (error.data or {}).get('state'):  # a state is the lock's answer
                raise
            return self.refused_merge(args, error)
        if made.get('state') != 'merged':
            return self.reconcile(args, f'GitLab took the merge, but the change reads {made.get("state")!r}')
        self.proven(made, args)

    def same_head(self, change, sha):
        if change['sha'] != sha:
            self.fail(self.forge.REFUSED, f'the head is now {change["sha"]}', {'reason': 'head_moved'})

    def refuse_merge(self, number, why, said=''):
        reason = 'no_permission' if why == 'no_permission' else 'not_ready'
        self.fail(self.forge.REFUSED, f'GitLab does not merge !{number}: {why}{said and f" ({said})"}', {'reason': reason, 'cause': why})

    def refused_merge(self, args, error):
        """GitLab said no, so nothing was merged by this call. Find out why; its status can lag behind."""
        if error.code == self.forge.CONFIG:  # GitLab answers 401 both for a dead login and for no right to merge
            try:
                self.attempt('user', ())
            except Problem:
                raise error from None
        yes, why, change, _ = self.mergeable(args.number)
        self.same_head(change, args.sha)
        if change['state'] == 'merged':
            return print('already merged at that commit', file=sys.stderr)
        self.refuse_merge(args.number, 'no_permission' if error.code == self.forge.CONFIG else why or 'refused', str(error))

    def reconcile(self, args, problem):
        """The answer was lost. Look until the change is merged, or it is certain that nothing more comes."""
        for _ in range(10):
            change = self.read('merge_result', args.number)
            if change['state'] == 'merged':
                print('merge response was lost; GitLab confirms the merge', file=sys.stderr)
                return self.proven(change, args)
            if change['state'] == 'opened':
                self.same_head(change, args.sha)
            time.sleep(self.pace() * 2)
        self.halt(f'Merge outcome unknown for !{args.number}: {problem}. GitLab has not confirmed a merge; look at it before restarting. No merge was retried')

    def read_merge_result(self, number):
        change = self.one(f'{self.path()}/merge_requests/{number}')
        return {name: change[name] for name in ('state', 'sha', 'squash_commit_sha', 'merge_commit_sha')}

    def proven(self, change, args):
        """Merged is not enough: it must be the reviewed commit, and squashed."""
        if change.get('sha') != args.sha:
            self.halt(f'!{args.number} was merged at {change.get("sha")}, not at the reviewed {args.sha}; look at the target branch before restarting')
        if not change.get('squash_commit_sha'):
            self.halt(f'!{args.number} was merged, but GitLab names no squash commit: its commits may all be on the target branch. '
                      'Look at it, and at the squash setting of the project, before restarting')

    def change_push(self, args):
        return self.git.push(args.worktree)

    def change_prune(self, args):
        return self.git.prune(args.branches)

    def bots(self, authors):
        """{user id: is it a bot}. A note's author does not say."""
        ids = sorted({author['id'] for author in authors})
        found = {}
        for start in range(0, len(ids), PAGE):
            nodes = self.graphql(BOTS_QUERY, ids=[f'gid://gitlab/User/{number}' for number in ids[start:start + PAGE]])['users']['nodes']
            found.update({int(tail(node['id'])): node['bot'] for node in nodes})
        return found

    def read_threads(self, number):
        discussions = [[note for note in discussion['notes'] if note['resolvable']] and discussion
                       for discussion in self.read_discussions(number)]
        discussions = [discussion for discussion in discussions if discussion]
        bots = self.bots([note['author'] for discussion in discussions for note in discussion['notes']]) if discussions else {}
        page = f'{self.url}/{self.board.repo()}/-/merge_requests/{number}'
        return [{'id': discussion['id'], **self.place(discussion['notes'][0].get('position') or {}), 'outdated': None,
                 'resolved': all(note['resolved'] for note in discussion['notes'] if note['resolvable']),
                 'comments': [{'author': {'login': note['author']['username'], 'bot': bots.get(note['author']['id'])}, 'body': note['body'],
                               'id': note['id'], 'url': f'{page}#note_{note["id"]}'} for note in discussion['notes'] if not note['system']]}
                for discussion in discussions]

    @staticmethod
    def place(position):
        """Where a thread hangs. One on a whole file has no line, a general one no path either."""
        side = 'new' if position.get('new_line') else 'old' if position.get('old_line') else None
        line = position.get(f'{side}_line')
        start = ((position.get('line_range') or {}).get('start') or {}).get(f'{side}_line')
        return {'path': position.get('new_path') or position.get('old_path'), 'line': line, 'startLine': start if start != line else None, 'side': side}

    def change_threads(self, args):
        return self.read('threads', args.number)

    def read_history(self, since, most):
        changes, after = [], None
        while True:
            found = self.project(HISTORY_QUERY, since=f'{since}T00:00:00Z', first=min(25, most - len(changes)), after=after)['mergeRequests']
            changes += [self.as_history(node) for node in found['nodes']]
            after = found['pageInfo']['endCursor']
            if len(changes) >= most or not found['pageInfo']['hasNextPage']:
                return {'truncated': found['pageInfo']['hasNextPage'], 'changes': changes}

    @staticmethod
    def as_history(node):
        comments, threads = [], {}
        for note in node['notes']['nodes']:
            said = {'author': person(note['author']), 'body': note['body']}
            if not note['resolvable']:
                comments.append(said)
                continue
            place = note['position'] or {}
            thread = threads.setdefault(note['discussion']['id'], {'path': place.get('newPath') or place.get('oldPath'), 'resolved': True, 'comments': []})
            thread['resolved'] = thread['resolved'] and note['resolved']
            thread['comments'].append(said)
        return {'number': int(node['iid']), 'title': node['title'], 'url': node['webUrl'], 'mergedAt': node['mergedAt'], 'author': person(node['author']),
                'comments': comments, 'reviews': None, 'threads': list(threads.values()), 'partial': node['notes']['pageInfo']['hasNextPage'] or None}

    def change_history(self, args):
        return self.read('history', args.since, args.max)


def clock(moment):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(moment))
