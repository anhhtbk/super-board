#!/usr/bin/env python3
"""One owner per issue, and per merge target, across machines. The lock is a branch on the board's
own remote, refs/heads/sb-lock/v1/<name>, and only git's compare-and-swap moves it: every push names
the OID it replaces. Plan: docs/gitlab-forge/distributed-plan.md.

    locks = adapter.locks()
    handle = locks.acquire(locks.issue(101), run_id=..., stage='build', owner_pid=...)
    with locks.owned(handle) as claim:    # still ours, checked on the remote; then one write
        ...
    locks.release(handle)

A handle is the path of a journal, shared by all worktrees of this clone. It says what was meant
before each push, so a lost answer is settled by reading. One supervisor per claim renews it:
super-board-forge-lock.py supervise <handle>, started by acquire, never by hand.

What did not succeed raises ForgeError; data['state'] says why: BUSY (11) somebody has it · LOST (79)
it is no longer ours · UNKNOWN (79) nobody can tell, so stop writing · DENIED (69) the remote refuses
this login · INVALID (66) a wrong argument, config or journal. Nothing here takes over a lock by its age.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import ctypes
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
import uuid

PREFIX = 'refs/heads/sb-lock/v1/'
UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
OID = r'[0-9a-f]{40}'
NAME = rf'issue-[1-9][0-9]{{0,17}}|merge-[0-9a-f]{{64}}|probe-{UUID}'
EMPTY_TREE = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'
MOST = 4096  # bytes of a payload
TRIES = 5
LATE = 120  # seconds after which a create that never showed up will not
STAGES = ('build', 'qa', 'review', 'merge', 'recovery', 'probe')
CODES = {'BUSY': 11, 'LOST': 79, 'UNKNOWN': 79, 'DENIED': 69, 'INVALID': 66}
CLOSED = ('RELEASED', 'LOST')
UNREAD = object()

# Somebody else was faster, or the server was busy with this ref: look again.
RACE = re.compile(r'stale info|cannot lock ref|failed to (?:update|lock)|already exists|incorrect old value|fetch first', re.I)
DENIED = re.compile(r'not allowed|\bden(?:y|ied)\b|prohibited|forbidden', re.I)


class Trouble(Exception):
    """Git, or what it returned, was no usable answer. The text is safe to show."""


# ── names ───────────────────────────────────────────────────────────────

class Key:
    """Which lock. The only thing that can name a ref, and it is checked again each time it does."""

    def __init__(self, kind, ident, target=None):
        for name, value in (('kind', kind), ('ident', ident), ('target', target)):
            object.__setattr__(self, name, value)
        self.name

    def __setattr__(self, name, value):
        raise AttributeError('a key does not change')

    @property
    def name(self):
        name = f'{self.kind}-{self.ident}'
        if not re.fullmatch(NAME, name):
            raise ValueError(f'{name!r} is not a lock')
        return name

    @property
    def ref(self):
        return PREFIX + self.name

    @classmethod
    def named(cls, name):
        kind, _, ident = name.partition('-')
        return cls(kind, ident)


def digest(target):
    return hashlib.sha256(f'refs/heads/{target}'.encode()).hexdigest()


# ── what a lock says ────────────────────────────────────────────────────

def number(value):
    return type(value) is int and 0 < value < 10 ** 18


def text(pattern):
    return lambda value: isinstance(value, str) and bool(re.fullmatch(pattern, value))


def moment(value):
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


SAYS = {'v': lambda value: type(value) is int and value == 1, 'kind': text('issue|merge|probe'), 'project_id': number, 'worker_id': text(UUID),
        'run_id': text(UUID), 'claim_id': text(UUID), 'bot_id': number, 'stage': lambda value: value in STAGES,
        'seq': lambda value: type(value) is int and 0 <= value < 10 ** 18, 'created_at': moment, 'heartbeat_at': moment}
ISSUE = {**SAYS, 'iid': number}
MERGE = {**ISSUE, 'target': lambda value: isinstance(value, str) and value.isprintable(), 'mr_iid': number, 'reviewed_head': text(OID), 'issue_claim_id': text(UUID)}


def check(claim, key, project_id):
    """A claim that says exactly what one of this kind must, about this lock of this project."""
    rules = {'issue': ISSUE, 'merge': MERGE, 'probe': SAYS}[key.kind]
    if not isinstance(claim, dict) or set(claim) != set(rules):
        raise Trouble('it does not have the fields of a claim')
    wrong = [name for name, good in rules.items() if not good(claim[name])]
    if wrong:
        raise Trouble(f'its {", ".join(wrong)} cannot be right')
    names = {'issue': lambda: str(claim['iid']), 'merge': lambda: digest(claim['target']), 'probe': lambda: key.ident}[key.kind]
    try:
        same = names() == key.ident
    except UnicodeError:
        same = False
    if claim['kind'] != key.kind or claim['project_id'] != project_id or not same:
        raise Trouble('it is a claim of something else')
    return claim


def strict(words):
    """JSON in which no name comes twice."""
    def pairs(found):
        if len({name for name, _ in found}) != len(found):
            raise ValueError('a name comes twice')
        return dict(found)
    return json.loads(words, object_pairs_hook=pairs)


# ── git ─────────────────────────────────────────────────────────────────

def redact(words, secrets=()):
    """What a remote said, fit for a log: no login, no control characters, not endless."""
    for secret in secrets:
        words = words.replace(secret, '***') if secret else words
    words = re.sub(r'(?i)((?:authorization|(?:private|job|deploy)-token|cookie)\s*[:=]).*', r'\1 ***', words)
    words = re.sub(r'://[^/\s]*@', '://***@', words)
    words = re.sub(r'(?i)((?:token|password|secret)=)[^&\s]+', r'\1***', words)
    words = re.sub(r'\bgl[a-z]{1,8}-[\w.-]{8,}', '***', words)
    words = re.sub(r'[\x00-\x1f\x7f-\x9f]+', ' ', words).strip()
    return words[:500]


class Remote:
    """Every git command of the locks. Works in the clone's own git folder, so no worktree matters."""
    # Whatever the user set up for pushes of their own must not add a ref, a hook, an option or a prompt.
    PLAIN = [part for setting in ('core.hooksPath=/dev/null', 'push.followTags=false', 'push.gpgSign=false', 'push.recurseSubmodules=no',
                                  'push.pushOption=', 'remote.origin.mirror=false', 'core.askPass=', 'gc.auto=0', 'maintenance.auto=false',
                                  'i18n.commitEncoding=UTF-8') for part in ('-c', setting)]
    DROP = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_NAMESPACE', 'GIT_ASKPASS', 'SSH_ASKPASS', 'GIT_CURL_VERBOSE')

    def __init__(self, cwd, who, login=(), secrets=tuple, pace=1.0, timeout=30):
        self.cwd, self.who, self.login, self.secrets, self.pace, self.timeout = cwd, who, list(login), secrets, pace, timeout

    def run(self, *args, data=b'', env=None):
        """(exit code, stdout, stderr) in bytes. A command that takes too long is ended with its children."""
        base = {name: value for name, value in os.environ.items() if name not in self.DROP and not name.startswith('GIT_TRACE')}
        process = subprocess.Popen(['git', *self.login, *self.PLAIN, *args], cwd=self.cwd, env={**base, 'LC_ALL': 'C', 'GIT_TERMINAL_PROMPT': '0', **(env or {})},
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        with process:
            try:
                out, err = process.communicate(data, timeout=self.timeout)
            except BaseException as error:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if isinstance(error, subprocess.TimeoutExpired):
                    raise Trouble(f'git {args[0]}: no answer within {self.timeout} s') from None
                raise
        return process.returncode, out, err

    def said(self, code, out, err):
        return redact((err.strip() or out.strip()).decode('utf-8', 'replace'), self.secrets()) or f'git exited {code}'

    def must(self, *args, **options):
        code, out, err = self.run(*args, **options)
        if code:
            raise Trouble(self.said(code, out, err))
        return out

    def rows(self, pattern):
        """{ref: OID} from the remote. Only a complete, well-formed answer counts."""
        found = {}
        for line in self.must('ls-remote', '--refs', 'origin', pattern).decode('utf-8', 'surrogateescape').splitlines():
            row = re.fullmatch(rf'({OID})\t(refs/\S+)', line)
            if not row or row[2] in found:
                raise Trouble('the list of refs is not one')
            found[row[2]] = row[1]
        return found

    def read(self, key):
        """The OID of a lock; None when the remote answered and it is not there."""
        ref = self.ref(key)
        return self.rows(ref).get(ref)

    def push(self, key, expected, new):
        """Move one lock from expected to new; None is absent. ('OK' or 'FAILED', what git said).
        Neither is a proof: read the lock afterwards."""
        ref = self.ref(key)
        for oid in (expected, new):
            if oid is not None and not (isinstance(oid, str) and re.fullmatch(OID, oid)):
                raise ValueError(f'{oid!r} is not a full OID')
        if expected == new:
            raise ValueError('nothing to change')
        try:
            code, out, err = self.run('push', '--porcelain', '--no-verify', '--no-follow-tags', '--no-signed', '--recurse-submodules=no',
                                      f'--force-with-lease={ref}:{expected or ""}', 'origin', f'{new or ""}:{ref}')
        except Trouble as trouble:
            return 'FAILED', str(trouble)
        # The reason stands in stdout, the server's own words in stderr.
        return ('FAILED' if code else 'OK'), self.said(code, b'', b'\n'.join((err, out)))

    @staticmethod
    def ref(key):
        if not isinstance(key, Key):
            raise ValueError(f'{key!r} is not a key')
        return key.ref

    def has(self, oid):
        return self.run('cat-file', '-e', f'{oid}^{{commit}}')[0] == 0

    def fetch(self, *keys):
        """Bring the commits of these locks here, and touch no ref doing it."""
        self.must('fetch', '--quiet', '--no-tags', '--no-prune', '--no-write-fetch-head', '--refmap=', '--no-recurse-submodules', 'origin', *map(self.ref, keys))

    def commit(self, claim, parent=None):
        """A commit that holds only this claim."""
        name, email = self.who() if callable(self.who) else self.who
        date = f'@{int(moment(claim["heartbeat_at"]).timestamp())} +0000'
        who = {f'GIT_{role}_{what}': value for role in ('AUTHOR', 'COMMITTER') for what, value in (('NAME', name), ('EMAIL', email), ('DATE', date))}
        tree = self.must('mktree').decode().strip()
        words = json.dumps(claim, ensure_ascii=False, separators=(',', ':')).encode()
        if len(words) > MOST:
            raise Trouble(f'the claim is longer than {MOST} bytes')
        return self.must('commit-tree', '--no-gpg-sign', *(('-p', parent) if parent else ()), '-F', '-', tree, data=words, env=who).decode().strip()

    def claim(self, key, oid, project_id):
        """What the commit says, when it is a claim of this lock."""
        if int(self.must('cat-file', '-s', oid)) > 2 * MOST:
            raise Trouble('it is too long for a claim')
        head, _, words = self.must('cat-file', 'commit', oid).partition(b'\n\n')
        if head.split(b'\n')[0] != f'tree {EMPTY_TREE}'.encode():
            raise Trouble('it holds files')
        try:
            if len(words) > MOST:
                raise ValueError
            claim = strict(words.decode())
        except (ValueError, RecursionError):
            raise Trouble('it is not a claim') from None
        return check(claim, key, project_id)


# ── processes ───────────────────────────────────────────────────────────

def started(pid):
    """When a process began, in words that no later process with its number repeats. None: it is gone;
    '': nobody can tell."""
    if Path('/proc/self/stat').exists():
        try:
            fields = Path(f'/proc/{pid}/stat').read_text(errors='replace').rpartition(')')[2].split()
            return None if fields[0] in 'ZX' else f'{Path("/proc/sys/kernel/random/boot_id").read_text().strip()} {fields[19]}'
        except (FileNotFoundError, ProcessLookupError):
            return None
        except (OSError, IndexError):
            return ''
    try:
        found = subprocess.run(['ps', '-o', 'stat=,lstart=', '-p', str(pid)], capture_output=True, text=True, timeout=10, env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC'})
    except (OSError, subprocess.SubprocessError):
        return ''
    status, _, since = found.stdout.strip().partition(' ')
    if not status:
        return '' if found.stderr.strip() else None
    return None if status.startswith('Z') else ' '.join(since.split())


@contextmanager
def flock(path, how=fcntl.LOCK_EX):
    """The lock of one file for as long as the block runs. BlockingIOError with LOCK_NB."""
    held = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(held, how)
        yield held
    finally:
        os.close(held)


def keep(path, value, new=False):
    """Write JSON so that a crash leaves the old text or the new one. new: FileExistsError when it is there."""
    path = Path(path)
    draft = path.with_name(f'.{path.name}.{uuid.uuid4().hex}')
    held = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with open(held, 'w', encoding='utf-8') as out:
            json.dump(value, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        if new:
            os.link(draft, path)
        else:
            os.replace(draft, path)
    finally:
        draft.unlink(missing_ok=True)
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


# ── config and identity ─────────────────────────────────────────────────

def refuse(forge, message):
    raise forge.ForgeError(CODES['INVALID'], message, {'state': 'INVALID', 'reason': message})


def settings(forge, config):
    """The distributed block of a board: enabled, heartbeat_seconds, stale_after_seconds. 66 when it cannot work."""
    block = config.get('distributed', {})

    def need(good, message):
        if not good:
            refuse(forge, message)
    need(isinstance(block, dict), 'distributed must be an object')
    need(isinstance(block.get('enabled', False), bool), 'distributed.enabled must be true or false')
    found = SimpleNamespace(enabled=block.get('enabled', False), heartbeat_seconds=block.get('heartbeat_seconds', 120),
                            stale_after_seconds=block.get('stale_after_seconds', 600))
    if not found.enabled:
        return SimpleNamespace(enabled=False, heartbeat_seconds=120, stale_after_seconds=600)
    unknown = set(block) - {'enabled', 'protocol', 'heartbeat_seconds', 'stale_after_seconds', 'auto_takeover', 'bots'}
    need(not unknown, f'distributed has no setting {", ".join(sorted(unknown))}')
    need(config.get('forge') == 'gitlab', 'distributed works on a gitlab board only')
    need(type(block.get('protocol')) is int and block['protocol'] == 1, 'distributed.protocol must be 1; another one needs another version of super-board on every machine')
    need(block.get('auto_takeover', False) is False, 'distributed.auto_takeover must be false: only a person can know that the other machine has stopped')
    need(number(found.heartbeat_seconds) and found.heartbeat_seconds >= 30, 'distributed.heartbeat_seconds must be a whole number, 30 or more')
    need(number(found.stale_after_seconds) and found.stale_after_seconds >= 3 * found.heartbeat_seconds,
         'distributed.stale_after_seconds must be a whole number, at least 3 times heartbeat_seconds')
    bots = block.get('bots', [])
    need(isinstance(bots, list) and all(text(r'[\w.-]+')(bot) for bot in bots), 'distributed.bots must be a list of usernames')
    need(number(config.get('max_workers')), 'distributed needs max_workers, 1 or more: without a limit one machine takes every card')
    need((config.get('notifications') or {}).get('bot_identity') or config.get('bot_identity'), 'distributed needs a bot: set notifications.bot_identity')
    return found


def hardware():
    """What tells this machine from another, as a digest; '' when the system does not say."""
    try:
        if sys.platform == 'darwin':
            found, wait = (ctypes.c_ubyte * 16)(), (ctypes.c_long * 2)(5, 0)
            said = '' if ctypes.CDLL(None).gethostuuid(found, wait) else bytes(found).hex()
        else:
            said = Path('/etc/machine-id').read_text(encoding='utf-8').strip()
    except (OSError, AttributeError, ValueError):
        said = ''
    return hashlib.sha256(f'super-board {said}'.encode()).hexdigest() if said else ''


def worker(forge, path):
    """Who this machine is for one project: worker_id, bot, name, machine. Never made up on the way."""
    try:
        found = strict(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        refuse(forge, f'this machine has no identity for this project yet ({path}): run /super-board onboard')
    except (OSError, ValueError):
        found = None
    rules = {'v': SAYS['v'], 'worker_id': text(UUID), 'bot': text(r'[\w.-]+'), 'name': lambda value: isinstance(value, str), 'machine': text(r'(?:[0-9a-f]{64})?')}
    if not isinstance(found, dict) or set(found) != set(rules) or not all(good(found[name]) for name, good in rules.items()):
        refuse(forge, f'{path} is not the identity of a machine; correct it by hand, and never copy it from another machine')
    here = hardware()
    if here and found['machine'] and found['machine'] != here:
        refuse(forge, f'{path} was made on another machine, and two machines with one identity cannot tell their locks apart. '
                      'Delete that file here, add a bot for this machine to distributed.bots, then: .claude/bin/super-board-forge.py auth bot --as <bot>')
    return found


def make_worker(forge, path, bot, name=''):
    """The identity of this machine, made the first time and the same ever after."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    try:
        keep(path, {'v': 1, 'worker_id': str(uuid.uuid4()), 'bot': bot, 'name': name, 'machine': hardware()}, new=True)
    except FileExistsError:
        pass
    return worker(forge, path)


def folder(forge, cwd=None):
    """Where this clone keeps its journals; the same for all its worktrees."""
    common = forge.git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=cwd)
    if not common:
        refuse(forge, 'not in a git checkout')
    return Path(common) / 'super-board/locks'


# ── the locks of one board ──────────────────────────────────────────────

class Locks:
    def __init__(self, forge, remote, folder, account, settings, board=None, now=lambda: datetime.now(timezone.utc)):
        """account: project_id, bot_id and worker_id, or what returns them. board: what the supervisor needs to log in."""
        self.forge, self.remote, self.folder, self.settings, self.board, self.now = forge, remote, Path(folder), settings, board, now
        self.who_we_are, self.words = account, forge.load('super-board-forge-git.py')

    @property
    def account(self):
        if callable(self.who_we_are):
            self.who_we_are = self.who_we_are()
        return self.who_we_are

    def fail(self, state, message, **data):
        raise self.forge.ForgeError(CODES[state], message, {'state': state, 'reason': message, **data})

    def stamp(self):
        return self.now().strftime('%Y-%m-%dT%H:%M:%SZ')

    # ── names ───────────────────────────────────────────────────────────
    def issue(self, iid):
        if not number(iid):
            self.fail('INVALID', f'{iid!r} is not the number of an issue')
        return Key('issue', str(iid))

    def target(self, branch):
        """The merge lock of a target branch, given without refs/heads/."""
        try:
            good = isinstance(branch, str) and '\0' not in branch and branch[:1] != '-' and branch.split('/')[0] != 'sb-lock' and \
                self.remote.run('check-ref-format', f'refs/heads/{branch}')[0] == 0
            return Key('merge', digest(branch), branch) if good else self.fail('INVALID', f'{branch!r} is not a target branch')
        except UnicodeError:
            self.fail('INVALID', f'{branch!r} is not a target branch')

    # ── journals ────────────────────────────────────────────────────────
    def mutex(self, key, how=fcntl.LOCK_EX):
        """One process at a time on this lock, on this machine. Not to be taken twice by one caller."""
        if not self.folder.is_dir():
            self.folder.mkdir(parents=True, exist_ok=True)
            self.folder.chmod(0o700)
        return flock(self.folder / f'{key.name}.lock', how)

    def open(self, handle):
        """(key, journal) of a handle; 66 when it is not one of this clone."""
        path = Path(str(handle))
        name = re.fullmatch(rf'({NAME})\.({UUID})\.json', path.name)
        try:
            if not name or os.path.realpath(path.parent) != os.path.realpath(self.folder):
                raise ValueError('it is no journal of this clone')
            saved, key = strict(path.read_text(encoding='utf-8')), Key.named(name[1])
            check(saved['claim'], key, saved['claim']['project_id'])
            if saved['v'] != 1 or saved['claim']['claim_id'] != name[2] or saved['state'] not in ('PENDING', 'OWNED', 'UNKNOWN', *CLOSED):
                raise ValueError('it does not belong to its name')
            if not all(saved[field] is None or text(OID)(saved[field]) for field in ('oid', 'expected', 'next')):
                raise ValueError('its OIDs are none')
        except (OSError, ValueError, KeyError, TypeError, Trouble) as error:
            self.fail('INVALID', f'{str(handle)!r} is not the handle of a claim: {error}')
        return key, saved

    def journals(self, key=None):
        """[(handle, journal)], the newest first. An unreadable one is an error: nobody knows what it holds."""
        paths = sorted(self.folder.glob(f'{key.name if key else "*"}.*.json'), key=lambda path: -path.stat().st_mtime_ns)
        return [(str(path), self.open(path)[1]) for path in paths if not path.name.startswith('.')]

    def local(self):
        """The claims this clone holds, or may hold."""
        return [{'handle': handle, 'name': Path(handle).name.split('.')[0], 'state': saved['state'], 'operation': saved['operation'], 'oid': saved['oid'],
                 'claim': saved['claim'], 'owner': saved['owner'], 'supervised': self.supervised(handle), 'supervisor': self.supervisor(handle)}
                for handle, saved in self.journals() if saved['state'] not in CLOSED]

    def save(self, handle, saved, **changes):
        saved.update(changes)
        keep(handle, saved)

    def note(self, handle, **facts):
        """Write something down in a journal, for a caller that has the mutex: inside owned, for one."""
        self.save(handle, self.open(handle)[1], **facts)

    def forget(self, handle):
        for path in (Path(handle), self.sign_of_life(handle)):
            path.unlink(missing_ok=True)

    @staticmethod
    def sign_of_life(handle):
        return Path(handle).with_suffix('.alive')

    def supervised(self, handle):
        """Does its supervisor live? It holds this file, and the system lets go when it dies."""
        try:
            with flock(self.sign_of_life(handle), fcntl.LOCK_SH | fcntl.LOCK_NB):
                return False
        except BlockingIOError:
            return True

    def supervisor(self, handle):
        """The PID of its supervisor, which may have ended: ask supervised."""
        try:
            return int(self.sign_of_life(handle).read_text())
        except (OSError, ValueError):
            return None

    def log(self, event, claim, began, oid=None, reason=''):
        path = self.folder / 'log.jsonl'
        row = {'at': self.stamp(), **{name: claim.get(name) for name in ('project_id', 'iid', 'worker_id', 'run_id', 'claim_id', 'kind')}, 'event': event,
               'seq': claim.get('seq'), 'oid': oid, 'duration_ms': round((time.monotonic() - began) * 1000), 'reason': reason}
        try:
            if path.exists() and path.stat().st_size > 5_000_000:
                path.replace(path.with_name('log.1.jsonl'))
            held = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with open(held, 'w', encoding='utf-8') as out:
                out.write(json.dumps(row, ensure_ascii=False) + '\n')
        except OSError as error:  # a full disk must not turn a finished push into a failed one
            print(f'[lock] cannot write {path}: {error}', file=sys.stderr)

    # ── reading ─────────────────────────────────────────────────────────
    def kind_of(self, said):
        """What a failed command means: RACE, DENIED, or UNKNOWN when it may have worked."""
        if RACE.search(said):
            return 'RACE'
        return 'DENIED' if any(pattern.search(said) for pattern in (self.words.LOGIN, self.words.REFUSED, DENIED)) else 'UNKNOWN'

    def patiently(self, look):
        """A read with a few tries. A refusal is final."""
        for turn in range(1, 4):
            try:
                return look()
            except Trouble as trouble:
                if turn == 3 or self.kind_of(str(trouble)) == 'DENIED':
                    raise
                time.sleep(self.remote.pace * turn)

    def current(self, key, **data):
        """The OID on the remote, or None. A look that failed is never None."""
        try:
            return self.patiently(lambda: self.remote.read(key))
        except Trouble as trouble:
            self.fail('DENIED' if self.kind_of(str(trouble)) == 'DENIED' else 'UNKNOWN', f'cannot read {key.name}: {trouble}', name=key.name, **data)

    def stale(self, claim):
        """Only a warning. A stale lock is taken all the same."""
        return (self.now() - moment(claim['heartbeat_at'])).total_seconds() > self.settings.stale_after_seconds

    @staticmethod
    def ours(saved):
        return {saved['oid'], saved['expected'], saved['next']} - {None}

    def settle(self, saved, now):
        """What a journal comes to when the remote shows this OID."""
        if now in self.ours(saved):
            return saved['state']
        open_, operation = saved['state'] != 'OWNED', saved['operation']
        if open_ and operation == 'delete':
            return 'RELEASED'
        if open_ and operation == 'create' and now is None:
            # The push may still be on its way.
            waited = (self.now() - (moment(saved['pushed_at']) or self.now())).total_seconds()
            return 'RELEASED' if waited > LATE else 'UNKNOWN'
        return 'LOST'

    def row(self, name, oid, journals):
        """One lock as list and inspect show it."""
        row = {'name': name, 'state': 'UNKNOWN', 'oid': oid, 'claim': None, 'stale': False, 'handle': None, 'reason': ''}
        try:
            key = Key.named(name)
            row['claim'] = self.remote.claim(key, oid, self.account['project_id'])
        except (ValueError, Trouble) as error:
            return {**row, 'reason': str(error)}
        row.update(state='BUSY', stale=self.stale(row['claim']))
        for handle, saved in journals:
            if saved['state'] not in CLOSED and oid in self.ours(saved) and handle.startswith(str(self.folder / f'{name}.')):
                row.update(state='OWNED' if saved['state'] == 'OWNED' else 'UNKNOWN', handle=handle,
                           reason=saved['reason'] or ('' if self.supervised(handle) else 'its supervisor is not running'))
        return row

    def seen(self, found):
        """The rows of {name: OID}, with the commits this clone does not have yet."""
        missing = [Key.named(name) for name, oid in found.items() if re.fullmatch(NAME, name) and not self.remote.has(oid)]
        if missing:
            self.remote.fetch(*missing)
        journals = self.journals()
        return [self.row(name, oid, journals) for name, oid in sorted(found.items())]

    def look(self, action):
        try:
            return self.patiently(action)
        except Trouble as trouble:
            self.fail('DENIED' if self.kind_of(str(trouble)) == 'DENIED' else 'UNKNOWN', f'cannot read the locks: {trouble}')

    def list(self):
        """Every lock of the project, whoever holds it."""
        return self.look(lambda: self.seen({ref[len(PREFIX):]: oid for ref, oid in self.remote.rows(PREFIX + '*').items() if ref.startswith(PREFIX)}))

    def inspect(self, key):
        def once():
            oid = self.remote.read(key)
            if oid:
                return self.seen({key.name: oid})[0]
            return {'name': key.name, 'state': 'ABSENT', 'oid': None, 'claim': None, 'stale': False, 'handle': None, 'reason': ''}
        return self.look(once)

    # ── one compare-and-swap ────────────────────────────────────────────
    def swap(self, key, handle, saved, operation, expected, new):
        """Move the lock, written down before it is sent, and read what came of it. Sends the same commit
        again while the remote still shows expected. ('DONE' | 'MOVED' | 'DENIED' | 'UNKNOWN', what git said)"""
        self.save(handle, saved, state='PENDING', operation=operation, expected=expected, next=new or saved['next'], pid=os.getpid(), pushed_at=self.stamp(), reason='')
        now, said, verdict, refused = expected, '', '', True
        for turn in range(TRIES):
            time.sleep(self.remote.pace * turn)
            if now is not UNREAD:
                result, said = self.remote.push(key, expected, new)
                verdict = 'UNKNOWN' if result == 'OK' else self.kind_of(said)
                refused = refused and verdict != 'UNKNOWN'
            try:
                now = self.remote.read(key)
            except Trouble as trouble:
                now, said = UNREAD, str(trouble)
                continue
            if now == new:
                return 'DONE', ''
            if now != expected:
                if new is None and now in self.ours(saved):
                    # A renewal sent earlier arrived just now. It is ours too.
                    expected = now
                    self.save(handle, saved, expected=expected)
                    continue
                return 'MOVED', '' if refused else 'after the push'
            if verdict == 'DENIED' and refused:
                return 'DENIED', said
        return 'UNKNOWN', said

    # ── taking ──────────────────────────────────────────────────────────
    def acquire(self, key, run_id, stage, owner_pid, **facts):
        """Take a lock that nobody has: its handle, or BUSY at once. The lock is renewed for as long as the
        process owner_pid lives. For a merge lock, facts are iid, mr_iid, reviewed_head and issue_claim_id."""
        return self.take(key, None, run_id, stage, owner_pid, facts)

    def replace(self, key, expected, run_id, owner_pid, **facts):
        """Recovery: put a claim of ours in the place of exactly this OID, whoever has it. Only for an operator
        who knows that the old owner has stopped."""
        if not text(OID)(expected):
            self.fail('INVALID', f'{expected!r} is not a full OID')
        return self.take(key, expected, run_id, 'recovery', owner_pid, facts)

    def take(self, key, expected, run_id, stage, owner_pid, facts, watch=True):
        began, since = time.monotonic(), self.stamp()
        if stage not in ('probe', 'recovery') and not self.settings.enabled:
            self.fail('INVALID', 'distributed is off on this board, so nothing is claimed')
        if not self.account.get('worker_id'):
            self.fail('INVALID', 'this machine has no identity for this project yet: run /super-board onboard')
        claim = {'v': 1, 'kind': key.kind, 'project_id': self.account['project_id'], 'worker_id': self.account['worker_id'], 'run_id': run_id,
                 'claim_id': str(uuid.uuid4()), 'bot_id': self.account['bot_id'], 'stage': stage, 'seq': 0, 'created_at': since, 'heartbeat_at': since}
        claim.update({'issue': lambda: {'iid': int(key.ident)}, 'merge': lambda: {'target': key.target}, 'probe': dict}[key.kind](), **facts)
        try:
            check(claim, key, claim['project_id'])
        except Trouble as trouble:
            self.fail('INVALID', f'cannot claim {key.name} like this: {trouble}')
        birth = started(owner_pid) if number(owner_pid) else None
        if not birth:
            self.fail('INVALID', f'the owner of the claim, process {owner_pid}, is not running')
        try:
            with self.mutex(key, fcntl.LOCK_EX | fcntl.LOCK_NB):
                handle = self.take_it(key, expected, claim, {'pid': owner_pid, 'started': birth}, began)
        except BlockingIOError:
            self.fail('BUSY', f'{key.name} is in use on this machine right now', name=key.name, claim=None, stale=False, oid=None, handle=None)
        if watch:
            try:
                self.watch(handle)
            except Trouble as trouble:
                self.release(handle)
                self.fail('UNKNOWN', f'{key.name} was given back: its supervisor did not start: {trouble}', name=key.name)
        return handle

    def take_it(self, key, expected, claim, owner, began):
        now, journals, given_up = self.current(key), self.journals(key), []
        for handle, saved in journals:
            if saved['state'] in CLOSED:
                continue
            if now in self.ours(saved):
                if expected is None or self.supervised(handle):
                    self.busy(key, now, claim, began, handle)
                given_up.append((handle, saved))
                continue
            state = self.settle(saved, now)
            if state not in CLOSED:
                self.fail('UNKNOWN', f'an earlier claim of {key.name} on this machine may still arrive; release {handle} in {LATE} s', name=key.name, handle=handle)
            self.save(handle, saved, state=state)
        if now != expected:
            self.busy(key, now, claim, began)
        for handle, saved in [pair for pair in journals if pair[1]['state'] in CLOSED][1:]:
            self.forget(handle)
        try:
            if expected and not self.remote.has(expected):
                self.remote.fetch(key)
            new = self.remote.commit(claim, expected)
        except Trouble as trouble:
            self.fail('UNKNOWN', f'cannot write a claim of {key.name}: {trouble}', name=key.name)
        handle = str(self.folder / f'{key.name}.{claim["claim_id"]}.json')
        saved = {'v': 1, 'state': 'PENDING', 'operation': None, 'oid': None, 'expected': None, 'next': None, 'claim': claim, 'stage': claim['stage'], 'pid': os.getpid(),
                 'owner': owner, 'pushed_at': None, 'reason': '', 'heartbeat_seconds': self.settings.heartbeat_seconds,
                 'stale_after_seconds': self.settings.stale_after_seconds, 'board': self.board}
        outcome, said = self.swap(key, handle, saved, 'replace' if expected else 'create', expected, new)
        if outcome == 'DONE' and self.is_claim(key, new, claim):
            self.save(handle, saved, state='OWNED', operation=None, oid=new, expected=None, next=None)
            for old, journal in given_up:
                self.save(old, journal, state='LOST', reason='replaced by a recovery')
            self.log('OWNED', claim, began, new)
            return handle
        if outcome == 'MOVED':
            self.forget(handle)
            self.busy(key, self.current(key), claim, began)
        if outcome == 'DENIED':
            self.forget(handle)
            self.log('DENIED', claim, began, reason=said)
            self.fail('DENIED', f'the remote refused a claim of {key.name}: {said}', name=key.name)
        self.save(handle, saved, state='UNKNOWN', reason=said)
        self.log('UNKNOWN', claim, began, new, said)
        self.fail('UNKNOWN', f'nobody can tell whether the claim of {key.name} arrived: {said}', name=key.name, handle=handle)

    def is_claim(self, key, oid, claim):
        try:
            return self.remote.claim(key, oid, claim['project_id'])['claim_id'] == claim['claim_id']
        except Trouble:
            return False

    def busy(self, key, oid, claim, began, handle=None):
        """Say who has it. What cannot be read is not free either."""
        row = self.inspect(key) if oid else {'claim': None, 'stale': False, 'oid': None, 'reason': ''}
        other = row['claim'] or {}
        if oid and not other and row['oid']:
            self.log('UNKNOWN', claim, began, oid, row['reason'])
            self.fail('UNKNOWN', f'{key.name} is held by something this version cannot read: {row["reason"]}. It stays as it is', name=key.name, oid=oid)
        self.log('BUSY', claim, began, oid, f'held by {other.get("worker_id")}' if other else 'it changed meanwhile')
        self.fail('BUSY', f'{key.name} is held by ' + (f'this machine; stop that run first ({handle})' if handle else f'worker {other["worker_id"]}' if other else 'nobody any more: look again'),
                  name=key.name, claim=row['claim'], stale=row['stale'], oid=row['oid'], handle=handle)

    # ── holding ─────────────────────────────────────────────────────────
    @contextmanager
    def owned(self, handle):
        """Prove that the lock is still ours, then let the caller do ONE write, while renewal and release wait.
        Yields the claim and its oid. Do not call renew, release or owned for the same lock inside."""
        key, _ = self.open(handle)
        with self.mutex(key):
            began, (key, saved) = time.monotonic(), self.open(handle)
            if saved['state'] in CLOSED:
                self.fail('LOST', f'{key.name} is no longer ours: {saved["reason"] or saved["state"]}', name=key.name)
            if saved['state'] != 'OWNED':
                self.fail('UNKNOWN', f'{key.name}: the last {saved["operation"]} is not settled: {saved["reason"]}', name=key.name)
            if not self.supervised(handle):
                self.fail('UNKNOWN', f'{key.name}: its supervisor is not running, so nothing may be written', name=key.name)
            now = self.current(key)
            if now != saved['oid']:
                self.lose(key, handle, saved, now, began)
            yield {**saved['claim'], 'oid': now}

    def lose(self, key, handle, saved, now, began):
        reason = f'the remote shows {now or "no lock"}'
        self.save(handle, saved, state='LOST', reason=reason)
        self.log('LOST', saved['claim'], began, now, reason)
        self.fail('LOST', f'{key.name} is no longer ours: {reason}', name=key.name)

    def set_stage(self, handle, stage):
        """Which lane works now. The next heartbeat tells the others."""
        if stage not in STAGES:
            self.fail('INVALID', f'{stage!r} is not a stage; use {", ".join(STAGES)}')
        key, _ = self.open(handle)
        with self.mutex(key):
            key, saved = self.open(handle)
            if saved['state'] in CLOSED:
                self.fail('LOST', f'{key.name} is no longer ours', name=key.name)
            self.save(handle, saved, stage=stage)

    def renew(self, handle):
        """One heartbeat, for the supervisor: the state it leads to. After an unclear one it sends the same commit."""
        key, _ = self.open(handle)
        with self.mutex(key):
            began, (key, saved) = time.monotonic(), self.open(handle)
            if saved['state'] in CLOSED or (saved['state'] != 'OWNED' and saved['operation'] != 'renew'):
                return saved['state']
            try:
                if saved['state'] == 'OWNED':
                    claim, parent = {**saved['claim'], 'seq': saved['claim']['seq'] + 1, 'stage': saved['stage'], 'heartbeat_at': self.stamp()}, saved['oid']
                    new = self.remote.commit(claim, parent)
                else:
                    parent, new = saved['expected'], saved['next']
                    claim = self.remote.claim(key, new, saved['claim']['project_id'])
            except Trouble as trouble:  # nothing was sent
                self.log('UNKNOWN', saved['claim'], began, saved['oid'], str(trouble))
                return 'UNKNOWN'
            outcome, said = self.swap(key, handle, saved, 'renew', parent, new)
            state = {'DONE': 'OWNED', 'MOVED': 'LOST'}.get(outcome, 'UNKNOWN')
            if state == 'OWNED':
                self.save(handle, saved, state=state, operation=None, oid=new, expected=None, next=None, claim=claim)
            else:
                self.save(handle, saved, state=state, reason=said or 'somebody else moved it')
            self.log('renewed' if state == 'OWNED' else state, claim, began, new, said)
            return state

    # ── giving back ─────────────────────────────────────────────────────
    def release(self, handle):
        """Give the lock back, after the write or renewal that is under way. Deletes only what is ours; safe to repeat."""
        key, _ = self.open(handle)
        with self.mutex(key):
            began, (key, saved) = time.monotonic(), self.open(handle)
            done = {'state': 'RELEASED', 'name': key.name, 'claim_id': saved['claim']['claim_id']}
            if saved['state'] == 'RELEASED':
                return done
            if saved['state'] == 'LOST':
                self.fail('LOST', f'{key.name} is no longer ours: {saved["reason"]}', name=key.name)
            now = self.current(key, handle=handle)
            if now in self.ours(saved):
                outcome, said = self.swap(key, handle, saved, 'delete', now, None)
            else:
                state = self.settle(saved, now)
                outcome, said = {'RELEASED': 'DONE', 'LOST': 'MOVED'}.get(state, state), 'the claim may still arrive'
            if outcome == 'DONE' or (outcome == 'MOVED' and said == 'after the push'):
                self.save(handle, saved, state='RELEASED')
                self.log('RELEASED', saved['claim'], began, saved['expected'])
                return done
            if outcome == 'MOVED':
                self.lose(key, handle, saved, now, began)
            self.save(handle, saved, state='UNKNOWN', reason=said)
            self.log(outcome, saved['claim'], began, now, said)
            self.fail(outcome, f'{key.name} is not given back: {said}', name=key.name, handle=handle)

    # ── can this remote hold locks? ─────────────────────────────────────
    def probe(self):
        """Create, read, renew and delete a lock of its own, for a check of rights and branch rules."""
        key, steps = Key('probe', str(uuid.uuid4())), []
        try:
            handle = self.take(key, None, str(uuid.uuid4()), 'probe', os.getpid(), {}, watch=False)
            steps.append('create')
            if self.inspect(key)['state'] != 'OWNED':
                self.fail('UNKNOWN', f'{key.name} cannot be read back')
            steps.append('read')
            if self.renew(handle) != 'OWNED':
                reason = self.open(handle)[1]['reason']
                self.fail('DENIED' if self.kind_of(reason) == 'DENIED' else 'UNKNOWN', f'{key.name} cannot be renewed: {reason}')
            steps.append('renew')
            self.release(handle)
            steps.append('delete')
        except self.forge.ForgeError as error:
            error.data = {**(error.data or {}), 'name': key.name, 'steps': steps}
            raise
        self.forget(handle)
        (self.folder / f'{key.name}.lock').unlink(missing_ok=True)
        return {'state': 'RELEASED', 'name': key.name, 'steps': steps}

    # ── the supervisor, seen from here ──────────────────────────────────
    def watch(self, handle):
        """Start the supervisor of a claim, in a session of its own, and wait until it holds on."""
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'supervise', handle], cwd=self.folder, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        with process.stdout as answer:
            ready = select.select([answer], [], [], 30)[0]
            said = answer.readline().decode('utf-8', 'replace').strip() if ready else 'no answer within 30 s'
        if said != 'ready':
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        process.wait()
        if said != 'ready':
            raise Trouble(said or 'it ended at once')


# ── the supervisor ──────────────────────────────────────────────────────

class Supervisor:
    """Renews one claim until it is given back, lost, or its owner is gone. It never deletes the lock:
    without its owner nobody knows what is half done."""
    POLL, HURRY, JUMP = 2, 10, 15

    def __init__(self, locks, handle, clock=time.monotonic, wall=time.time, sleep=time.sleep):
        self.locks, self.handle, self.clock, self.wall, self.sleep, self.life = locks, handle, clock, wall, sleep, None

    def hold(self):
        self.life = flock(self.locks.sign_of_life(self.handle))
        held = self.life.__enter__()
        os.ftruncate(held, 0)
        os.write(held, str(os.getpid()).encode())

    def let_go(self):
        self.life.__exit__(None, None, None)

    def run(self):
        """Why it ended."""
        _, saved = self.locks.open(self.handle)
        beat = saved['heartbeat_seconds']
        due, before = self.clock() + beat, (self.clock(), self.wall())
        while True:
            _, saved = self.locks.open(self.handle)
            if saved['state'] in CLOSED or saved['operation'] == 'delete':
                return saved['state']
            owner = saved['owner']
            if started(owner['pid']) not in ('', owner['started']):
                self.locks.log('owner gone', saved['claim'], time.monotonic(), saved['oid'], f'process {owner["pid"]} ended; the lock stays')
                return 'owner gone'
            self.sleep(min(self.POLL, beat))
            now = self.clock(), self.wall()
            # The machine slept, or its clock was set: ask the remote before anything else.
            slept = abs((now[1] - before[1]) - (now[0] - before[0])) > self.JUMP
            before = now
            if slept or now[0] >= due:
                state = self.locks.renew(self.handle)
                due = self.clock() + (beat if state == 'OWNED' else min(beat, self.HURRY))


# ── from a board ────────────────────────────────────────────────────────

def ask(adapter, machine):
    """The account of a board: GitLab says which project and bot this login is."""
    forge = adapter.forge
    try:
        project_id, project, bot_id, bot = adapter.look('lock_account')
    except forge.ForgeError:
        raise
    except Exception as problem:  # the adapter's own Problem
        state = 'DENIED' if getattr(problem, 'final', False) else 'UNKNOWN'
        message = f'cannot ask GitLab who the bot is: {redact(str(problem), (adapter.token(),))}'
        raise forge.ForgeError(CODES[state], message, {'state': state, 'reason': message}) from None
    if project.lower() != adapter.board.repo().lower():
        refuse(forge, f'the project {adapter.board.repo()} was renamed to {project}: set gitlab.project to the new path')
    if bot.lower() != machine['bot'].lower():
        refuse(forge, f'the token on this machine is of {bot}, but this machine works as {machine["bot"]}')
    return {'project_id': project_id, 'bot_id': bot_id, 'worker_id': machine['worker_id']}


def connect(adapter, account=None, common=None):
    """The locks of an adapter's board. account: known already, so that GitLab is not asked."""
    try:
        return join(adapter, account, common)
    except adapter.forge.ForgeError as error:
        if error.data is None and error.code == CODES['INVALID']:
            refuse(adapter.forge, str(error))
        raise


def join(adapter, account, common):
    forge, board = adapter.forge, adapter.board
    if not board.bot():
        refuse(forge, 'a lock needs a bot: set notifications.bot_identity')
    where, block = Path(common) / 'super-board/locks' if common else folder(forge), board.gitlab()
    identity = adapter.token_file().with_suffix('.worker.json')
    machine = worker(forge, identity) if identity.exists() else {'worker_id': None, 'bot': board.bot()}
    account = account or (lambda: ask(adapter, machine))
    host = urlsplit(block['url']).hostname

    def who():
        return machine['bot'], f'{locks.account["bot_id"]}-{machine["bot"]}@users.noreply.{host}'
    remote = Remote(cwd=where.parents[1], who=who, login=adapter.git_login(where.parents[1]), secrets=lambda: (adapter.token(),), pace=adapter.pace())
    locks = Locks(forge, remote, where, account, settings(forge, board.config), {
        'forge': 'gitlab', 'gitlab': {'url': block['url'], 'project': block['project']}, 'notifications': {'bot_identity': machine['bot']}})
    return locks


def supervise(handle):
    """The process behind acquire. Its first line is ready, or what is wrong."""
    path = Path(__file__).resolve().with_name('super-board-forge.py')
    spec = importlib.util.spec_from_file_location('super_board_forge', path)
    forge = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(forge)
    if os.fork():  # so that nobody has to wait for the one that stays
        os._exit(0)
    try:
        saved = json.loads(Path(handle).read_text(encoding='utf-8'))
        account = {name: saved['claim'][name] for name in ('project_id', 'bot_id', 'worker_id')}
        locks = connect(forge.connect(saved['board']), account, Path(handle).resolve().parents[2])
        supervisor = Supervisor(locks, handle)
        locks.open(handle)
        supervisor.hold()
    except Exception as error:
        print(redact(f'{type(error).__name__}: {error}'), flush=True)
        return 1
    print('ready', flush=True)
    os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    supervisor.run()
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != 'supervise':
        sys.exit(__doc__)
    sys.exit(supervise(sys.argv[2]))
