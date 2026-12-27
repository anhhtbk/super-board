#!/usr/bin/env python3
"""A small GitLab behind glab api. It keeps one project in the JSON file FAKE_GLAB_STATE
and answers in the shapes a real GitLab CE 19.7 gave. Anything it does not know is an
error, never an empty success: a new call must be tried on a real GitLab first.

A change's lines are the places GitLab takes a note at: {path: [[old or null, new or null], ...]}.

State: url, me (who is logged in, null: nobody), glab and version (what they say of themselves),
tokens {value: {user, scopes, expires_at, dead: expired | revoked}} ('' is the login glab keeps; one of
me that lasts, when it is not given), users {name: {id, bot, level, admin, service}}, project
{path, default_branch, renamed_from, protected [rules], and any setting GitLab shows}, labels, boards, issues, changes, branches [names], faults. A fault is
{match, writes, times, after, set, down | status, headers, body, stderr}: match is text in
"METHOD path data", writes takes only writes, times how many calls it takes (absent: all).
after: GitLab does the call first, then the fault strikes. set: what another agent does to
an issue or change at that moment, {issue: number, field: value}; run: a command it runs then. Alone, the call is still answered."""
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qsl, unquote

NOW = '2026-12-01T10:00:00.000Z'


# ── what a test puts in ─────────────────────────────────────────────────

def note(number, body, author='ann', **more):
    return {'id': number, 'body': body, 'author': author, 'created_at': NOW, 'updated_at': NOW, 'system': False,
            'resolvable': False, 'resolved': False, 'discussion': f'd{number}', 'position': None, 'edited_by': None, **more}


def issue(number, title='', **more):
    return {'iid': number, 'title': title, 'description': None, 'state': 'opened', 'labels': [], 'assignees': [], 'notes': [], 'events': [], **more}


def rule(name, merge=40, push=40):
    """A protected-branch rule. merge and push: one level, or the entries GitLab would list."""
    def entries(given):
        return given if isinstance(given, list) else [{'access_level': given, 'deploy_key_id': None}]
    return {'name': name, 'merge_access_levels': entries(merge), 'push_access_levels': entries(push)}


