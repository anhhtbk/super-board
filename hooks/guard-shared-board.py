#!/usr/bin/env python3
"""PreToolUse(Bash) guard: while this clone holds a claim on a shared board, only the forge CLI writes to GitLab.

A board is shared when its config has distributed on. A claim is live from the moment a card is
taken until its lock is given back, and the forge CLI checks that lock before every write. A
`git push` or a `glab` that writes would go past the check, so both are denied until then. A claim
that was lost counts for as long as the session that took it runs: its lanes may still be at work,
and another machine may have the card.

Reads are allowed (`git fetch`, `git push --dry-run`, `glab mr view`, a `glab api` GET), and so is
everything when no board here is shared or no claim is live. A person's own terminal is not
affected. This catches a slip, not an attacker: the lock itself is what protects the card.

SB_ALLOW_RAW_PUSH=1 in Claude Code's environment turns it off for a session.
Its own errors never block a tool call: anything unexpected exits 0 with no output.
"""
import glob
import importlib.util
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
WRAPPERS = {"sudo", "command", "env", "exec", "nohup", "time", "timeout", "nice", "xargs", "then", "do", "else", "if", "while", "until", "!", "{"}
SHELLS = {"bash", "sh", "zsh", "dash"}
GIT_VALUE_OPTS = {"-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
READS = {"view", "list", "ls", "diff", "status", "checks", "trace", "get", "show", "search", "checkout", "clone", "download", "issues", "contributors", "lint"}
HARMLESS = {"help", "version", "auth", "config", "completion", "check-update", "alias"}
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$", re.S | re.M)


def load(*names):
    """The first of these scripts that is there, by its path from this folder."""
    home = os.path.dirname(os.path.realpath(__file__))
    path = next(path for path in (os.path.join(home, name) for name in names) if os.path.isfile(path))
    spec = importlib.util.spec_from_file_location("beside_the_guard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def splitter():
    """segments() of the push guard, which is installed beside this one."""
    return load("guard-protected-push.py").segments


def commands(command, cwd, segments, depth=0):
    """(folder, words) of every simple command in a shell line, also inside sh -c and eval. Nothing runs."""
    text = HEREDOC.sub(lambda found: found[3] + "\n", command).replace("`", ";")
    for words in segments(text):
        while words and (re.match(r"^[A-Za-z_]\w*=", words[0]) or words[0] in WRAPPERS):
            wrapped = words[0] in WRAPPERS
            words = words[1:]
            while wrapped and words and re.match(r"^(-.*|\d+(\.\d+)?[smhd]?)$", words[0]):
                words = words[1:]
        if not words:
            continue
        name = os.path.basename(words[0])
        if name == "cd" and len(words) > 1 and "$" not in words[1]:
            cwd = os.path.normpath(os.path.join(cwd, os.path.expanduser(words[1])))
        elif name == "eval" and depth < 3:
            yield from commands(" ".join(words[1:]), cwd, segments, depth + 1)
        elif name in SHELLS and depth < 3:
            script = next((words[i + 1] for i, word in enumerate(words[:-1]) if re.match(r"^-[a-z]*c$", word)), None)
            if script:
                yield from commands(script, cwd, segments, depth + 1)
        else:
            yield cwd, [name] + words[1:]


def git_push(cwd, args):
    """The folder a git command pushes from, or None when it pushes nothing."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-C" and i + 1 < len(args):
            cwd = os.path.normpath(os.path.join(cwd, os.path.expanduser(args[i + 1])))
        i += 2 if args[i] == "-C" or args[i] in GIT_VALUE_OPTS else 1
    if i >= len(args) or args[i] not in ("push", "send-pack") or {"-n", "--dry-run"} & set(args[i + 1:]):
        return None
    return cwd


def glab_writes(args):
    """Does a glab command change anything on GitLab? What is not known as a read counts as a write."""
    words, i = [], 0
    while i < len(args):
        if args[i] in ("-R", "--repo", "-g", "--group") and not words:
            i += 1
        elif not args[i].startswith("-"):
            words.append(args[i])
        i += 1
    if not words or words[0] in HARMLESS or {"-h", "--help"} & set(args):
        return False
    if words[0] != "api":
        return len(words) > 1 and words[1] not in READS
    line = " ".join(args)
    method = re.search(r"(?:^| )(?:-X ?|--method[ =])([A-Za-z]+)", line)
    if "graphql" in words:
        return "mutation" in line or "--input" in line
    if method:
        return method[1].upper() not in ("GET", "HEAD")
    return bool(re.search(r"(?:^| )(?:-[fF]|--field|--raw-field|--input|--form)", line))


def common_dir(cwd):
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    done = subprocess.run(["git", "-C", cwd, "rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel"],
                          capture_output=True, text=True, env=env, timeout=10)
    return done.stdout.splitlines() if done.returncode == 0 else []


def read(path):
    try:
        with open(path, encoding="utf-8") as file:
            found = json.load(file)
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def counts(saved):
    """Is this claim live, or lost by a session that still runs?"""
    if saved.get("state") != "LOST":
        return saved.get("state") != "RELEASED"
    try:
        owner = saved["owner"]
        # Installed, the scripts are in bin/; in super-board's own repo in scripts/.
        since = load("../bin/super-board-forge-lock.py", "../scripts/super-board-forge-lock.py").started(owner["pid"])
        return since in ("", owner["started"])
    except Exception:
        return False  # not a journal of ours, or no lock script here: that must not block a clone for ever


def claims(cwd):
    """The claims of this clone that count, by name, when a board here is shared."""
    where = common_dir(cwd)
    if len(where) < 2:
        return []
    found = [read(path) for path in glob.glob(os.path.join(glob.escape(where[0]), "super-board/locks/*.json"))]
    live = sorted({"#%s" % saved["claim"].get("iid") for saved in found
                   if isinstance(saved.get("claim"), dict) and counts(saved)})
    boards = {root: glob.glob(os.path.join(glob.escape(root), ".claude/super-board/configs/*.json")) for root in (os.path.dirname(where[0]), where[1])}
    shared = any((read(path).get("distributed") or {}).get("enabled") is True for paths in boards.values() for path in paths)
    return live if shared else []


def check(command, cwd):
    """None when allowed, else the reason."""
    if not re.search(r"\b(?:push|send-pack|glab)\b", command):
        return None
    for folder, words in commands(command, cwd, splitter()):
        if words[0] == "git":
            folder = git_push(folder, words[1:])
        elif words[0] != "glab" or not glab_writes(words[1:]):
            continue
        held = claims(folder) if folder else []
        if held:
            return ("Blocked: this clone holds the claim of %s, or lost it while its session runs on, on a board that several machines share. A raw %s would "
                    "write without checking that the claim is still yours.\n"
                    "Use the forge CLI with the claim's own config instead:\n"
                    "  .claude/bin/super-board-forge.py change push --worktree <folder> --config <claim config>\n"
                    "(`super-board-forge.py --help` lists the other writes.) If this really is intended, ask the user to "
                    "run it in their own terminal, or to start Claude Code with SB_ALLOW_RAW_PUSH=1."
                    % (", ".join(held), "git push" if words[0] == "git" else "glab write"))
    return None


def main():
    try:
        if os.environ.get("SB_ALLOW_RAW_PUSH") == "1":
            return
        payload = json.loads(sys.stdin.read() or "{}")
        command = (payload.get("tool_input") or {}).get("command")
        if not isinstance(command, str):
            return
        reason = check(command, payload.get("cwd") or os.getcwd())
        if reason:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                     "permissionDecision": "deny",
                                                     "permissionDecisionReason": reason}}))
    except Exception:
        pass  # a broken guard must never block unrelated work


if __name__ == "__main__":
    main()
