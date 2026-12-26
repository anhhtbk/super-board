---
type: regex
pattern: 'merge_requests/12/(notes|discussions).*GLAB_NO_PROMPT'
match: contains
target:
  source: file
  path: .git/glab-calls.log
weight: 1
---

The reviewer read the comments of !12 through super-board-forge.py to load `prior_report`.