def change(number, title='', **more):
    """status: its detailed_merge_status, or a list of them, one per look, the last for good.
    behind: the checks that fail behind open threads. pipeline: its status. pressed: who approved.
    closes: what closes_issues lists, as numbers. source: the project its branch is in, when a fork. While threads are open and the project wants
    them resolved, that is the status."""
    return {'iid': number, 'title': title, 'description': None, 'state': 'opened', 'labels': [], 'source_branch': f'b{number}', 'target_branch': 'main',
            'sha': None, 'draft': False, 'merge_commit_sha': None, 'squash_commit_sha': None, 'merged_at': None, 'author': 'ann', 'notes': [], 'diff': '', 'files': [], 'lines': {},
            'status': 'mergeable', 'behind': [], 'pipeline': None, 'pressed': [], 'closes': [], **more}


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
        shown = {name: value for name, value in found.items() if name not in ('notes', 'diff', 'files', 'lines', 'status', 'behind', 'pipeline', 'pressed', 'closes', 'source')}
        shown['project_id'], shown['source_project_id'] = 16, found.get('source', 16)
        return {**shown, 'id': 2000 + found['iid'], 'web_url': self.link('merge_requests', found['iid']), 'author': self.author(found['author'])}

    def note(self, found):
        shown = {**found, 'author': self.author(found['author'])}
        shown.pop('discussion')
        shown.pop('edited_by')
        return shown if found['position'] else {name: value for name, value in shown.items() if name != 'position'}

    def open_threads(self, entry):
        return self.state['project'].get('only_allow_merge_if_all_discussions_are_resolved') and any(
            found['resolvable'] and not found['resolved'] for found in entry['notes'])

    def merge_status(self, entry, look=False):
        if entry['state'] != 'opened':
            return 'not_open'
        if self.open_threads(entry):
            return 'discussions_not_resolved'
        if isinstance(entry['status'], str):
            return entry['status']
        return entry['status'].pop(0) if look and len(entry['status']) > 1 else entry['status'][0]

    def can_merge(self, entry):
        """GitLab lets whoever may push merge too, and of several rules the most open one counts."""
        rules = [rule for rule in self.state['project'].get('protected', []) if re.fullmatch(rule['name'].replace('*', '.*'), entry['target_branch'])]
        levels = [given['access_level'] for rule in rules for given in rule['merge_access_levels'] + rule['push_access_levels'] if given['access_level'] and not given['deploy_key_id']]
        return self.state['users'][self.state['me']]['level'] >= (min(levels, default=99) if rules else 30)

    def one_change(self, entry):
        """GET of a single change says more than the list does."""
        return {**self.change(entry), 'user': {'can_merge': self.can_merge(entry)}, 'detailed_merge_status': self.merge_status(entry, look=True),
                'head_pipeline': entry['pipeline'] and {'status': entry['pipeline']}}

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

    def account(self, name):
        return {'id': self.state['users'][name]['id'], 'username': name, 'name': 'super-board', 'external': True}

    def token(self, value):
        found = self.state['tokens'][value]
        return {'id': 7, 'name': 'super-board', 'scopes': found['scopes'], 'expires_at': found['expires_at'], 'active': True, 'revoked': False}

    def issue_token(self, user, expires_at):
        """A year is the most GitLab gives, and without a date a renewed token lasts one week."""
        if not expires_at or date.fromisoformat(expires_at) > date.today() + timedelta(days=366):
            unknown(f'a token until {expires_at}')
        value = f'glpat-made-{len(self.state["tokens"])}'
        self.state['tokens'][value] = {'user': user, 'scopes': ['api'], 'expires_at': expires_at}
        return {**self.token(value), 'token': value}

    def write(self, method, path, sent):
        state = self.state
        if (method, path) == ('POST', 'personal_access_tokens/self/rotate'):
            if set(sent) != {'expires_at'}:
                unknown(f'a rotation with {sorted(sent)}')
            state['tokens'][state['used']]['dead'] = 'revoked'
            answer(200, self.issue_token(state['me'], sent['expires_at']))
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

        if rest.startswith(('service_accounts', 'members')):
            if state['users'][state['me']]['level'] < 40 and not state['users'][state['me']].get('admin'):
                raise Refused(403, '403 Forbidden')
            people = {str(user['id']): name for name, user in state['users'].items()}
        if (method, rest) == ('POST', 'service_accounts'):
            _, username = take('name', 'username')
            if username in state['users']:
                raise Refused(400, {'username': ['has already been taken']})
            state['users'][username] = {'id': 100 + len(people), 'bot': True, 'level': 0, 'service': True}
            answer(201, self.account(username))
        if method == 'POST' and (found := re.fullmatch(r'service_accounts/(\d+)/personal_access_tokens', rest)):
            _, scopes, ends = take('name', 'scopes', 'expires_at')
            if scopes != ['api']:
                unknown(f'a token for {scopes}')
            answer(201, self.issue_token(people[found[1]], ends))
        if (method, rest) == ('POST', 'members'):
            user, level = take('user_id', 'access_level')
            if state['users'][people[str(user)]]['level']:
                raise Refused(409, 'Member already exists')
            state['users'][people[str(user)]]['level'] = level
            answer(201, {'id': user, 'access_level': level})
        if method == 'PUT' and (found := re.fullmatch(r'members/(\d+)', rest)):
            [level] = take('access_level')
            state['users'][people[found[1]]]['level'] = level
            answer(200, {'id': int(found[1]), 'access_level': level})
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
        if method == 'PUT' and (found := re.fullmatch(r'merge_requests/(\d+)/merge', rest)):
            entry = item(state['changes'], found[1])
            sha, squash, _, auto, _ = take('sha', 'squash', 'should_remove_source_branch', 'auto_merge', 'squash_commit_message')
            if not squash or auto is not False:
                unknown(f'a merge with {sent}')
            if not self.can_merge(entry):
                raise Refused(401, '401 Unauthorized')
            if self.merge_status(entry) != 'mergeable':
                raise Refused(405, '405 Method Not Allowed')
            if sha != entry['sha']:
                raise Refused(409, 'SHA does not match HEAD of source branch: ' + entry['sha'])
            never = state['project'].get('squash_option') == 'never'
            entry.update(state='merged', merged_at=NOW, merge_commit_sha='d' * 40, squash_commit_sha=None if never else 'c' * 40)
            answer(200, {**self.one_change(entry), 'squash': True})  # it says squash: true even when it did not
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
            me = state['users'][state['me']]
            answer(200, {**self.author(state['me']), 'bot': me['bot'], **({'is_admin': True} if me.get('admin') else {})})
        if path == 'version':
            answer(200, {'version': state.get('version', '19.7.0'), 'revision': '0'})
        if path == 'personal_access_tokens/self':
            answer(200, self.token(state['used']))
        if path == 'users':
            [name] = self.take('username')
            answer(200, [self.author(name)] if name in state['users'] else [])
        project, (_, rest) = state['project'], self.inside(path)
        if rest is None:
            answer(200, {'id': 16, 'path_with_namespace': project['path'], 'default_branch': project['default_branch'], 'squash_option': 'default_off', 'merge_method': 'merge',
                         **{name: value for name, value in project.items() if name not in ('path', 'protected', 'renamed_from')}})
        if rest == 'service_accounts':
            if state['users'][state['me']]['level'] < 40 and not state['users'][state['me']].get('admin'):
                raise Refused(403, '403 Forbidden')
            self.page([self.account(name) for name, user in state['users'].items() if user.get('service')])
        if rest == 'protected_branches':
            self.page([{'id': number, **rule} for number, rule in enumerate(project.get('protected', []), 1)])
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
            answer(200, (self.issue if kind == 'issues' else self.one_change)(entry))
        if part == 'closes_issues' and kind == 'merge_requests':
            self.page([{'id': 1000 + iid, 'iid': iid, 'project_id': 16} if isinstance(iid, int) else iid for iid in entry['closes']])
        if part == 'approvals' and kind == 'merge_requests':
            answer(200, {'approved_by': [{'user': self.author(name)} for name in entry['pressed']]})
        if part == 'notes':
            self.take('sort', 'order_by')
            self.page([self.note(found) for found in entry['notes']])
        if part == 'resource_label_events' and kind == 'issues':
            self.page([{'id': number, 'action': action, 'label': label and {'name': label}} for number, action, label in entry['events']])
        if part == 'raw_diffs' and kind == 'merge_requests':
            answer(200, entry['diff'])
        if part == 'discussions':
            groups = {}
            for found in entry['notes']:
                groups.setdefault(found['discussion'], []).append(self.note(found))
            self.page([{'id': name, 'notes': notes} for name, notes in groups.items()])
        unknown(path)


