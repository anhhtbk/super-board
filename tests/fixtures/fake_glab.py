#!/usr/bin/env python3
"""A small GitLab behind glab api. It keeps one project in the JSON file FAKE_GLAB_STATE
and answers in the shapes a real GitLab CE 19.7 gave. Anything it does not know is an
error, never an empty success: a new call must be tried on a real GitLab first.

A change's lines are the places GitLab takes a note at: {path: [[old or null, new or null], ...]}.

State: url, me (who is logged in, null: nobody), users {name: {id, bot, level}}, project
{path, default_branch, renamed_from}, labels, boards, issues, changes, branches [names], faults. A fault is
{match, writes, times, after, set, down | status, headers, body, stderr}: match is text in
"METHOD path data", writes takes only writes, times how many calls it takes (absent: all).
after: GitLab does the call first, then the fault strikes. set: what another agent does to
an issue at that moment, {issue: number, field: value}; alone, the call is still answered."""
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
            'sha': None, 'draft': False, 'merge_commit_sha': None, 'squash_commit_sha': None, 'merged_at': None, 'author': 'ann', 'notes': [], 'diff': '', 'files': [], 'lines': {}, **more}


def world(**more):
    return {'url': 'https://gitlab.example.com', 'me': 'robot', 'labels': [], 'boards': [], 'issues': [], 'changes': [], 'branches': [], 'faults': [],
            'users': {'ann': {'id': 1, 'bot': False, 'level': 30}, 'robot': {'id': 2, 'bot': True, 'level': 30}},
            'project': {'path': 'group/team/app', 'default_branch': 'main'}, **more}


# ── answers ─────────────────────────────────────────────────────────────

class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


class Answer(Exception):
    def __init__(self, status, body, headers=()):
        super().__init__(status)
        self.parts = status, body, headers


def answer(status, body, headers=()):
    raise Answer(status, body, headers)


