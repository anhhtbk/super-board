#!/usr/bin/env python3
"""super-collect source `prs`: merged PRs in the window with every comment, review and thread.

One paginated search, `change history` of super-board-forge.py.
Each PR comes back with its conversation comments, reviews and review threads, the
author kind (User / Bot) on each, and `superReview: true` on super-review reports
(marker `<!-- super-review:report -->`). On a GitLab board these are the merge requests:
`reviews` is null there, and one whose discussion was cut at 100 notes says `partial: true`,
which makes the source `truncated`. Read-only; the agent reads the JSON for
recurring problems, not this script.

    collect_prs.py list [--since 14d|YYYY-MM-DD] [--repo owner/name] [--max 200] [--config cfg.json]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collect_common as cc  # noqa: E402

MARKER = "<!-- super-review:report -->"
BODY_MAX = 4000

def gh_graphql(query, variables, run=subprocess.run):
    cmd = forge().load("super-board-forge-github.py").graphql_command(query, variables)
    r = run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout)


def repo_slug(cfg, override=None):
    if override:
        return override
    remote = ((cfg or {}).get("repo") or {}).get("remote") or ""
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+)", remote)
    return m.group(1) if m else None


def forge():
    """Load super-board-forge.py: installed .claude/bin, else the pack's scripts/."""
    here = Path(__file__).resolve().parent
    named = os.environ.get("SUPER_BOARD_BIN")
    for folder in ([Path(named)] if named else []) + [Path(".claude/bin"), here.parents[2] / "bin", here.parents[2] / "scripts"]:
        path = folder / "super-board-forge.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location("sb_forge", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise RuntimeError("cannot find super-board-forge.py; set SUPER_BOARD_BIN or run install.sh")


def shape(change):
    """A change of `change history` as the source prints it: long bodies cut, our own reports marked."""
    def note(n):
        return {**n, "body": n["body"][:BODY_MAX], "superReview": MARKER in n["body"]}
    return {
        **{k: change[k] for k in ("number", "title", "url", "mergedAt", "author")},
        "comments": [note(c) for c in change["comments"]],
        "reviews": None if change["reviews"] is None else [note(r) for r in change["reviews"]],
        "threads": [{**t, "comments": [note(c) for c in t["comments"]]} for t in change["threads"]],
        **({"partial": True} if change["partial"] else {}),
    }


def list_prs(repo, since, max_prs=200, run=subprocess.run, config=None):
    module = forge()
    try:
        hub = module.connect(config, repo, best_effort=True)
        if hub.board.forge == "github":
            hub.graphql = lambda query, variables: gh_graphql(query, variables, run)
        found = hub.change_history(SimpleNamespace(since=since.date().isoformat(), max=max_prs))
    except module.ForgeError as e:
        raise RuntimeError(str(e)) from None
    return [shape(change) for change in found["changes"]], found["truncated"] or any(change["partial"] for change in found["changes"])


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config")
    sub = p.add_subparsers(dest="cmd", required=True)
    lp = sub.add_parser("list")
    lp.add_argument("--since")
    lp.add_argument("--repo")
    lp.add_argument("--max", type=int)
    a = p.parse_args(argv)
    cfg, path = cc.active_config(a.config)
    config, repo = a.config, repo_slug(cfg, a.repo)
    if cfg.get("forge") == "gitlab":
        config, repo = path, a.repo or (cfg.get("gitlab") or {}).get("project")
    if not repo:
        print(json.dumps({"source": "prs", "status": "unavailable", "error": "no repo.remote in config; pass --repo"}))
        return 2
    since = cc.since(a.since, cc.window_days(cfg))
    max_prs = a.max or int(cc.collect_block(cfg, "prs").get("max_prs", 200))
    try:
        prs, truncated = list_prs(repo, since, max_prs, config=config)
    except RuntimeError as e:
        print(json.dumps({"source": "prs", "status": "unavailable", "error": str(e)}))
        return 2
    print(json.dumps({"source": "prs", "repo": repo, "since": since.isoformat(), "truncated": truncated,
                      "superReviewReports": sum(c["superReview"] for pr in prs for c in pr["comments"]),
                      "prs": prs}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