def newest(entries):
    return sorted(entries, key=lambda entry: -entry['iid'])


# ── GraphQL: enough to return exactly the fields that were asked for ────

def tokens(text):
    return re.findall(r'[A-Za-z_]\w*(?::[A-Za-z_]\w*)?|[{}]|\([^)]*\)', text)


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
    for shown, (arguments, inner) in fields.items():
        name = shown.rpartition(':')[2]
        if name not in value:
            raise Refused(200, f"Field '{name}' doesn't exist")
        found = value[name](arguments, variables) if callable(value[name]) else value[name]
        done[shown.partition(':')[0]] = select(connection(found, arguments, variables) if inner and 'nodes' in inner else found, inner, variables)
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

    def one_note(arguments, variables):
        number = int(re.search(r'gid://gitlab/Note/(\d+)', arguments)[1])
        found = next((found for entry in state['issues'] + state['changes'] for found in entry['notes'] if found['id'] == number), None)
        return found and {'id': f'gid://gitlab/Note/{number}', 'lastEditedBy': found['edited_by'] and {'username': found['edited_by']}}

    def one_change(arguments, variables):
        if arguments != '(iid:$iid)':
            unknown(arguments)
        entry = item(state['changes'], variables['iid'])
        states = {name: 'SUCCESS' for name in ('NOT_OPEN', 'DRAFT_STATUS', 'CI_MUST_PASS', 'CONFLICT', 'NEED_REBASE')}
        states.update({name: 'FAILED' for name in entry['behind']}, DISCUSSIONS_NOT_RESOLVED='FAILED' if rest.open_threads(entry) else 'SUCCESS')
        return {'mergeabilityChecks': [{'identifier': name, 'status': value} for name, value in states.items()]}

    if sent['query'].startswith('mutation'):
        assign(state, sent)
    words = tokens(sent['query'])
    words = words[words.index('{') + 1:]
    variables = sent['variables']
    here = variables.get('project', '').lower() == state['project']['path'].lower()
    root = {'project': {'issues': issues, 'mergeRequests': changes, 'mergeRequest': one_change} if here else None, 'users': bots, 'note': one_note}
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
    if state['tokens'][state['used']].get('dead') == 'expired':
        answer(401, {'error': 'invalid_token', 'error_description': 'Token is expired. You can either do re-authorization or token refresh.'})
    if 'api' not in state['tokens'][state['used']]['scopes'] and not where.startswith(('user', 'personal_access_tokens/self')):
        answer(403, {'error': 'insufficient_scope', 'error_description': 'The request requires higher privileges than provided by the access token.', 'scope': 'api'})
    if where == 'graphql':
        graphql(state, json.loads(text))
    path, _, query = where.partition('?')
    try:
        Rest(state, query).get(path) if method == 'GET' else Rest(state, query).write(method, path, json.loads(text))
    except Refused as error:
        answer(error.status, {'message': error.message})


