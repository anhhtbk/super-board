# On GitLab, approval is a `done` comment, not the Approve button

A person approves a change on GitLab by replying `done` to a request that names the exact commit and scope, the same as on GitHub. GitLab's Approve button does not count, even though it is what GitLab users will reach for first. On the free tier an approval does not block a merge, so the button carries no guarantee that super-board could rely on.

## Considered Options

- **Count the Approve button.** Rejected: it does not answer a request that names the commit and scope, which is what makes an approval valid here.
- **Accept either signal.** Rejected: two signals with different guarantees make it unclear what was approved.

## Consequences

- When someone has pressed Approve but there is no `done`, the merge gate says so, so the person knows what is missing.
- Only a person whose role lets them merge into the target branch can approve, and never a bot account.
- When super-board shares an account with a person, its comments cannot be told apart from theirs. That is why onboarding recommends a bot.
