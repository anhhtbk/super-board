#!/usr/bin/env python3
"""List a wayfinder map's tickets: frontier, claimed, blocked, closed."""
import pathlib
import re
import sys


def read(path):
    head = path.read_text(encoding="utf-8").split("---")[1]
    meta = {}
    for line in head.strip().splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    meta["blocked_by"] = re.findall(r"[\w.-]+\.md", meta.get("blocked_by", ""))
    return meta


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: frontier.py <map>")
    tickets_dir = pathlib.Path(__file__).parent / sys.argv[1] / "tickets"
    tickets = {p.name: read(p) for p in sorted(tickets_dir.glob("*.md"))}
    for name, meta in tickets.items():
        open_blockers = [b for b in meta["blocked_by"] if tickets[b]["status"] != "closed"]
        if meta["status"] == "closed":
            state = "closed"
        elif open_blockers:
            state = "blocked"
        elif meta.get("assignee"):
            state = "claimed"
        else:
            state = "FRONTIER"
        label = meta["label"].split(":")[-1]
        print(f"{state:9} {label:9} {name}  {meta['title']}")


if __name__ == "__main__":
    main()