def log_in(state):
    """Who asks: the token in the environment, else the login glab keeps."""
    given = os.environ.get('GITLAB_TOKEN', '')
    if 'tokens' not in state:  # this test is not about tokens: any one will do
        return {**state, 'used': '', 'tokens': {'': {'user': state['me'], 'scopes': ['api'], 'expires_at': '2099-01-01'}}}
    found = state['tokens'].get(given)
    return {**state, 'used': given, 'me': found['user'] if found and found.get('dead') != 'revoked' else None}


def save(path, state, kept):
    """What the call changed, without who made it."""
    path.write_text(json.dumps({name: value for name, value in {**state, **kept}.items() if name in kept or name not in ('used', 'tokens')}), encoding='utf-8')


def strike(fault, state):
    if 'set' in fault:
        kind = 'issue' if 'issue' in fault['set'] else 'change'
        item(state[f'{kind}s'], fault['set'][kind]).update({name: value for name, value in fault['set'].items() if name != kind})
    if 'run' in fault:
        subprocess.run(fault['run'], check=True)
    if fault.get('down'):
        return None
    if 'status' in fault:
        raise Answer(fault['status'], fault.get('body', {'message': f'{fault["status"]}'}), fault.get('headers', {}))
    return True


def main(argv):
    if argv == ['--version']:
        world_file = Path(os.environ.get('FAKE_GLAB_STATE', ''))
        return print('glab ' + ((json.loads(world_file.read_text(encoding='utf-8')) if world_file.is_file() else {}).get('glab') or '1.139.0') + ' (fake)')
    path = Path(os.environ['FAKE_GLAB_STATE'])
    given = json.loads(path.read_text(encoding='utf-8'))
    state, kept = log_in(given), {name: given[name] for name in ('me', 'tokens') if name in given}
    text = sys.stdin.read() if '--input' in argv else ''
    env = {name: value for name, value in os.environ.items() if name.startswith(('GITLAB_', 'GLAB_', 'GL_')) or name == 'OAUTH_TOKEN'}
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
                save(path, state, kept)
                sys.exit(fault.get('stderr', lost))
        except Answer as struck:
            reply = struck
        break
    if not reply:
        try:
            serve(state, method, rest[0], text)
        except Answer as done:
            reply = done
    save(path, state, kept)
    show(*reply.parts)


if __name__ == '__main__':
    main(sys.argv[1:])
