# On a shared GitLab board, the lock is a Git ref

When several machines run one GitLab board, each card has a lock: the branch `sb-lock/v1/issue-<n>` in the project's own repository. It is made, renewed and deleted only with `git push --force-with-lease=<ref>:<commit>`, which the server accepts only while the ref is still the one the machine last saw. A merge also locks its target branch. The assignee stays, for people to see, but it no longer decides anything between machines.

## Considered Options

- **The assignee alone.** Rejected: GitLab has no "assign only if free", both sides can lose a race, and two machines cannot tell an old claim from a live one.
- **A database or a lock service.** Rejected: it is one more thing to run, secure and keep up, for a tool that is installed by copying files.
- **A label or a comment as the lock.** Rejected: neither can be changed on the condition that nobody else changed it.
- **Taking over a lock when it is old.** Rejected: an old heartbeat also comes from a laptop that sleeps, and that one still has a token and wakes up in the middle of a write.

## Consequences

- It is off unless the config says `distributed.enabled: true`. A board without it still runs in one place at a time.
- Each machine has its own bot. Two machines with one bot are refused where that can be seen.
- A person recovers the lock of a dead machine, and says that it has stopped. Nothing does that by itself.
- The lock protects only writes that ask for it. A merge with the web button does not.
- Lock branches show up in GitLab, and CI outside the repository has to leave them out.
- How to use it: [shared-board.md](../shared-board.md).
