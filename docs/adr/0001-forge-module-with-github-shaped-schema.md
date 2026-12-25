# One forge module, with GitHub's field names as the shared schema

super-board must run on GitLab as well as GitHub without breaking GitHub. Every script, skill and hook that touches a board's forge goes through one module, `super-board-forge.py`, whose verbs name what super-board needs (`card move`, `change merge`), with one adapter per forge. The data it returns keeps the GitHub field names the kit already reads (`number`, `body`, `headRefOid`, `state: OPEN`), and the GitLab adapter translates into them.

## Considered Options

- **Two parallel script sets, picked by config.** Rejected: wave planning, the merge gate and dedupe have nothing to do with the forge, and two copies would drift.
- **Teach the existing helpers to translate `gh` arguments to `glab`.** Rejected: it means emulating `gh`'s `--json`, `--jq` and GraphQL syntax.
- **A new neutral schema that both adapters translate into.** Rejected: cleaner names, but every shared reader and fixture would change along with the GitHub path.

## Consequences

- Moving a caller onto the module must not change the `gh` commands it emits, so the existing fake-`gh` tests prove the move is safe.
- `super-board-card.sh` and `super-board-github-read.py` stay as internals of the GitHub adapter. New code does not call them.
- A field GitLab has no equivalent for, such as `stateReason`, is `null`, never a made-up value.
- There is no raw API verb. A missing operation becomes a new verb.