def show(status, body, headers):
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
        shown = {name: value for name, value in found.items() if name not in ('notes', 'diff', 'files', 'lines')}
        return {**shown, 'id': 2000 + found['iid'], 'web_url': self.link('merge_requests', found['iid']), 'author': self.author(found['author'])}

    def note(self, found):
        shown = {**found, 'author': self.author(found['author'])}
        shown.pop('discussion')
        return shown if found['position'] else {name: value for name, value in shown.items() if name != 'position'}

    def version(self, entry):
        """The newest diff of a change. Its own file list can hold no lines at all, as GitLab's can."""
        return {'id': 70 + entry['iid'], 'head_commit_sha': entry['sha'], 'base_commit_sha': 'e' * 40, 'start_commit_sha': 'f' * 40}

    def board(self, found):
        return {'id': found['id'], 'name': found['name'], 'lists': [{'id': number, 'label': {'name': name}} for number, name in enumerate(found['lists'])]}

    def inside(self, path):
        """What follows projects/:id/ in the path."""
        found = re.fullmatch(r'projects/([^/]+)(?:/(.*))?', path)
        if not found:
            unknown(path)
        project, name = self.state['project'], unquote(found[1])
        if name.lower() not in (project['path'].lower(), project.get('renamed_from')):
            raise Refused(404, '404 Project Not Found')
        return name, found[2]

    def write(self, method, path, sent):
        state = self.state
        name, rest = self.inside(path)
        if name == state['project'].get('renamed_from'):
            raise Refused(405, 'Non GET methods are not allowed for moved projects')

        def take(*names):
            if extra := set(sent) - set(names):
                unknown(f'{method} {path} with {sorted(extra)}')
            for text in (sent.get('description'), sent.get('body')):
                if re.search(r'^/\w', text or '', re.M):
                    unknown(f'the quick action in {text!r}')
            if 'title' in sent and not sent['title'].strip():
                raise Refused(400, {'title': ["can't be blank"]})
            return [sent.get(name) for name in names]

        def relabel(entry, add, remove):
            number = max([event[0] for found in state['issues'] for event in found['events']], default=0)
            for action, given in (('add', add), ('remove', remove)):
                for label in filter(None, (given or '').split(',')):
                    if (label in entry['labels']) == (action == 'add'):
                        continue
                    number += 1
                    entry['events'].append([number, action, label])
                    if action == 'add':
                        entry['labels'].append(label)
                        state['labels'] += [label] * (label not in state['labels'])  # GitLab creates it
                    else:
                        entry['labels'].remove(label)

        if (method, rest) == ('POST', 'labels'):
            label, color = take('name', 'color')
            if not re.fullmatch('#[0-9A-Fa-f]{6}', color):
                raise Refused(400, {'color': ['must be a valid color code']})
            if label in state['labels']:
                raise Refused(409, 'Label already exists')
            state['labels'].append(label)
            answer(201, {'id': len(state['labels']) - 1, 'name': label})
        if (method, rest) == ('POST', 'boards'):
            [title] = take('name')
            state['boards'].append({'id': len(state['boards']) + 1, 'name': title, 'lists': []})
            answer(201, self.board(state['boards'][-1]))
        if method == 'POST' and (found := re.fullmatch(r'boards/(\d+)/lists', rest)):
            [label] = take('label_id')
            [board] = [board for board in state['boards'] if board['id'] == int(found[1])]
            if state['labels'][label] in board['lists']:
                raise Refused(400, {'error': 'Label has already been taken'})
            board['lists'].append(state['labels'][label])
            answer(201, {'id': len(board['lists']), 'label': {'name': state['labels'][label]}})
        if (method, rest) == ('POST', 'issues'):
            title, text, labels = take('title', 'description', 'labels')
            entry = issue(max([found['iid'] for found in state['issues']], default=0) + 1, title, description=text)
            state['issues'].append(entry)
            relabel(entry, labels, '')
            answer(201, self.issue(entry))
        if method == 'PUT' and (found := re.fullmatch(r'issues/(\d+)', rest)):
            entry = item(state['issues'], found[1])
            title, text, add, remove, event = take('title', 'description', 'add_labels', 'remove_labels', 'state_event')
            entry.update({name: value for name, value in (('title', title), ('description', text)) if value is not None})
            relabel(entry, add, remove)
            if event:
                entry['state'] = {'close': 'closed'}[event]
            answer(200, self.issue(entry))
        if (method, rest) == ('POST', 'merge_requests'):
            title, text, labels, head, base = take('title', 'description', 'labels', 'source_branch', 'target_branch')
            if head not in state['branches']:
                raise Refused(400, {'source_branch': ['does not exist']})
            if any((entry['source_branch'], entry['state']) == (head, 'opened') for entry in state['changes']):
                raise Refused(409, ['Another open merge request already exists for this source branch'])
            entry = change(max([found['iid'] for found in state['changes']], default=0) + 1, title, description=text, source_branch=head,
                           target_branch=base, author=state['me'], draft=title.startswith('Draft: '), labels=[label for label in labels.split(',') if label])
            state['changes'].append(entry)
            answer(201, self.change(entry))
        if method == 'PUT' and (found := re.fullmatch(r'merge_requests/(\d+)', rest)):
            entry = item(state['changes'], found[1])
            title, text = take('title', 'description')
            entry.update({name: value for name, value in (('title', title), ('description', text)) if value is not None})
            entry['draft'] = bool(re.match(r'draft:|\[draft\]|\(draft\)', entry['title'], re.I))
            answer(200, self.change(entry))
        if method == 'POST' and (found := re.fullmatch(r'merge_requests/(\d+)/discussions', rest)):
            entry = item(state['changes'], found[1])
            text, place = take('body', 'position')
            version = self.version(entry)
            if any(place[f'{name}_sha'] != version[f'{name}_commit_sha'] for name in ('base', 'start', 'head')):
                unknown(f'a note on {place}')
            if place['position_type'] == 'text' and [place.get('old_line'), place.get('new_line')] not in entry['lines'].get(place['new_path'], []):
                raise Refused(400, 'Note {:line_code=>["can\'t be blank", "must be a valid line code"]}')
            made = note(max([old['id'] for old in entry['notes']], default=0) + 1, text, state['me'], resolvable=True,
                        position={'old_line': None, 'new_line': None, 'line_range': None, **place})
            entry['notes'].append(made)
            answer(201, {'id': made['discussion'], 'notes': [self.note(made)]})
        if method == 'PUT' and (found := re.fullmatch(r'merge_requests/(\d+)/discussions/([^/]+)', rest)):
            [resolved] = take('resolved')
            notes = [old for old in item(state['changes'], found[1])['notes'] if old['discussion'] == unquote(found[2])]
            if not notes:
                raise Refused(404, '404 Discussion Not Found')
            if not notes[0]['resolvable']:
                raise Refused(403, '403 Forbidden')
            for old in notes:
                old['resolved'] = resolved
            answer(200, {'id': found[2], 'notes': [self.note(old) for old in notes]})
        if found := re.fullmatch(r'(issues|merge_requests)/(\d+)/notes(?:/(\d+))?', rest):
            entry = item(state['issues' if found[1] == 'issues' else 'changes'], found[2])
            [text] = take('body')
            if (method, found[3]) == ('POST', None):
                made = note(max([old['id'] for old in entry['notes']], default=0) + 1, text, state['me'])
                entry['notes'].append(made)
                answer(201, self.note(made))
            if method == 'PUT' and found[3]:
                for old in entry['notes']:
                    if old['id'] == int(found[3]):
                        old['body'] = text
                        answer(200, self.note(old))
                raise Refused(404, '404 Not found')
        unknown(f'{method} {path}')

    def get(self, path):
        state = self.state
        if path == 'user':
            answer(200, {**self.author(state['me']), 'bot': state['users'][state['me']]['bot']})
        if path == 'users':
            [name] = self.take('username')
            answer(200, [self.author(name)] if name in state['users'] else [])
        project, (_, rest) = state['project'], self.inside(path)
        if rest is None:
            answer(200, {'id': 16, 'path_with_namespace': project['path'], 'default_branch': project['default_branch']})
        if rest == 'labels':
            [search] = self.take('search')
            self.page([{'id': number, 'name': label} for number, label in enumerate(state['labels']) if (search or '') in label])
        if rest == 'boards':
            self.page([self.board(board) for board in state['boards']])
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
        if found := re.fullmatch(r'merge_requests/(\d+)/versions(?:/(\d+))?', rest):
            entry = item(state['changes'], found[1])
            version = self.version(entry)
            if not found[2]:
                self.page([version] if entry['sha'] else [])
            names = re.findall(r'^diff --git "?a/(.*?)"? "?b/(.*?)"?$', entry['diff'], re.M)
            names = [[re.sub(r'((?:\\\d{3})+)', lambda run: bytes(int(byte, 8) for byte in run[1].split('\\')[1:]).decode(), name) for name in pair] for pair in names]
            answer(200, {**version, 'diffs': [{'old_path': old, 'new_path': new, 'diff': ''} for old, new in names]})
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

    if sent['query'].startswith('mutation'):
        assign(state, sent)
    words = tokens(sent['query'])
    words = words[words.index('{') + 1:]
    variables = sent['variables']
    here = variables.get('project', '').lower() == state['project']['path'].lower()
    root = {'project': {'issues': issues, 'mergeRequests': changes} if here else None, 'users': bots}
    try:
        answer(200, {'data': select(root, selection(words), variables)})
    except Refused as error:
        answer(200, {'errors': [{'message': error.message, 'extensions': {'code': 'undefinedField'}}]})


