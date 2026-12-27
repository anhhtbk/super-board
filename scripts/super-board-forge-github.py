#!/usr/bin/env python3
"""GitHub side of super-board-forge.py. Imported by it, never run on its own.

Every gh command here is the one its caller sent before it moved to the module, down
to the argument order; tests/ pins them. Required reads go through
super-board-github-read.py, which owns the three tries and the halt file.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable

# The dependency graph: bodies and the last comments of every open issue in one query.
OPEN_ISSUES_QUERY = """
    query($owner:String!,$repo:String!,$endCursor:String){
      repository(owner:$owner,name:$repo){
        issues(states:OPEN,first:100,after:$endCursor){
          pageInfo{ hasNextPage endCursor }
          nodes{ number title body state labels(first:30){ nodes{ name } } comments(last:8){ nodes{ body } } }
        }
      }
    }"""

ITEMS_QUERY = """
query($owner:String!, $number:Int!, $after:String) {
  repositoryOwner(login:$owner) {
    ... on ProjectV2Owner {
      projectV2(number:$number) {
        items(first:100, after:$after) {
          pageInfo { endCursor hasNextPage }
          nodes {
            content { ... on Issue { number title labels(first:20){nodes{name}} } }
            fieldValues(first:8) {
              nodes { ... on ProjectV2ItemFieldSingleSelectValue {
                name field { ... on ProjectV2SingleSelectField { name } } } }
            }
          }
        }
      }
    }
  }
}
"""

# Hard ceiling on pagination depth. 20 pages × 100 items = 2000 cards, which
# is well past any realistic super-board project (the dispatcher's 5000-pt/hr
# GraphQL budget makes a 20-page snapshot a meaningful chunk of quota). If a
# project ever exceeds this, we print a truncation warning rather than loop
# forever on a buggy server response.
MAX_ITEM_PAGES = 20


def field_status(node: dict[str, Any]) -> str:
    """Read the `Status` single-select field from a project-item node."""
    for fv in (node.get("fieldValues", {}).get("nodes") or []):
        if fv and fv.get("field", {}).get("name") == "Status":
            return fv.get("name") or "Backlog"
    return "Backlog"


def paginate_items(
    fetch: Callable[[str | None], dict[str, Any]],
    max_pages: int = MAX_ITEM_PAGES,
) -> tuple[list[dict[str, Any]], bool]:
    """Walk `fetch(after) → graphql_payload` until pagination is exhausted.

    Pure: no I/O of its own — the `fetch` callable does all I/O. Returns
    (all_nodes, hit_cap), where `hit_cap` is True iff we stopped because
    of `max_pages` (i.e., the project is bigger than we surfaced).
    """
    all_nodes: list[dict[str, Any]] = []
    after: str | None = None
    for _ in range(max_pages):
        payload = fetch(after)
        items_section = (
            ((payload.get("data") or {})
                .get("repositoryOwner") or {})
                .get("projectV2") or {}
        ).get("items") or {}
        all_nodes.extend(items_section.get("nodes") or [])
        page_info = items_section.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            return all_nodes, False
        after = page_info.get("endCursor")
        if not after:
            return all_nodes, False
    return all_nodes, True


# One PR's head and linked issues in one snapshot. GitHub fills closingIssuesReferences
# only for PRs into the default branch, so a PR into another base takes its body's
# closing keywords.
APPROVAL_QUERY = '''query($owner:String!,$repo:String!,$pr:Int!,$endCursor:String){
          repository(owner:$owner,name:$repo){defaultBranchRef{name}
            pullRequest(number:$pr){headRefOid state baseRefName body
            closingIssuesReferences(first:100,after:$endCursor){
              pageInfo{hasNextPage endCursor} nodes{number repository{nameWithOwner}}
            }}}}'''

THREADS_QUERY = """
query($owner:String!,$repo:String!,$pr:Int!,$endCursor:String){
  repository(owner:$owner,name:$repo){ pullRequest(number:$pr){
    reviewThreads(first:100,after:$endCursor){ pageInfo{ hasNextPage endCursor }
      nodes{ id path line startLine diffSide subjectType isOutdated isResolved
        comments(first:100){ nodes{ databaseId url author{ login __typename } body } } } } } }
}"""

RESOLVE_QUERY = 'mutation($threadId:ID!){resolveReviewThread(input:{threadId:$threadId}){thread{isResolved}}}'

HISTORY_QUERY = """
query($q: String!, $cursor: String) {
  search(query: $q, type: ISSUE, first: 25, after: $cursor) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest {
      number title url mergedAt author { login __typename }
      comments(first: 100) { nodes { author { login __typename } body createdAt } }
      reviews(first: 50) { nodes { author { login __typename } state body submittedAt } }
      reviewThreads(first: 50) { nodes { path isResolved
        comments(first: 20) { nodes { author { login __typename } body } } } }
    } }
  }
}
"""

# GitHub's closing keywords: KEYWORD[:] #N or KEYWORD[:] owner/repo#N.
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+([\w.-]+/[\w.-]+)?#(\d+)\b", re.I)


def body_links(body, repo):
    """Same-repo issues a PR body closes; other-repo references are ignored."""
    return {int(n) for other, n in CLOSES.findall(body) if not other or other.lower() == repo.lower()}


def graphql_command(query, variables):
    command = ['gh', 'api', 'graphql', '-f', f'query={query}']
    return command + [part for name, value in variables.items() if value is not None for part in ('-F', f'{name}={value}')]


def person(author):
    author = author or {}
    return {'login': author.get('login'), 'bot': author.get('__typename') == 'Bot' or str(author.get('login', '')).endswith('[bot]')}


def note(node, **extra):
    return {'author': person(node.get('author')), 'body': node.get('body') or '', **extra}


NOT_FOUND = re.compile(r'Could not resolve to an? (?:Issue|PullRequest|issue or pull request)', re.I)


# GitHub answered, and the answer was no: nothing was written.
REFUSED = re.compile(r'HTTP 4\d\d|already exists|No commits between|must first push|Could not resolve to a', re.I)


class Adapter:
    name, cli, example_ref, notes = 'GitHub', 'gh', '#12', 'github.md'
    one_numbering = True  # issues and PRs share their numbers
    review_help = ''

    def __init__(self, board, forge):
        self.board, self.forge = board, forge
        self.reader = forge.load('super-board-github-read.py')
        self.git = forge.load('super-board-forge-git.py').Git(self)
        # The commands are fixed, so a malformed payload is GitHub's fault and halts (#32).
        os.environ['SB_GITHUB_READ_STRICT'] = '1'
        # A missing issue or change is an answer (exit 3), not an outage.
        permanent = self.reader.permanent_error

        def permanent_error(text):
            self.not_found(text)
            return permanent(text)
        self.reader.permanent_error = permanent_error

    def fail(self, code, message, data=None):
        raise self.forge.ForgeError(code, message, data)

    def not_found(self, text):
        if NOT_FOUND.search(text):
            self.fail(self.forge.NOT_FOUND, text.strip().splitlines()[0])

    def halted(self, error):
        self.fail(self.forge.HALTED, f'HALT: {error}. Saved at {self.reader.halt_path()}')

    def read(self, args, kind='json', meta=None):
        """One required read: (text, parsed value)."""
        if self.board.best_effort:
            return self.read_once(args, kind, meta)
        try:
            return self.reader.read(args, kind, meta)
        except self.reader.ReadHalted as error:
            self.halted(error)
        except ValueError as error:
            self.fail(self.forge.USAGE, str(error))

    def read_once(self, args, kind, meta=None):
        try:
            # The cleanup hook's users can name another gh.
            result = subprocess.run([os.environ.get('CLEANUP_WT_GH') or 'gh', *args], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as error:
            self.fail(self.forge.REFUSED, f'gh could not run: {error}')
        text = result.stdout.decode('utf-8', 'replace')
        if result.returncode:
            message = result.stderr.decode('utf-8', 'replace').strip() or text.strip()
            self.not_found(message)
            self.fail(self.forge.REFUSED, message or f'gh exited {result.returncode}')
        try:
            return text, self.reader.validate(text, kind, meta)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            self.fail(self.forge.REFUSED, f'gh returned incomplete data: {error}')

    def send(self, args, data=None):
        """One write, sent once: (its output, None) or (None, what went wrong)."""
        try:
            result = subprocess.run(['gh', *args], input=(data or '').encode(), capture_output=True)
        except OSError as error:
            self.fail(self.forge.REFUSED, f'gh could not run: {error}')
        text = result.stdout.decode('utf-8', 'replace').strip()
        if result.returncode == 0:
            return text, None
        message = result.stderr.decode('utf-8', 'replace').strip() or text or f'gh exited {result.returncode}'
        self.not_found(message)
        return None, message

    def check(self):
        if not self.board.best_effort:
            self.run_check(None)

    def write(self, args, unknown, data=None, refused=None):
        """A write whose failure leaves GitHub in an unknown state: never sent twice, it halts the run.
        `refused`: what gh says when nothing was written, which is 69 and no halt."""
        self.check()
        text, problem = self.send(args, data)
        if problem is None:
            return text
        if self.board.best_effort or refused and refused.search(problem):
            self.fail(self.forge.REFUSED, problem)
        print(problem, file=sys.stderr)
        self.halt(unknown)

    def rest(self, path):
        """A path in this repo. gh fills {owner}/{repo} from GH_REPO, else from the checkout."""
        if self.board.repo_override:
            os.environ['GH_REPO'] = self.board.repo_override
        return f'repos/{{owner}}/{{repo}}/{path}'

    def text_of(self, path):
        try:
            return Path(path).read_text(encoding='utf-8')
        except (OSError, ValueError) as error:
            self.fail(self.forge.USAGE, f'cannot read --body-file: {error}')

    def write_json(self, method, path, data, unknown):
        """One REST write; returns what was made as {id, url}."""
        made = self.write(['api', '-X', method, self.rest(path), '--input', '-', '--jq', '{id, url: .html_url}'],
                          unknown, json.dumps(data, ensure_ascii=False), REFUSED)
        return json.loads(made)

    def auth_status(self, args):
        """Who gh works as. Not a required read: no halt file for a login that is missing."""
        try:
            result = subprocess.run(['gh', 'auth', 'status', '--hostname', 'github.com'], stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, errors='replace', timeout=30)
        except (OSError, subprocess.SubprocessError) as error:
            self.fail(self.forge.CONFIG, f'gh could not run: {error}')
        said = result.stdout + result.stderr
        # One block per account; only one is the active one.
        blocks = re.findall(r'Logged in to \S+ (?:account|as) (\S+)(.*?)(?=Logged in to |\Z)', said, re.S)
        active = [login for login, rest in blocks if 'Active account: false' not in rest]
        if result.returncode or not active:
            self.fail(self.forge.CONFIG, said.strip() or 'gh is not logged in')
        return {'login': active[0]}

    # ── repo ────────────────────────────────────────────────────────────
    def repo_get(self, args):
        if not args.live and 'defaultBranchRef' not in args.fields:
            name = self.board.repo()
            return {'nameWithOwner': name, 'owner': {'login': name.split('/')[0]}}
        command = ['repo', 'view']
        if self.board.repo_override or not args.live:
            command.append(self.board.repo())
        command += ['--json', ','.join(args.fields)]
        # The two lookups scripts make on their own print a bare string.
        if args.fields == ['owner']:
            return {'owner': {'login': self.read([*command, '-q', '.owner.login'], 'scalar')[0].strip()}}
        if args.fields == ['nameWithOwner']:
            return {'nameWithOwner': self.read([*command, '--jq', '.nameWithOwner'], 'scalar')[0].strip()}
        return self.read(command, 'object')[1]

    def repo_raw_url(self, args):
        return self.git.raw_urls(f'https://github.com/{self.board.repo()}/raw', args.sha, args.paths)

    def user_permission(self, args):
        return {'permission': self.read(['api', f'repos/{self.board.repo()}/collaborators/{args.login}/permission'], 'permission')[1]['permission']}

    # ── board and cards ─────────────────────────────────────────────────
    def project(self):
        """(owner, number) of the board, as strings."""
        block = self.board.config.get('project') or {}
        owner = block.get('owner') or os.environ.get('BUILD_LOOP_OWNER')
        number = block.get('number') or os.environ.get('BUILD_LOOP_PROJECT')
        if owner is None or number is None:
            self.fail(self.forge.CONFIG, 'cannot tell which GitHub project this is: pass a --config with project.owner and project.number')
        return str(owner), str(number)

    def board_inspect(self, args):
        if not (args.columns or args.id or args.title):
            self.fail(self.forge.USAGE, 'board inspect takes one of --columns, --id, --title on GitHub; the full check is for GitLab')
        if args.title:
            return {'project': self.board_titled(args.title, args.owner or self.project()[0])}
        if args.id:
            return {'id': self.project_id(full=not self.board.best_effort)}
        ids = self.column_ids()
        return {'columns': list(ids['options']), 'ids': ids}

    def board_setup(self, args):
        self.fail(self.forge.USAGE, 'board setup is for GitLab; on GitHub super-board-setup.py checks the board')

    def board_titled(self, title, owner):
        for project in self.read(['project', 'list', '--owner', owner, '--format', 'json'], 'projects')[1]['projects']:
            if (project.get('title') or '').lower() == title.lower():
                return {'owner': owner, 'number': project['number']}
        self.fail(self.forge.NOT_FOUND, f'no project titled {title!r} under {owner}')

    def column_ids(self):
        owner, number = self.project()
        fields = self.read(['project', 'field-list', number, '--owner', owner, '--format', 'json'], 'fields')[1]['fields']
        status = next(field for field in fields if field.get('name') == 'Status')
        return {'field': status['id'], 'options': {option['name']: option['id'] for option in status['options']}}

    def project_id(self, full=False):
        owner, number = self.project()
        command = ['project', 'view', number, '--owner', owner, '--format', 'json']
        if full:
            return self.read(command, 'project')[1]['id']
        return self.read([*command, '--jq', '.id'], 'scalar')[0].strip()

    def card_add(self, args):
        owner, number = self.project()
        url = args.url or f'https://github.com/{self.board.repo()}/issues/{args.number}'
        return {'id': self.write(['project', 'item-add', number, '--owner', owner, '--url', url, '--format', 'json', '--jq', '.id'],
                                 f'Project item add outcome unknown for issue #{args.number}; reconcile before retrying')}

    def card_move(self, args):
        if not args.id:
            return self.card_move_by_number(args)
        ids = args.ids or {'project': self.project_id(), **self.column_ids()}
        column = next((name for name in args.columns if ids['options'].get(name)), None)
        if column is None:
            self.fail(self.forge.NOT_FOUND, f'this board has no column named {" or ".join(args.columns)}')
        self.write(['project', 'item-edit', '--id', args.id, '--project-id', ids['project'], '--field-id', ids['field'],
                    '--single-select-option-id', ids['options'][column]],
                   f'Project column move outcome unknown for issue #{args.number}; reconcile before retrying')
        return {'status': column}

    def card_move_by_number(self, args):
        if len(args.columns) != 1:
            self.fail(self.forge.USAGE, 'card move takes one column, or several with --id')
        self.check()
        self.card_script('--repo', self.board.repo(), 'move', str(args.number), args.columns[0])
        return {'status': args.columns[0]}

    def card_status(self, args):
        return {'status': self.card_script('--repo', self.board.repo(), 'status', str(args.number)).decode().strip()}

    def card_script(self, *arguments):
        """super-board-card.sh keeps the cached ids and the cheap board read."""
        owner, number = self.project()
        script = Path(self.reader.__file__).with_name('super-board-card.sh')
        result = subprocess.run(['bash', str(script), '--owner', owner, '--number', number, *arguments], stdout=subprocess.PIPE)
        if result.returncode:
            self.fail(result.returncode, '')
        return result.stdout

    def card_list(self, args):
        owner, number = self.project()
        if self.board.best_effort:
            return self.card_pages(owner, number)
        if args.item_list:
            items = self.read(['project', 'item-list', number, '--owner', owner, '--format', 'json', '--limit', '500'], 'items')[1]['items']
        else:
            items = json.loads(self.card_script('items'))['items']
        cards = []
        for item in items:
            content = item.get('content') or {}
            cards.append({'number': content.get('number'), 'title': content.get('title') or item.get('title'), 'url': content.get('url'),
                          'type': content.get('type'), 'status': item.get('status'), 'id': item.get('id'),
                          'labels': [{'name': name} for name in item.get('labels') or []],
                          'assignees': [{'login': login} for login in item.get('assignees') or []]})
        return cards

    def card_pages(self, owner, number):
        """The status snapshot's own board read: one try, at most MAX_ITEM_PAGES pages, no url or id."""
        def fetch(after):
            command = ['api', 'graphql', '-f', f'query={ITEMS_QUERY}', '-F', f'owner={owner}', '-F', f'number={number}']
            if after:
                # First page leaves `$after` unset → GraphQL defaults to null.
                command += ['-F', f'after={after}']
            return self.read(command)[1]
        nodes, hit_cap = paginate_items(fetch)
        if hit_cap:
            print(f'warning: stopped after {MAX_ITEM_PAGES * 100} items — kanban may not show every card', file=sys.stderr)
        cards = []
        for node in nodes:
            content = node.get('content') or {}
            if content.get('number'):  # this query reads issues only
                cards.append({'number': content['number'], 'title': content.get('title') or '', 'type': 'Issue', 'status': field_status(node),
                              'labels': [{'name': label['name']} for label in (content.get('labels') or {}).get('nodes') or [] if label.get('name')]})
        return cards

    # ── issues ──────────────────────────────────────────────────────────
    def repo_flag(self, flag='--repo'):
        """Only when the caller named a repo; gh works out the checkout's own otherwise."""
        return [flag, self.board.repo_override] if self.board.repo_override else []

    def issue_get(self, args):
        view = ['issue', 'view', str(args.number)]
        # The two lookups scripts make on their own print a bare string.
        if args.fields == ['state']:
            return {'state': self.read([*view, *self.repo_flag(), '--json', 'state', '-q', '.state'], 'state')[0].strip()}
        if args.fields == ['url']:
            return {'url': self.read([*view, *self.repo_flag('-R'), '--json', 'url', '--jq', '.url'], 'scalar')[0].strip()}
        kind = 'issue' if {'number', 'title', 'body'} <= set(args.fields) else 'object'
        return self.read([*view, *self.repo_flag(), '--json', ','.join(args.fields)], kind)[1]

    def issue_list(self, args):
        if 'comments' in args.fields:
            return self.open_issues(args)
        kind = 'issues-closed' if args.state == 'closed' and {'number', 'title', 'body', 'stateReason'} <= set(args.fields) else 'array'
        return self.read(['issue', 'list', '--repo', self.board.repo(), '--state', args.state, '--limit', str(args.limit),
                          *(['--label', args.label] if args.label else []), '--json', ','.join(args.fields)], kind)[1]

    def open_issues(self, args):
        """gh issue list cannot return comments, so this is one GraphQL query for both."""
        extra = set(args.fields) - {'number', 'title', 'body', 'state', 'labels', 'comments'}
        if args.state != 'open' or args.label or extra:
            self.fail(self.forge.USAGE, 'issue list with comments reads all open issues, with the fields number title body state labels comments')
        owner, name = self.board.repo().split('/')
        pages = self.read(['api', 'graphql', '--paginate', '--slurp', '-f', f'query={OPEN_ISSUES_QUERY}',
                           '-F', f'owner={owner}', '-F', f'repo={name}'], 'issues')[1]
        return [{**node, 'labels': node['labels']['nodes'], 'comments': node['comments']['nodes']} for node in self.reader.issue_nodes(pages)]

    def issue_history(self, args):
        # stateReason stays null: today's query does not read it.
        return self.reader.issue_nodes(self.read(self.reader.history_args(self.board.repo()), 'issue-history')[1])

    def issue_create(self, args):
        unknown = f'Issue creation outcome unknown for "{args.title}"; look for it before retrying'
        labels = [part for label in args.label for part in ('--label', label)]
        url = self.write(['issue', 'create', *self.repo_flag('-R'), '--title', args.title, '--body-file', args.body_file, *labels], unknown)
        number = re.search(r'/issues/([0-9]+)$', url)
        if not number:
            self.halt(unknown)
        return {'number': int(number[1]), 'url': url.splitlines()[-1]}

    def comment(self, noun, args, unknown):
        """GitHub keeps the comments of issues and PRs together. A script's one-liner goes
        through gh; an agent's file or edit goes over REST, which spends no GraphQL points."""
        if args.body is not None and not args.edit:
            self.write([noun, 'comment', str(args.number), *self.repo_flag('-R'), '--body', args.body], unknown)
            return None
        data = {'body': args.body if args.body is not None else self.text_of(args.body_file)}
        if args.edit:
            return self.write_json('PATCH', f'issues/comments/{args.edit}', data, unknown)
        return self.write_json('POST', f'issues/{args.number}/comments', data, unknown)

    def issue_comment(self, args):
        return self.comment('issue', args, f'Comment outcome unknown for #{args.number}; inspect before retrying')

    def issue_comments(self, args):
        """Every comment of an issue or a PR: GitHub numbers both together."""
        pages = self.read(['api', '--paginate', '--slurp', f'repos/{self.board.repo()}/issues/{args.number}/comments?per_page=100'], 'comments')[1]
        fields = ('id', 'body', 'user', 'created_at', 'updated_at')
        return [{name: comment.get(name) for name in fields} for page in pages for comment in page]

    def issue_edit(self, args):
        flags = [part for flag, value in (('--title', args.title), ('--body-file', args.body_file)) if value for part in (flag, value)]
        if not flags:
            self.fail(self.forge.USAGE, 'issue edit needs --title or --body-file')
        self.edit_issue(args.number, *flags)

    def edit_issue(self, number, *flags):
        self.write(['issue', 'edit', str(number), *self.repo_flag('-R'), *flags],
                   f'Edit outcome unknown for issue #{number} ({" ".join(flags)}); reconcile before retrying')

    def issue_close(self, args):
        self.write_json('PATCH', f'issues/{args.number}', {'state': 'closed', 'state_reason': 'not_planned' if args.dropped else 'completed'},
                        f'Close outcome unknown for issue #{args.number}; inspect before retrying')

    def issue_label(self, args):
        flags = [part for flag, labels in (('--add-label', args.add), ('--remove-label', args.remove)) for label in labels for part in (flag, label)]
        if not flags:
            self.fail(self.forge.USAGE, 'issue label needs --add or --remove')
        self.edit_issue(args.number, *flags)

    def issue_claim(self, args):
        bot = self.board.bot(args.bot)
        if not bot:
            return
        self.check()
        # An unclear claim is a lost one: no halt, and the assignee stays, as it may be another run's.
        _, problem = self.send(['issue', 'edit', str(args.number), *self.repo_flag('-R'), '--add-assignee', bot])
        if problem:
            self.fail(self.forge.CLAIM_LOST, f'claim on #{args.number} failed: {problem}')
        if args.no_read_back:
            return
        # Adding an assignee succeeds when someone else is already assigned.
        view = self.read(['issue', 'view', str(args.number), *self.repo_flag('-R'), '--json', 'assignees'], 'object')[1]
        others = [person['login'] for person in view['assignees'] if person['login'].lower() != bot.lower()]
        if others or not view['assignees']:
            self.issue_release(args)
            self.fail(self.forge.CLAIM_LOST, f'claim on #{args.number} lost to {", ".join(others) or "nobody: the claim did not stick"}')

    def issue_release(self, args):
        bot = self.board.bot(args.bot)
        if bot:
            self.edit_issue(args.number, '--remove-assignee', bot)

    def label_ensure(self, args):
        self.write(['label', 'create', args.name, *self.repo_flag('-R'), '--color', args.color, '--force'],
                   f'Label outcome unknown for {args.name}; inspect before retrying')

    # ── changes ─────────────────────────────────────────────────────────
    def change_list(self, args):
        if args.head_prefix is not None:
            return self.changes_on(args)
        fields = self.change_fields(args)
        strict = {'merged': ('prs-merged', {'title', 'body', 'url'}), 'open': ('prs-open', {'title', 'body', 'url', 'headRefName', 'files'})}
        kind, needs = strict.get(args.state, ('array', set()))
        changes = self.read(['pr', 'list', *self.repo_flag(), '--state', args.state, '--limit', str(args.limit),
                             *(['--search', args.search] if args.search else []), '--json', ','.join(fields)], kind if needs <= set(fields) else 'array')[1]
        return [self.with_ref(change) for change in changes]

    @staticmethod
    def change_fields(args):
        """What to ask gh for: `ref` is made from the number."""
        fields = [field for field in args.fields if field != 'ref']
        return ['number', *fields] if 'ref' in args.fields and 'number' not in fields else fields

    @staticmethod
    def with_ref(change):
        return {**change, 'ref': f'#{change["number"]}'} if 'number' in change else change

    def changes_on(self, args):
        """The open PRs whose branch starts with a prefix; one cheap read, numbers only."""
        if args.state != 'open' or set(args.fields) - {'number', 'ref'}:
            self.fail(self.forge.USAGE, 'change list --head-prefix reads open changes only, with the fields number,ref')
        if not re.fullmatch(r'[\w./-]+', args.head_prefix):
            self.fail(self.forge.USAGE, f'{args.head_prefix!r} cannot start a branch name')
        text = self.read(['pr', 'list', *self.repo_flag(), '--state', 'open', '--json', 'number,headRefName',
                          '--jq', f'.[] | select(.headRefName | startswith("{args.head_prefix}")) | .number'], 'issue-numbers')[0]
        return [self.with_ref({'number': int(number)}) for number in text.split()]

    def change_get(self, args):
        view = ['pr', 'view', str(args.number), *self.repo_flag(), '--json']
        fields = self.change_fields(args)
        # The gate's own lookup prints a bare string.
        if fields == ['headRefName', 'headRefOid']:
            text = self.read([*view, 'headRefName,headRefOid', '-q', '.headRefName + " " + .headRefOid'], 'head')[0]
            return dict(zip(fields, text.split()))
        kinds = {'merge-state': {'state', 'mergeCommit', 'headRefOid'},
                 'metadata': {'labels', 'files', 'additions', 'deletions', 'changedFiles', 'body'}}
        kind = next((kind for kind, needs in kinds.items() if needs <= set(fields)), 'object')
        return self.with_ref(self.read([*view, ','.join(fields)], kind)[1])

    def change_diff(self, args):
        if args.meta:
            try:
                meta = json.loads(Path(args.meta).read_text(encoding='utf-8'))
            except (OSError, ValueError) as error:
                self.fail(self.forge.USAGE, f'cannot read --meta: {error}')
        else:
            meta = self.read(['pr', 'view', str(args.number), *self.repo_flag(), '--json', 'files,labels,body,additions,deletions,changedFiles'], 'metadata')[1]
        return self.read(['pr', 'diff', str(args.number), *self.repo_flag()], 'diff', meta)[0]

    def change_body(self, args):
        # REST, not gh pr view/edit: lanes do this about three times a card, and the REST
        # quota is separate from the GraphQL one the board lives on.
        path = self.rest(f'pulls/{args.number}')
        if args.body_file is None:
            return self.read(['api', path, '--jq', '{headRefOid: .head.sha, body: (.body // "")}'], 'body')[1]
        body = self.text_of(args.body_file)
        self.write(['api', '-X', 'PATCH', path, '--input', '-'], f'PR body update outcome unknown for #{args.number}; read the body before retrying',
                   json.dumps({'body': body}, indent=2, ensure_ascii=False) + '\n')

    def change_comment(self, args):
        return self.comment('pr', args, f'Comment outcome unknown for PR #{args.number}; inspect before retrying')

    def change_create(self, args):
        unknown = f'PR creation outcome unknown for "{args.title}"; look for it before retrying'
        flags = [part for flag, value in (('--base', args.base), ('--head', args.head)) if value for part in (flag, value)]
        labels = [part for label in args.label for part in ('--label', label)]
        said = self.write(['pr', 'create', *self.repo_flag('-R'), *(['--draft'] if args.draft else []), *flags,
                           '--title', args.title, '--body-file', args.body_file, *labels], unknown, refused=REFUSED)
        found = re.search(r'\S+/pull/([0-9]+)$', said)
        if not found:
            self.halt(unknown)
        return self.with_ref({'number': int(found[1]), 'url': found[0]})

    def change_ready(self, args):
        self.write(['pr', 'ready', str(args.number), *self.repo_flag('-R')],
                   f'Draft state unknown for PR #{args.number}; read it before retrying', refused=REFUSED)

    def change_note(self, args):
        unknown, data = f'Note outcome unknown for PR #{args.number}; read change threads before retrying', {'body': self.text_of(args.body_file)}
        if args.edit:
            return self.write_json('PATCH', f'pulls/comments/{args.edit}', data, unknown)
        if not args.path or not args.sha:
            self.fail(self.forge.USAGE, 'a new note needs --path and --sha')
        if args.start_line and not args.line:
            self.fail(self.forge.USAGE, '--start-line needs --line')
        data.update(path=args.path, commit_id=args.sha)
        side = {'new': 'RIGHT', 'old': 'LEFT'}[args.side]
        data.update({'line': args.line, 'side': side} if args.line else {'subject_type': 'file'})
        if args.start_line:
            data.update(start_line=args.start_line, start_side=side)
        return self.write_json('POST', f'pulls/{args.number}/comments', data, unknown)

    def change_resolve(self, args):
        self.write(graphql_command(RESOLVE_QUERY, {'threadId': args.thread})[1:],
                   f'Resolve outcome unknown for thread {args.thread}; read change threads before retrying', refused=REFUSED)

    def pull_request_pages(self, query, number, kind):
        owner, name = self.board.repo().split('/')
        pages = self.read(['api', 'graphql', '--paginate', '--slurp', '-f', f'query={query}',
                           '-F', f'owner={owner}', '-F', f'repo={name}', '-F', f'pr={number}'], kind)[1]
        return [page['data']['repository'] for page in pages]

    def change_threads(self, args):
        pages = self.pull_request_pages(THREADS_QUERY, args.number, 'array')
        return [{'id': thread['id'], 'path': thread['path'], 'line': thread['line'], 'startLine': thread['startLine'],
                 'side': None if thread['subjectType'] == 'FILE' else {'RIGHT': 'new', 'LEFT': 'old'}[thread['diffSide']],
                 'outdated': thread['isOutdated'], 'resolved': thread['isResolved'],
                 'comments': [note(comment, id=comment['databaseId'], url=comment['url']) for comment in thread['comments']['nodes']]}
                for page in pages for thread in page['pullRequest']['reviewThreads']['nodes']]

    def change_approval(self, args):
        # Paginate linked issues too: an omitted newer request must never make an older
        # approval authoritative.
        repo, snapshots, issues = self.board.repo(), set(), set()
        for repository in self.pull_request_pages(APPROVAL_QUERY, args.number, 'approval'):
            pr = repository['pullRequest']
            links = pr['closingIssuesReferences']
            snapshots.add((pr['headRefOid'], pr['state'], pr['baseRefName'], pr['body'], (repository['defaultBranchRef'] or {}).get('name')))
            issues |= {issue['number'] for issue in links['nodes'] if issue['repository']['nameWithOwner'].lower() == repo.lower()}
        if len(snapshots) != 1 or links['pageInfo']['hasNextPage']:
            self.fail(self.forge.REFUSED, 'the PR changed while it was read, or its issue links are incomplete')
        head, state, base, body, default = snapshots.pop()
        if not all(isinstance(value, str) for value in (base, body, default)):
            self.fail(self.forge.REFUSED, 'the PR has no readable base or body')
        if base != default:
            issues |= body_links(body, repo)
        return {'headRefOid': head, 'state': state, 'issues': sorted(issues)}

    def approvers(self, args):
        """Not a verb. A branch rule that asks for more is GitHub's to enforce, so nothing is read here."""
        return {'roles': ['write', 'maintain', 'admin'], 'pressed': []}

    def change_comments(self, args):
        return self.issue_comments(args)

    def change_mergeable(self, args):
        """GitHub's own answer covers text conflicts only and the gate never used it: null."""
        return {'mergeable': None, 'reason': None}

    def change_merge(self, args):
        self.check()
        # --match-head-commit makes GitHub refuse anything pushed after this SHA.
        flags = [part for flag, value in (('--subject', args.subject), ('--body-file', args.body_file)) if value for part in (flag, value)]
        text, problem = self.send(['pr', 'merge', str(args.number), *self.repo_flag(), '--squash', '--delete-branch', *flags,
                                   '--match-head-commit', args.sha])
        print('\n'.join((text or problem or '').splitlines()[-3:]), file=sys.stderr)
        if problem is None:
            return
        args.fields = ['state', 'mergeCommit', 'headRefOid']
        now = self.change_get(args)
        if now['state'] == 'MERGED':
            print('merge response was lost; GitHub confirms the merge commit', file=sys.stderr)
        elif now['headRefOid'] != args.sha:
            self.fail(self.forge.REFUSED, f'the PR head is now {now["headRefOid"]}', {'reason': 'head_moved'})
        else:
            self.halt(f'Merge response failed and GitHub has not confirmed a merge; reconcile PR #{args.number} before restarting. No merge was retried.')

    def graphql(self, query, variables):
        return self.read(graphql_command(query, variables)[1:])[1]

    def change_history(self, args):
        words = f'repo:{self.board.repo()} is:pr is:merged merged:>={args.since}'
        changes, cursor = [], None
        while len(changes) < args.max:
            found = self.graphql(HISTORY_QUERY, {'q': words, 'cursor': cursor})['data']['search']
            for pr in filter(None, found['nodes']):
                changes.append({
                    **{name: pr[name] for name in ('number', 'title', 'url', 'mergedAt')}, 'author': person(pr.get('author')),
                    'comments': [note(comment) for comment in pr['comments']['nodes'] if comment.get('body')],
                    'reviews': [note(review, state=review.get('state')) for review in pr['reviews']['nodes'] if review.get('body')],
                    'threads': [{'path': thread.get('path'), 'resolved': thread.get('isResolved'),
                                 'comments': [note(comment) for comment in thread['comments']['nodes']]} for thread in pr['reviewThreads']['nodes']],
                    'partial': None})
            if not found['pageInfo']['hasNextPage']:
                break
            cursor = found['pageInfo']['endCursor']
        return {'truncated': len(changes) >= args.max, 'changes': changes[:args.max]}

    def git_login(self, cwd=None):
        """git works as whoever it is logged in as, bot or not."""
        return []

    def change_push(self, args):
        return self.git.push(args.worktree)

    def change_prune(self, args):
        return self.git.prune(args.branches)

    # ── run ─────────────────────────────────────────────────────────────
    def run_check(self, args):
        try:
            self.reader.check_halt()
        except self.reader.ReadHalted as error:
            self.halted(error)

    def run_halt(self, args):
        self.halt(args.reason)

    def halt(self, reason):
        try:
            self.reader.halt(reason, 1)
        except self.reader.ReadHalted as error:
            self.halted(error)

    def run_resume(self, args):
        command = [sys.executable, self.reader.__file__, '--resume']
        for flag in ('kind', 'meta'):
            if getattr(args, flag):
                command += ['--' + flag, getattr(args, flag)]
        if args.replacement:
            command += ['--', *args.replacement]
        code = subprocess.run(command).returncode
        if code:
            self.fail(code, '')

    def guard(self, script, *arguments):
        """Run a function of super-board-gh-guard.sh, which stays the quota code."""
        path = Path(self.reader.__file__).with_name('super-board-gh-guard.sh')
        return subprocess.run(['bash', '-c', f'. "$1" && shift && {script}', 'forge', str(path), *arguments],
                              stdout=subprocess.PIPE, text=True)

    def run_guard(self, args):
        if self.board.best_effort:
            return
        code = self.guard('sb_gh_guard_check "$1"', str(args.min)).returncode
        if code:
            self.fail(code, '')

    def run_quota(self, args):
        line = self.guard('sb_gh_guard_summary').stdout.strip()
        return line.replace('[gh-guard]', 'gh-quota-on-exit:', 1)
