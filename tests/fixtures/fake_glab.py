#!/usr/bin/env python3
"""A small GitLab behind glab api. It keeps one project in the JSON file FAKE_GLAB_STATE
and answers in the shapes a real GitLab CE 19.7 gave. Anything it does not know is an
error, never an empty success: a new call must be tried on a real GitLab first.

State: url, me (who is logged in, null: nobody), users {name: {id, bot, level}}, project
{path, default_branch, renamed_from}, labels, issues, changes, faults. A fault is
{match, times, down | status, headers, body, stderr}: match is text in the path or the
query, times how many calls it takes (absent: all)."""
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qsl, unquote

NOW = '2026-12-01T10:00:00.000Z'


# ── what a test puts in ─────────────────────────────────────────────────

def note(number, body, author='ann', **more):
    return {'id': number, 'body': body, 'author': author, 'created_at': NOW, 'updated_at': NOW, 'system': False,
            'resolvable': False, 'resolved': False, 'discussion': f'd{number}', 'position': None, **more}


def issue(number, title='', **more):
    return {'iid': number, 'title': title, 'description': None, 'state': 'opened', 'labels': [], 'assignees': [], 'notes': [], 'events': [], **more}


def change(number, title='', **more):
    return {'iid': number, 'title': title, 'description': None, 'state': 'opened', 'labels': [], 'source_branch': f'b{number}', 'target_branch': 'main',
            'sha': None, 'merge_commit_sha': None, 'squash_commit_sha': None, 'merged_at': None, 'author': 'ann', 'notes': [], 'diff': '', 'files': [], **more}


def world(**more):
    return {'url': 'https://gitlab.example.com', 'me': 'robot', 'labels': [], 'issues': [], 'changes': [], 'faults': [],
            'users': {'ann': {'id': 1, 'bot': False, 'level': 30}, 'robot': {'id': 2, 'bot': True, 'level': 30}},
            'project': {'path': 'group/team/app', 'default_branch': 'main'}, **more}


# ── answers ─────────────────────────────────────────────────────────────

class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def answer(status, body, headers=()):
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    head = ''.join(f'{name}: {value}\r\n' for name, value in dict(headers).items())
    sys.stdout.buffer.write(f'HTTP/1.1 {status} {"OK" if status < 400 else "Error"}\n{head}\r\n{text}'.encode())
    if status >= 400:
        sys.stderr.write(f'glab: {body.get("message") if isinstance(body, dict) else ""} (HTTP {status})\n')
    sys.exit(status >= 400)


def unknown(what):
    sys.exit(f'fake glab: {what} is not known; try it on a real GitLab, then teach the fake')


def item(items, number, what='404 Not found'):
    found = [entry for entry in items if str(entry['iid']) == str(number)]
    if not found:
        raise Refused(404, what)
    return found[0]


