# One board, several machines

Several people can run super-board on the same GitLab board at once, each on their own machine with
their own bot. A card is worked on by one machine at a time. It is off by default, and a board that
does not turn it on works as before: from one place at a time.

GitLab only, with the Claude Code workflow. There is no server and no database: a lock is a branch in
the project's own repository, `sb-lock/v1/issue-<n>` for a card and `sb-lock/v1/merge-<hash>` for a
target branch during a merge. Why: [ADR 0004](adr/0004-gitlab-shared-board-lock-is-a-git-ref.md).

Below, `F=.claude/bin/super-board-forge.py` and `CFG=.claude/super-board/configs/<slug>.json`.

## Turn it on

Do this with every run stopped, on every machine. An older super-board does not know the locks and
would clear the claims of the others, so update all machines first.

**Once, in the config.** Add the block, name one bot per machine, commit and push:

```json
"distributed": { "enabled": true, "protocol": 1, "bots": ["app-bot-anna", "app-bot-ben"] }
```

| Key | Default | Rule |
|---|---|---|
| `heartbeat_seconds` | 120 | At least 30. How often a machine renews its locks |
| `stale_after_seconds` | 600 | At least 3 heartbeats. After this a lock is shown as stale. It is never taken over by itself |
| `auto_takeover` | `false` | No other value is accepted |
| `bots` | | The bot of every machine. Never one bot on two machines |

It also needs `worker_backend: "workflow"`, host `claude`, `max_workers` of 1 or more (per machine,
all its clones of the project together) and `notifications.bot_identity`. Without
`merge_policy.default` a person merges every change; `"auto"` lets the robot merge.

**Machine A.** In its clone, signed in to `glab` as a Maintainer:

```bash
git pull
python3 $F auth bot --as app-bot-anna --config $CFG     # makes the bot, its token and this machine's identity
git config --add remote.origin.fetch '^refs/heads/sb-lock/*'
python3 $F board inspect --config $CFG                  # exit 66 names what is wrong and the fix
python3 $F lock probe --apply --config $CFG             # makes, renews and deletes one lock
```

**Machine B.** The same in its own clone, with its own bot: `--as app-bot-ben`. Then both start
`/super-board run`.

- `auth bot` takes `--maintainer` when only a Maintainer may merge into the target branch.
- The token and the identity are in `~/.config/super-board/`. NEVER copy them to another machine. A new
  machine gets a new bot name; a bot whose token is not on this machine is refused.
- The `^refs/heads/sb-lock/*` line keeps the lock branches out of a plain `git fetch`. It needs git
  2.31, as the board does.
- A good probe prints `{"applied": true, "state": "RELEASED", "name": "probe-…", "steps": ["create", "read", "renew", "delete"]}`.
  Without `--apply` it only lists the steps.

**Add a machine later:** between runs, add its bot to `bots`, commit, pull everywhere, then the steps
of machine B. **Remove one:** stop it, see that it holds no lock, take its bot out of `bots`, and
revoke the bot's tokens in GitLab.

## Keep CI off the lock branches

A lock push is a normal branch push and carries no `ci.skip`. Its commit has no files, so a
`.gitlab-ci.yml` in the repository is not in it. A pipeline can still start when the CI config is kept
outside the repository or comes from Auto DevOps, and a webhook or a Jenkins job sees every push.
Leave `sb-lock/**` out there. These samples come from the documentation of each tool and were not tried:

```yaml
workflow:
  rules:
    - if: $CI_COMMIT_BRANCH =~ /^sb-lock\//
      when: never
    - when: always
```

| Jenkins job | Setting |
|---|---|
| Multibranch pipeline | Filter by name (with wildcards), exclude `sb-lock/*` |
| Git plugin, branch specifier | `:^(?!origin/sb-lock/).*` |
| GitLab plugin, filter by regex, source branch | `^(?!sb-lock/).*` |

A `workflow:` you already have keeps its own rules: add only the first one, at the top. A push rule or
protected-branch pattern that matches `sb-lock/*` must let the bots push, force push and delete;
`lock probe --apply` shows whether it does.

## Who holds what

`/super-board status` has a section for it, the same on every machine:

```
▎Locks  (every machine)
   🔒 #101   build    this machine    held 12m · seen 20s ago
   🔒 main   merge    worker 1a2b3c4d held 3h · seen 3h ago · stale
```

`python3 $F lock list --config $CFG` gives the same as JSON, `[]` when nothing is locked.
`lock inspect --issue 101` or `--target main` gives one entry:

```json
{"name": "issue-101", "state": "BUSY", "oid": "41b99e49…", "stale": true, "handle": null, "reason": "",
 "claim": {"v": 1, "kind": "issue", "project_id": 16, "worker_id": "71902ba3-…", "run_id": "59b60712-…", "claim_id": "13392244-…",
           "bot_id": 3, "stage": "build", "seq": 0, "created_at": "2026-01-01T00:00:00Z", "heartbeat_at": "2026-01-01T00:00:00Z", "iid": 101}}
```

`stale` means that nobody renewed the lock for `stale_after_seconds`. The machine may be off, asleep or
without network. It proves nothing, so no machine takes a stale lock.

## Machines that are not the same

A ticket can name the keys, tools and addresses its work needs, in the `Needs:` line of its Context.
`/super-board lint` proposes it. Each machine checks it before it takes a card: keys in its own dotenv
file or environment, tools on its `PATH`, addresses with one request.