def assign(state, sent):
    """One assignee per issue, as on GitLab CE: a second APPEND is accepted and does nothing."""
    if 'issueSetAssignees(input:{projectPath:$project,iid:$iid,assigneeUsernames:$names,operationMode:$mode}){errors}' not in sent['query']:
        unknown(sent['query'])
    given = sent['variables']
    found = [entry for entry in state['issues'] if str(entry['iid']) == given['iid'] and given['project'].lower() == state['project']['path'].lower()]
    if not found:
        answer(200, {'data': {'issueSetAssignees': None}, 'errors': [{'message': "The resource that you are attempting to access does not exist or you don't have permission to perform this action"}]})
    people = [name for name in state['users'] if name.lower() in [wanted.lower() for wanted in given['names']]]
    if given['mode'] == 'APPEND':
        found[0]['assignees'] = found[0]['assignees'] or people[:1]
    elif given['mode'] == 'REMOVE':
        found[0]['assignees'] = [name for name in found[0]['assignees'] if name not in people]
    else:
        unknown(given['mode'])
    answer(200, {'data': {'issueSetAssignees': {'errors': []}}})


def serve(state, method, where, text):
    if not state['me']:
        answer(401, {'message': '401 Unauthorized'})
    if where == 'graphql':
        graphql(state, json.loads(text))
    path, _, query = where.partition('?')
    try:
        Rest(state, query).get(path) if method == 'GET' else Rest(state, query).write(method, path, json.loads(text))
    except Refused as error:
        answer(error.status, {'message': error.message})


def strike(fault, state):
    if 'set' in fault:
        item(state['issues'], fault['set']['issue']).update({name: value for name, value in fault['set'].items() if name != 'issue'})
    if fault.get('down'):
        return None
    if 'status' in fault:
        raise Answer(fault['status'], fault.get('body', {'message': f'{fault["status"]}'}), fault.get('headers', {}))
    return True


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
    method, rest = (argv[3], argv[4:]) if argv[2] == '-X' else ('GET', argv[2:])
    if rest[1:] not in ([], ['--input', '-', '-H', 'Content-Type: application/json']):
        unknown(' '.join(argv))
    writes = method != 'GET' or text.startswith('{"query": "mutation')
    lost = 'ERROR Get "https://gitlab.example.com": dial tcp: connection refused'
    reply = None
    for fault in [*state['faults']]:
        if fault.get('match', '') not in f'{method} {rest[0]} {text}' or fault.get('writes') and not writes or fault.get('times', 1) <= 0:
            continue
        if 'times' in fault:
            fault['times'] -= 1
        try:
            if fault.get('after'):
                try:
                    serve(state, method, rest[0], text)
                except Answer as done:
                    reply = done
            if strike(fault, state) is None:
                path.write_text(json.dumps(state), encoding='utf-8')
                sys.exit(fault.get('stderr', lost))
        except Answer as struck:
            reply = struck
        break
    if not reply:
        try:
            serve(state, method, rest[0], text)
        except Answer as done:
            reply = done
    path.write_text(json.dumps(state), encoding='utf-8')
    show(*reply.parts)


if __name__ == '__main__':
    main(sys.argv[1:])