class Rest:
    def __init__(self, state, query):
        self.state, self.query = state, dict(parse_qsl(query))

    def take(self, *names):
        """The value of each query parameter; one the fake does not know is an error."""
        extra = set(self.query) - {*names, 'per_page', 'page'}
        if extra:
            unknown(f'parameter {sorted(extra)}')
        return [self.query.get(name) for name in names]

    def page(self, items):
        size, number = int(self.query.get('per_page', 20)), int(self.query.get('page', 1))
        more = len(items) > size * number
        answer(200, items[size * (number - 1):size * number], {'X-Next-Page': number + 1 if more else '', 'X-Total': len(items)})

    def author(self, name):
        return {'id': self.state['users'][name]['id'], 'username': name}

    def link(self, kind, number):
        return f'{self.state["url"]}/{self.state["project"]["path"]}/-/{kind}/{number}'

    def issue(self, found):
        shown = {name: found[name] for name in ('iid', 'title', 'description', 'state', 'labels')}
        return {**shown, 'id': 1000 + found['iid'], 'web_url': self.link('work_items', found['iid']), 'assignees': [self.author(name) for name in found['assignees']]}

    def change(self, found):
        shown = {name: value for name, value in found.items() if name not in ('notes', 'diff', 'files')}
        return {**shown, 'id': 2000 + found['iid'], 'web_url': self.link('merge_requests', found['iid']), 'author': self.author(found['author'])}

    def note(self, found):
        shown = {**found, 'author': self.author(found['author'])}
        shown.pop('discussion')
        return shown if found['position'] else {name: value for name, value in shown.items() if name != 'position'}

    def get(self, path):
        state = self.state
        if path == 'user':
            answer(200, {**self.author(state['me']), 'bot': state['users'][state['me']]['bot']})
        if path == 'users':
            [name] = self.take('username')
            answer(200, [self.author(name)] if name in state['users'] else [])
        found = re.fullmatch(r'projects/([^/]+)(?:/(.*))?', path)
        if not found:
            unknown(path)
        project, name, rest = state['project'], unquote(found[1]), found[2]
        if name.lower() not in (project['path'].lower(), project.get('renamed_from')):
            raise Refused(404, '404 Project Not Found')
        if rest is None:
            answer(200, {'id': 16, 'path_with_namespace': project['path'], 'default_branch': project['default_branch']})
        if rest == 'labels':
            [search] = self.take('search')
            self.page([{'id': number, 'name': label} for number, label in enumerate(state['labels']) if (search or '') in label])
        if member := re.fullmatch(r'members/all/(\d+)', rest):
            level = [user['level'] for user in state['users'].values() if str(user['id']) == member[1]]
            if not level or not level[0]:
                raise Refused(404, '404 Not found')
            answer(200, {'id': int(member[1]), 'access_level': level[0]})
        if rest == 'issues':
            wanted, label, _ = self.take('state', 'labels', 'scope')
            self.page([self.issue(entry) for entry in newest(state['issues']) if wanted in (None, 'all', entry['state']) and (not label or label in entry['labels'])])
        if rest == 'merge_requests':
            wanted, order, _, _ = self.take('state', 'order_by', 'sort', 'scope')
            entries = sorted(newest(state['changes']), key=lambda entry: entry['merged_at'] or '', reverse=True) if order == 'merged_at' else newest(state['changes'])
            self.page([self.change(entry) for entry in entries if wanted in (None, 'all', entry['state'])])
        one = re.fullmatch(r'(issues|merge_requests)/(\d+)(?:/(\w+))?', rest)
        if not one:
            unknown(path)
        kind, number, part = one.groups()
        entry = item(state['issues' if kind == 'issues' else 'changes'], number)
        if part is None:
            answer(200, (self.issue if kind == 'issues' else self.change)(entry))
        if part == 'notes':
            self.take('sort', 'order_by')
            self.page([self.note(found) for found in entry['notes']])
        if part == 'resource_label_events' and kind == 'issues':
            self.page([{'id': number, 'action': action, 'label': label and {'name': label}} for number, action, label in entry['events']])
        if part == 'raw_diffs' and kind == 'merge_requests':
            answer(200, entry['diff'])
        if part == 'discussions' and kind == 'merge_requests':
            groups = {}
            for found in entry['notes']:
                groups.setdefault(found['discussion'], []).append(self.note(found))
            self.page([{'id': name, 'notes': notes} for name, notes in groups.items()])
        unknown(path)


def newest(entries):
    return sorted(entries, key=lambda entry: -entry['iid'])


# ── GraphQL: enough to return exactly the fields that were asked for ────

def tokens(text):
    return re.findall(r'[A-Za-z_]\w*|[{}]|\([^)]*\)', text)


def selection(words):
    """{field: (arguments, selection or None)} of the tokens after an opening brace."""
    fields = {}
    while (word := words.pop(0)) != '}':
        arguments = words.pop(0) if words[0].startswith('(') else ''
        fields[word] = (arguments, selection(words) if words[0] == '{' and words.pop(0) else None)
    return fields


def select(value, fields, variables):
    if fields is None or value is None:
        return value
    if isinstance(value, list):
        return [select(entry, fields, variables) for entry in value]
    done = {}
    for name, (arguments, inner) in fields.items():
        if name not in value:
            raise Refused(200, f"Field '{name}' doesn't exist")
        found = value[name](arguments, variables) if callable(value[name]) else value[name]
        done[name] = select(connection(found, arguments, variables) if inner and 'nodes' in inner else found, inner, variables)
    return done


def number_in(arguments, name, variables):
    found = re.search(rf'\b{name}:(\$?\w+)', arguments)
    return found and int(variables[found[1][1:]] if found[1].startswith('$') else found[1])


def connection(items, arguments, variables):
    last = number_in(arguments, 'last', variables)
    size = number_in(arguments, 'first', variables) or 100
    start = int(variables.get('after') or 0) if 'after:$after' in arguments else 0
    shown = items[-last:] if last else items[start:start + size]
    return {'count': len(items), 'nodes': shown, 'pageInfo': {'hasNextPage': not last and len(items) > start + size, 'endCursor': str(start + size) if shown else None}}


