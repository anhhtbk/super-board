#!/usr/bin/env python3
"""GitLab side of super-board-forge.py: self-managed CE, Free tier. Imported by it, never
run on its own. How GitLab behaves, and what was tried: docs/gitlab-forge/gitlab.md.

Every call is one glab api call, addressed by the board's config and never by the
checkout's remotes. A required read is a method named read_*: it gets three tries, each
checked for completeness, and its name and arguments go in the halt file so run resume
can repeat it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import time
from urllib.parse import quote, urlencode, urlsplit

# The columns in board order. The labels are fixed: docs/adr/0002.
COLUMNS = {'status::backlog': 'Backlog', 'status::ready': 'Ready', 'status::building': 'Building', 'status::qa': 'QA',
           'status::review': 'Review', 'status::blocked': 'Blocked', 'status::done': 'Done'}
COLORS = ('#6B7280', '#428BCA', '#ED9121', '#8E44AD', '#0E7490', '#C0392B', '#2E7D32')
DROPPED = 'dropped'
BOARD = 'super-board'
PAGE = 100
# A host may cut a command off after two minutes, so a longer wait is a halt.
LONGEST_WAIT = 90
SEARCHED = 500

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


def person(author):
    author = author or {}
    return {'login': author.get('username'), 'bot': author.get('bot')}


def tail(gid):
    """The number or hash at the end of a GraphQL id."""
    return str(gid).rsplit('/', 1)[-1]


class Adapter:
    name, cli, example_ref, notes = 'GitLab', 'glab', '!12', 'gitlab.md'

    def __init__(self, board, forge):
        self.board, self.forge = board, forge
        self.reader = forge.load('super-board-github-read.py')
        self.git = forge.load('super-board-forge-git.py').Git(self)
        self.environment = None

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
            bot, parts = self.board.bot(), urlsplit(self.url)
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

    def token_file(self):
        """The bot's token, one file per project, outside the repo."""
        block = self.board.gitlab()
        return Path.home() / '.config/super-board' / (quote(f'{block["url"].split("://", 1)[1]}/{block["project"]}', safe='') + '.token')

    def token(self):
        path = self.token_file()
        try:
            token = path.read_text(encoding='utf-8').strip()
        except (OSError, ValueError):
            token = ''
        if not token or re.search(r'\s', token):
            self.fail(self.forge.CONFIG, f'the bot {self.board.bot()} has no usable token in {path}; run /super-board onboard to issue one')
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
                      f'If your GitLab uses an internal CA, name its file: git config --global http.{self.url}/.sslCAInfo <file>')
        return answer

    def ask(self, arguments, data=None):
        """One call, sent again once when GitLab refused it for a rate limit: nothing was done then."""
        answer = self.glab(arguments, data)
        limit = answer.limit()
        if limit and limit[1] <= LONGEST_WAIT and not self.board.best_effort:
            wait = limit[1] + random.uniform(1, 5)
            print(f'[forge] rate limit {limit[0]}: waiting {wait:.0f} s, then one more try', file=sys.stderr)
            time.sleep(wait * self.pace())
            answer = self.glab(arguments, data)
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
            answer = self.ask(arguments, data)
        except Problem as problem:
            if self.board.best_effort:
                self.fail(self.forge.REFUSED, str(problem))
            # Nothing was written, so resuming only has to see that GitLab answers again.
            self.halt(str(problem), 1, {'read': 'user', 'arguments': [], 'repo': self.board.repo()}, **problem.limit)
        if answer.passing():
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
        return next((name for least, name in ((50, 'admin'), (40, 'maintain'), (30, 'write'), (20, 'triage'), (10, 'read')) if level >= least), 'none')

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

    def card_add(self, args):
        if not self.read('labels_of', args.number)[2]:
            self.place_card(args.number, 'Backlog', self.read('columns'))
        return {'id': None}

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
        return {'project': None} if args.title else {'id': None}

    def board_setup(self, args):
        """Labels first, then the board that shows them. What is there stays as it is."""
        made, labels = [], {label['name']: label['id'] for label in self.read('labels')}
        for name, color in {**dict(zip(COLUMNS, COLORS)), DROPPED: '#868686'}.items():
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

    def read_issue_comments(self, number):
        return [{'id': note['id'], 'body': note['body'], 'user': {'login': note['author']['username'], 'id': note['author']['id']},
                 'created_at': note['created_at'], 'updated_at': note['updated_at']} for note in self.notes_of('issues', number)]

    def issue_comments(self, args):
        return self.read('issue_comments', args.number)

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

    def read_diff(self, number, meta=None):
        meta = meta or self.read_change(number, files=True)
        # The JSON list of diffs leaves some files empty without saying so; the raw text does not.
        text = self.get(f'{self.path()}/merge_requests/{number}/raw_diffs')[0].text
        return self.reader.validate(text, 'diff', meta)

    def change_diff(self, args):
        meta = None
        if args.meta:
            try:
                meta = json.loads(Path(args.meta).read_text(encoding='utf-8'))
                meta = {name: meta[name] for name in ('files', 'additions', 'deletions')}
            except (OSError, ValueError, KeyError, TypeError) as error:
                self.fail(self.forge.USAGE, f'cannot read --meta: {error}')
        return self.read('diff', args.number, meta)

    def change_body(self, args):
        change = self.read('change', args.number)
        return {name: change[name] for name in ('headRefOid', 'body')}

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
                       for discussion in self.many(f'{self.path()}/merge_requests/{number}/discussions')]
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