A machine that lacks something leaves the card where it is and reports it as `lacking`. The card stays
free for a machine that has it. When every machine reports the same card, install what is missing on
one of them. A ticket without the line can be taken by any machine.

## A machine died

If the machine can still be used, run `/super-board stop` there: it saves the work and gives the
cards back. Otherwise a Maintainer does this from another machine of the board:

1. **Make sure the old machine cannot write any more.** Switch it off, or revoke every token of its bot
   in GitLab. A laptop that wakes up later still has its token.
2. Wait until the lock is `stale`, and take its `oid` from `lock inspect`.
3. Look first. This changes nothing:

   ```bash
   python3 $F lock recover --issue 101 --expected-oid <oid> --reason "laptop lost" --config $CFG
   ```

   It prints the issue, the change, the last checkpoint, and:

   ```json
   {"applied": false, "name": "issue-101", "remove": ["app-bot-ben"],
    "plan": ["put a recovery claim in the place of 41b99e49…, or stop when it changed", "take app-bot-ben off #101",
             "leave a note on #101", "give the lock back. Branches and changes stay as they are"],
    "attention": ["there is no open change and no checkpoint: what the old machine did not push is only there"],
    "next": "When worker 71902ba3-… is switched off or cut off from GitLab, and nothing it sent is still under way: …"}
   ```

4. Read `attention`, then run the command in `next`. It adds
   `--old-worker-stopped <worker_id> --apply`: your word that step 1 is done. `--column <name>` also moves
   the card, for example to `Done` when its change is already merged.

It ends with `"applied": true, "removed": ["app-bot-ben"], "lock": "RELEASED"`. The next run of any
machine goes on from the branch and the change that are there.

| It says | Do |
|---|---|
| Exit 11: not stale yet, or another lock of that run is fresh | The machine may be alive. Wait, or go and look |
| Exit 11: the merge lock of this issue is still there | Recover `--target <branch>` first, then the issue |
| Exit 11: GitLab is merging the change | Wait until GitLab is done |
| Exit 11: the lock changed or is gone | Look again with `lock inspect` |
| Exit 66: a bot's login, or no Maintainer | Sign in to `glab` as yourself |
| Exit 79: the claim cannot be read | Another version wrote it, or it is damaged. `recover` cannot help. Once you know its owner is stopped, delete that branch in GitLab by hand |
| It fails after the lock was swapped | The message names the recovery claim. Recover that one |

## Turn it off, or go back to an older version

1. Stop every machine with `/super-board stop`.
2. `lock list` must print `[]`. Recover what is left now: with `enabled: false`, `lock list` still works
   but `lock recover` exits 66.
3. Set `enabled` to `false`, and `notifications.bot_identity` to the bot of the machine that goes on.
   Commit, and pull on every machine.
4. Run the board from that one machine only. A card that still has another bot as assignee is left
   alone: unassign it.
5. Only then install an older version, if that is the plan. It ignores the locks.

If it was turned off while locks exist, nothing reads them any more. Stop everything, turn it on again,
and start from step 2.

## Which backends work

| Backend | On a shared board |
|---|---|
| Claude Code workflow (`worker_backend: "workflow"`) | ✅ |
| `claude -p` runner | ❌ exit 78 before it claims anything |
| Codex wave or lane | ❌ exit 78 before it claims anything |
| OpenCode | ❌ has no lanes of its own |
| A lane started by hand (`/super-build 12`), `/ui-refine-loop` | ❌ holds no claim, so the forge module refuses its writes |
| A GitHub board | ❌ exit 66 |

## Limits

| Limit | What it means for you |
|---|---|
| A person merges with the web button, or `glab` | No lock is asked. Do not merge by hand while a gate runs on that branch |
| Raw writes | A hook stops `git push` and writing `glab` calls in Claude Code while this clone holds a claim, or has lost one whose session is still open. It catches slips: a script, another terminal or a call it cannot read gets past it. `SB_ALLOW_RAW_PUSH=1` turns it off |
| A lock is lost, or the process that renews it dies | Every write through the forge module is refused from then on. The lane agent is told to stop, not killed: it lives inside your Claude session and may go on with local work until its next forge call |
| Two moves between a look and a write | A card that left a column and came back to it looks unchanged to `--from` |
| A push that arrives after its machine gave up on it | It can leave a lock without an owner. It turns stale; recover it |
| Two machines find the same bug | Both can file it. Creating an issue takes no lock |
| Uncommitted work, or a Claude session that died | The card keeps its lock. Commit or discard, then run `finish` or `stop` on that machine |
| Virtual machines cloned with the same hardware id | A copied identity is not noticed until both hold a lock as the same bot. Give each clone its own bot |
| SHA-1 repositories only | A repository in SHA-256 format does not work |
| GitLab did not answer a write | When nobody can tell whether it was done, that run halts, or that card stops with its lock kept. A person looks |
| A merge without an answer | Both locks stay, `claim merge-end` refuses with 79, and it is never sent twice |
| All cards merge into `base_branch` | One merge at a time. A card that finds it busy waits in Review for the next wave |
| Migrations | The gate never runs one on a shared board: exit 8 with the command for a person |
| Clocks | `stale` compares clocks of two machines. Keep them in sync |

It has been tested offline only, not against a real GitLab: [evidence](gitlab-forge/distributed-evidence.md).
