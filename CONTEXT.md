# super-board

super-board runs coding agents over the cards of a project board, from a ready issue to a merged change.

## Language

**Forge**:
The service that holds a project's repository, issues, changes and board, such as GitHub or GitLab.
_Avoid_: Host, provider, platform

**Host**:
The agent CLI that super-board runs in, such as Claude Code, Codex or OpenCode.
_Avoid_: Using "host" for a forge or its server

**Change**:
A branch proposed for merging, together with its review and discussion. GitHub shows it as a pull request, GitLab as a merge request.
In the skills' instructions to agents, "PR" is an accepted synonym for a change on any forge.
_Avoid_: MR, or "PR" elsewhere, except when naming what one specific forge shows

**Card**:
An issue that has been put on the board. An issue nobody has put there is not a card, even when it is open.
_Avoid_: Using "card" for every issue in the project

**Column**:
The one stage a card is in: Backlog, Ready, Building, QA, Review, Blocked or Done.
_Avoid_: Status, list, lane

**Done**:
The column for finished cards: the change was merged, or the card was dropped. An open issue is never Done.

**Approval**:
A trusted person's go-ahead for one exact version of a change, given in answer to a request that names that version. A newer version needs a new approval.
_Avoid_: Using "approval" for GitLab's Approve button or a GitHub approving review

**Claim**:
The bot's hold on a card while a run works on it, so no other run takes the same card. A card a person has assigned to themselves is not claimed; it is theirs, and the board leaves it alone.
_Avoid_: Lock, mutex, or "claim" for a person's own assignment

**Dropped**:
Closed on purpose without being delivered, because it is out of scope or will not be done.
_Avoid_: Skipped, not planned

**Recurrence**:
A problem found again after the card for it was closed as delivered. It gets a new card that names the old one.
_Avoid_: Duplicate (that is a problem whose card is still open), or "recurrence" for a dropped card

**Bot**:
An account on the forge that super-board acts as and that belongs to no person. A bot can never give an approval.
_Avoid_: Robot account, second account, machine user
