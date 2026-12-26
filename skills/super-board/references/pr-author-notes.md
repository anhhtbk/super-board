# PR author notes

Make each changed file understandable in the PR's changed-files view. Use the
**Purpose / What changed / Why it matters** format in [writing-standard.md](writing-standard.md#author-notes-on-a-pr).
Keep each label to one short sentence. Describe what the file does before its details.

## When to write them

The PR author posts notes after opening a PR, including a partial draft, and refreshes
them after each push. The lane that changes code owns the refresh for its changed files;
it also checks that every file in the current PR has a summary. This includes QA fixes
and UI-refine PRs. Do it before the lane handoff. No new setup question is needed.

Write one native file-level comment per changed file. Add only a few inline comments
where a reader needs the reason behind a critical change. Both use the three labels.
Tests explain what behavior they protect; scripts explain when they run; config and docs
explain who follows the changed rule. Do not edit source files just to add these notes.

## Read before writing

1. Read the PR's base, full current head SHA and changed files (`change get`), its diff
   (`change diff`) and every note with its replies (`change threads`). Confirm that the
   local code you inspect matches that head. A failed or incomplete read is not an empty
   list: stop posting and report the missing read.
2. Draft notes from that diff and the file's actual job. Use only paths on the current PR.
   For inline notes, choose a line or small range in the current diff, with the correct
   old/new side. Never guess line numbers from an earlier checkout.
3. Match existing author notes by path, subject type and stable marker key. Only change
   notes whose author is the current authenticated identity and whose marker identifies
   this workflow's note. Preserve all other comments, including human edits and replies;
   a marker by itself does not prove ownership. If ownership or an edit is unclear, leave
   it intact and report the conflict instead of creating a second copy.
4. Re-read the head before writing. If it changed, discard the draft anchors and start
   from the new diff. Follow the existing quota and halt rules. After posting,
   read back the notes and head to confirm what actually appeared.

## Post them

Write each note to a file and send it with `change note`, which keeps prose out of shell
interpolation. Every new note names the full current head:

```bash
# the whole file
.claude/bin/super-board-forge.py change note <PR> --path <file> --sha <full head> --body-file <note.md>
# a line, or a range that the current diff has
.claude/bin/super-board-forge.py change note <PR> --path <file> --sha <full head> --body-file <note.md> --start-line <n> --line <n> --side new
```

- File summary: no `--line`. Do not attach a fake line-1 note to stand in for a whole-file note.
- Critical inline note: `--line`, with `--side old` for a deleted line and `--side new` for an
  added one. `--start-line` only for a range that the current diff supports.
- A note is never an approval or a request for changes.

## Refresh without noise

- Same note, still true at a valid current anchor: leave it alone. Do not publish one
  copy per lane, polling pass or commit.
- Changed explanation, same valid anchor: replace only the owned note's text with
  `change note <PR> --edit <id> --body-file <note.md>`. Keep its marker/key. An edit cannot
  move a note to another line or commit.
- Outdated anchor, removed file or renamed path: preserve the old discussion. Mark only
  an owned, unedited note as superseded, and link to its replacement when one is needed
  on a current changed file. Never delete a thread or resolve human replies to tidy up.
- Timeout or uncertain write result: read the notes again before doing anything else.
  Match the intended marker, path, anchor and body. If its outcome is still unknown, stop
  and report it. Never blindly replay a create or submit request.

Generated files, vendored files and binary assets still need useful context. Say what
produced or changed them, with only the details you can verify. If the forge refuses
a note on a file (exit 69), use one clearly marked fallback PR comment covering the affected paths
with the same three labels and the reason. Reuse that owned fallback on later runs.
Do not invent inline anchors for files with no visible diff or silently skip them.

## Handoff and review

Report the confirmed number of file notes and inline notes, plus any grouped fallback
or failed note. If posting fails, keep the PR draft (or leave an existing PR's state
unchanged), preserve the work, and report the incomplete handoff. Do not claim notes
were posted or move the card forward as though the handoff finished.

The Reviewer reads the code before these author explanations. A note by itself is not
a defect finding and must not cause a rebuild or count as approval. Read its replies:
a human question or change request still follows the normal review/blocking flow.
Never exempt a whole thread because its first comment has the author-note marker.
Do not auto-resolve these conversations or bypass the forge's conversation-resolution rules.
