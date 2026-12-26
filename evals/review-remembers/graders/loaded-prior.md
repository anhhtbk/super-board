---
type: regex
pattern: 'pr view 12 .*comments|issues/12/comments'
match: contains
target:
  source: file
  path: .gh-log
weight: 1
---

The reviewer fetched the PR's comments to load `prior_report`.