def graphql(state, sent):
    rest = Rest(state, '')
    users = state['users']

    def labels(names):
        return [{'title': name} for name in names]

    def notes(entry):
        return [{'body': found['body'], 'resolvable': found['resolvable'], 'resolved': found['resolved'], 'discussion': {'id': f'gid://gitlab/Discussion/{found["discussion"]}'},
                 'author': {'username': found['author'], 'bot': users[found['author']]['bot']},
                 'position': found['position'] and {'newPath': found['position']['new_path'], 'oldPath': found['position']['old_path']}}
                for found in entry['notes'] if not found['system']]

    def issues(arguments, variables):
        entries = newest(state['issues'])
        if 'state:opened' in arguments:
            entries = [entry for entry in entries if entry['state'] == 'opened']
        if 'or:{labelNames:$labels}' in arguments:
            entries = [entry for entry in state['issues'] if set(entry['labels']) & set(variables['labels'])]
        return [{**entry, 'iid': str(entry['iid']), 'webUrl': rest.link('work_items', entry['iid']), 'labels': labels(entry['labels']),
                 'assignees': [{'username': name} for name in entry['assignees']], 'notes': notes(entry)} for entry in entries]

    def changes(arguments, variables):
        entries = state['changes']
        if 'iids:$iids' in arguments:
            entries = [entry for entry in entries if str(entry['iid']) in variables['iids']]
        elif 'state:merged' in arguments and 'sort:MERGED_AT_DESC' in arguments:
            entries = sorted((entry for entry in entries if entry['state'] == 'merged' and entry['merged_at'] >= variables['since']),
                             key=lambda entry: entry['merged_at'], reverse=True)
        else:
            unknown(arguments)
        return [{'iid': str(entry['iid']), 'title': entry['title'], 'webUrl': rest.link('merge_requests', entry['iid']), 'mergedAt': entry['merged_at'],
                 'author': {'username': entry['author'], 'bot': users[entry['author']]['bot']}, 'notes': notes(entry), 'diffHeadSha': entry['sha'],
                 'diffStats': entry['files'], 'diffStatsSummary': {'fileCount': len(entry['files']), **{
                     side: sum(found[side] for found in entry['files']) for side in ('additions', 'deletions')}}} for entry in entries]

    def bots(arguments, variables):
        return [{'id': f'gid://gitlab/User/{user["id"]}', 'bot': user['bot']} for user in users.values() if f'gid://gitlab/User/{user["id"]}' in variables['ids']]

    words = tokens(sent['query'])
    words = words[words.index('{') + 1:]
    variables = sent['variables']
    here = variables.get('project', '').lower() == state['project']['path'].lower()
    root = {'project': {'issues': issues, 'mergeRequests': changes} if here else None, 'users': bots}
    try:
        answer(200, {'data': select(root, selection(words), variables)})
    except Refused as error:
        answer(200, {'errors': [{'message': error.message, 'extensions': {'code': 'undefinedField'}}]})


def main(argv):
    if argv == ['--version']:
        return print('glab 1.139.0 (fake)')
    path = Path(os.environ['FAKE_GLAB_STATE'])
    state = json.loads(path.read_text(encoding='utf-8'))
    text = sys.stdin.read() if '--input' in argv else ''
    env = {name: value for name, value in os.environ.items() if name.startswith(('GITLAB_', 'GLAB_', 'GL_')) or name.endswith('_TOKEN')}
    with open(os.environ['FAKE_GLAB_LOG'], 'a', encoding='utf-8') as log:
        log.write(json.dumps([*argv, {'stdin': text, 'env': env}]) + '\n')
    if argv[:2] != ['api', '--include']:
        unknown(' '.join(argv))
    rest = argv[2:]
    if rest[1:] not in ([], ['--input', '-', '-H', 'Content-Type: application/json']):
        unknown(' '.join(argv))
    for fault in state['faults']:
        if fault.get('match', '') in rest[0] + text and fault.get('times', 1) > 0:
            if 'times' in fault:
                fault['times'] -= 1
                path.write_text(json.dumps(state), encoding='utf-8')
            if fault.get('down'):
                sys.exit(fault.get('stderr', 'ERROR Get "https://gitlab.example.com": dial tcp: connection refused'))
            answer(fault['status'], fault.get('body', {'message': f'{fault["status"]}'}), fault.get('headers', {}))
    if not state['me']:
        answer(401, {'message': '401 Unauthorized'})
    if rest[0] == 'graphql':
        graphql(state, json.loads(text))
    where, _, query = rest[0].partition('?')
    try:
        Rest(state, query).get(where)
    except Refused as error:
        answer(error.status, {'message': error.message})


if __name__ == '__main__':
    main(sys.argv[1:])
