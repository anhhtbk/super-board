#!/usr/bin/env python3
"""Read-only, head-bound human approval shared by the planner and merge gate.

A trusted request pins the code and human steps BEFORE a human replies `done`.
Labels only describe UI state. They never authorize a merge. No writes to the forge.
"""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
from datetime import datetime
import hashlib
import json
import re
import subprocess
import sys
from types import SimpleNamespace

sys.dont_write_bytecode = True  # a run needs a clean tree
_spec = importlib.util.spec_from_file_location("forge", Path(__file__).with_name("super-board-forge.py"))
forge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(forge)

PREFIX = "approval-request: "
SHA = re.compile(r"[0-9a-f]{40}\Z")
SCOPE = re.compile(r"[0-9a-f]{64}\Z")
BLOCK = re.compile(r"Reason tag:[^\n]*🙋|^approval-request:", re.M)
DONE = re.compile(r"\s*done[.!]?\s*\Z", re.I)
WRITERS = ("write", "maintain", "admin")


def scope_for(plan):
    # Exclude UI-only `done`; a label change must not change what was approved.
    relevant = {key: plan.get(key, []) for key in ("human", "migrations", "run", "needs_you")}
    return hashlib.sha256(json.dumps(relevant, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def request_for(repo, pr, head, scope):
    return {"repo": repo.lower(), "pr": int(pr), "head": head, "scope": scope}


def marker(request):
    return PREFIX + json.dumps(request, sort_keys=True, separators=(",", ":"))


def parse_request(comment):
    lines = [line for line in (comment.get("body") or "").splitlines() if line.startswith(PREFIX)]
    if len(lines) != 1:
        return None
    try:
        value = json.loads(lines[0][len(PREFIX):])
        if (not isinstance(value, dict) or not isinstance(value.get("repo"), str)
                or not re.fullmatch(r"[^/\s]+(?:/[^/\s]+)+", value["repo"])
                or type(value.get("pr")) is not int or value["pr"] < 1
                or not SHA.fullmatch(value.get("head", ""))
                or not SCOPE.fullmatch(value.get("scope", ""))):
            return None
        return value
    except (ValueError, TypeError):
        return None


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("missing comment timestamp")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("comment timestamp lacks timezone")
    return result


def trusted_blocks(comments, permission):
    result = []
    for block in comments:
        if not BLOCK.search(block.get("body") or ""):
            continue
        user = block.get("user") or {}
        if not user.get("login") or user.get("type") not in ("User", "Bot"):
            raise ValueError("requester identity could not be verified")
        if permission(user["login"]) in WRITERS:
            result.append(block)
    return result


def validate(comments, expected, permission, approvers=WRITERS):
    """Pure verdict; permission(login) is a current repository permission lookup, and
    approvers the permissions whose `done` counts. A comment that answers another one
    names it in reply_to; where there are no such threads it has none."""
    def hold(why):
        return {"approved": False, "why": why}

    if not SHA.fullmatch(expected.get("head", "")):
        return hold("current PR head is unavailable")
    try:
        blocks = trusted_blocks(comments, permission)
        if not blocks:
            return hold("no request from a trusted repository collaborator")
        # Any later human block supersedes the old request, including one with
        # missing/malformed metadata. Equal-second requests are ambiguous: hold.
        latest_time = max(timestamp(c.get("created_at")) for c in blocks)
        latest = [c for c in blocks if timestamp(c.get("created_at")) == latest_time]
        if len(latest) != 1:
            return hold("ambiguous newest human request")
        request_comment = latest[0]
        request = parse_request(request_comment)
        if request is None or any(request.get(k) != v for k, v in expected.items()):
            return hold("the latest request does not cover the current code and human steps")
        if timestamp(request_comment.get("updated_at")) != latest_time:
            return hold("approval request was edited; post a fresh request")
        requester = request_comment.get("user") or {}
        if not requester.get("login") or permission(requester["login"]) not in WRITERS:
            return hold("requester authority could not be verified")
        if not isinstance(request_comment.get("source"), int) or not request_comment.get("id"):
            return hold("request identity is missing")
        for comment in comments:
            if (not comment.get("id") or not DONE.fullmatch(comment.get("body") or "")
                    or comment.get("source") != request_comment.get("source")):
                continue
            if comment.get("reply_to") not in (None, request_comment.get("id")):
                continue  # `done` to some other question
            created = timestamp(comment.get("created_at"))
            if created <= latest_time or timestamp(comment.get("updated_at")) != created:
                continue
            author = comment.get("user") or {}
            if (author.get("type") == "User" and author.get("login")
                    and permission(author["login"]) in approvers):
                return {"approved": True, "why": "trusted human confirmed the current request",
                        "request": request, "requestId": request_comment.get("id"),
                        "approvalId": comment.get("id"), "approver": author["login"]}
        return hold("waiting for a trusted human to comment done on the current request")
    except (ValueError, TypeError, KeyError):
        return hold("approval evidence is incomplete or unreadable")


class Evidence:
    """The evidence of one repository. An answer that is refused or incomplete is a
    ValueError, which never approves; a halted run stays a ForgeError."""

    read = None  # tests set it to answer in the forge's place

    def __init__(self, repo, config=None):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+", repo):
            raise ValueError("missing or invalid repository")
        self.repo = repo.lower()
        self.adapter = forge.connect(config, self.repo)
        self.permissions = {}

    def ask(self, verb, **arguments):
        if self.read:
            self.adapter.read = lambda args, kind="json", meta=None: (None, self.read(*args))
        try:
            return getattr(self.adapter, verb)(SimpleNamespace(**arguments))
        except forge.ForgeError as error:
            if error.code == forge.HALTED:
                raise
            raise ValueError(str(error)) from None

    def permission(self, login):
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:\[bot\])?", login):
            return None
        if login not in self.permissions:
            self.permissions[login] = self.ask("user_permission", login=login)["permission"]
        return self.permissions[login]

    def comments(self, number):
        return [dict(comment, source=number) for comment in self.ask("issue_comments", number=number)]

    def change_comments(self, number):
        # GitLab numbers issues and changes apart, so a change's source is negative.
        return [dict(comment, source=-number) for comment in self.ask("change_comments", number=number)]

    def pr(self, number):
        """(head, linked issues) of an open PR, read in one head-pinned snapshot."""
        change = self.ask("change_approval", number=number)
        if change["state"] != "OPEN" or not SHA.fullmatch(change["headRefOid"]):
            raise ValueError("PR is not open")
        return change["headRefOid"], set(change["issues"])

    def check(self, number, head=None, scope=None, issue=None):
        current_head, issues = self.pr(number)
        if issue is not None and issue not in issues:
            return {"approved": False, "why": "request issue is not linked to this PR"}
        if head is not None and current_head != head:
            return {"approved": False, "headChanged": True, "why": "PR head changed after review"}
        comments = []
        if self.adapter.one_numbering:
            issues = issues - {number}
        reads = [(issue, self.comments) for issue in issues] + [(number, self.change_comments)]
        for source, read in sorted(reads, key=lambda entry: entry[0]):
            comments.extend(read(source))
        expected = {"repo": self.repo, "pr": number, "head": current_head}
        if scope is not None:
            expected["scope"] = scope
        rule = self.ask("approvers", number=number)
        result = validate(comments, expected, self.permission, rule["roles"])
        if not result["approved"] and rule["pressed"]:
            result["pressed"] = rule["pressed"]
        return result


GitHub = Evidence  # the name from before GitLab


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--config", help="default: the project's own board")
    ap.add_argument("--pr", type=int)
    ap.add_argument("--head")
    ap.add_argument("--plan", help="JSON plan from merge-policy")
    ap.add_argument("--request", action="store_true", help="print a pinned request; no network or writes")
    ap.add_argument("--deps", action="store_true", help="enrich the dependency graph on stdin")
    args = ap.parse_args()
    if args.request:
        if not args.pr or not args.head or not SHA.fullmatch(args.head) or not args.plan:
            ap.error("request requires --pr, full --head and --plan")
        print(marker(request_for(args.repo, args.pr, args.head, scope_for(json.loads(args.plan)))))
        return
    if args.deps:
        graph = json.load(sys.stdin)
        github = Evidence(args.repo, args.config) if args.repo else None
        for entry in graph.values():
            entry["needsYouDone"] = False
            entry["approvalRefresh"] = False
            if not entry.get("needsYou") or github is None:
                continue
            try:
                comments = github.comments(entry["number"])
                blocks = trusted_blocks(comments, github.permission)
                latest = max(blocks, key=lambda c: timestamp(c.get("created_at"))) if blocks else {}
                request = parse_request(latest)
                if request is None or request["repo"] != github.repo:
                    continue
                result = github.check(request["pr"], head=request["head"], issue=entry["number"])
                entry["needsYouDone"] = result["approved"]
                entry["approvalRefresh"] = result.get("headChanged", False)
                entry["approvalWhy"] = result["why"]
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
                entry["approvalWhy"] = "approval evidence could not be verified"
        print(json.dumps(graph))
        return
    if not args.pr or not args.head or not args.plan:
        ap.error("check requires --pr, --head and --plan")
    try:
        result = Evidence(args.repo, args.config).check(args.pr, args.head, scope_for(json.loads(args.plan)))
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        result = {"approved": False, "why": "approval evidence could not be verified"}
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except forge.ForgeError as error:  # halted, or a config that cannot be used
        print(f"approval: {error}", file=sys.stderr)
        sys.exit(error.code)
