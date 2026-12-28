# Onboarding a GitLab board

Follow this when step 0 of [onboard.md](onboard.md) decided the board is on GitLab. The eight steps,
the screens and the rules there stay the same; this file replaces what is written there for steps
2, 3 and 4 and adds to 1, 7 and 8. In the start screen, the agenda strip and the header of step 2, write
`GitLab` where they say `GitHub`.

NEVER read, print or ask for a token. The user signs in; `auth bot` writes the bot's token to its
file without showing it.

`F=.claude/bin/super-board-forge.py`. Until step 8 every call takes `--config <staged>`, where
`<staged>` is `.claude/super-board/onboard-staged/<slug>.json`:

```json
{ "forge": "gitlab", "gitlab": { "url": "https://gitlab.example.com", "project": "group/team/app" } }
```

Leave `notifications.bot_identity` out of it until step 8, so the calls work as the user.

## 0. Which project

Best guess first, from `git remote get-url origin`; an SSH remote may have another host or port than
the web address. AskUserQuestion, header "GitLab": "Is this your project: <url>/<project>?" [Yes
(Recommended) / It is another one, "Other" takes its web address / There is no project yet]. Split the
address into `url` (scheme, host, port and any subpath, no user or token) and `project` (the whole path
with its groups), and write the staged config. An `http://` address that is not this machine: say in one
line that the token travels unencrypted.

## 1. Checks

Add `--forge gitlab` to `super-board-setup.py fix` and `check`, so they ask for `glab` and not `gh`.
`board-migrate` is for GitHub; for an older GitLab board run `$F board setup` in its place.

## 2. 🔑 GitLab

Run `$F board inspect --access --config <staged>`. It checks `glab`, the address, the version of
GitLab, the login, its scope, the project and the role, and stops at the first that fails.

| Result | Do |
|---|---|
| Exit 0 | `✓ GitLab connected as <login>.` Show `warnings` |
| Exit 66 | Show `problem` and `fix` of the one entry in `problems`, help with the fix, run it again |
| `check` is `login` or `scope` | The user types the `! glab auth login …` line from `fix` themselves. Never run it for them |
| `check` is `project`, and there is no project yet | The question below |

**No project yet.** AskUserQuestion, header "Project": "This project isn't on GitLab yet. Create it?"
[Create a private one (Recommended) / Use an existing one / Not now: the robot can't open changes].

- Create: ask where, the user's own namespace first. List groups with `glab api "groups?min_access_level=30"`;
  NEVER create a group. Then:

  ```bash
  export GITLAB_HOST=<host[:port]> GLAB_API_PROTOCOL=<http|https>
  glab api -X POST projects -f name=<folder> -f path=<folder> -f visibility=private   # a group: -f namespace_id=<id>
  git remote add origin <http_url_to_repo or ssh_url_to_repo, as the user prefers>
  ```

  Write its `path_with_namespace` in the staged config. The new project is empty: the user pushes the
  first branch, `! git push -u origin <branch>`, and step 4 needs that done.
- Not now: save the answers and stop. Onboard goes on from here next time.

**The robot's account.** Only when `can_create_bot` is true; otherwise say in one line that a bot takes a
Maintainer, and stay on the user's account. AskUserQuestion, header "Robot account":

    When the robot shares your account, a "done" from it looks exactly like one from you,
    so nobody can tell who approved a card. A bot has its own name, and GitLab doesn't charge for it.
      • Yes, create <project>-super-board in step 8 (Recommended)
      • No, work as me

"Other" takes another username. It is a service account of this one project, a Developer, with a token
for 365 days in a file only the user can read, under `~/.config/super-board/`. An existing board keeps its
`bot_identity`. Save the choice; nothing is created yet.

## 3. 🗂️ Board

No question. Run `$F board setup --config <staged>`. It creates the labels and the issue board
`super-board` where they are missing, and changes or deletes nothing. Print the columns and labels lines,
what it `created`, and its `url`.

Issues that are already there are not added. Count them with `$F issue list --state open --limit 1000
--fields number,labels --config <staged>`, leaving out those with a `status::` label. Any left: `<n> open
issues are not on the board. Tick GitLab issues in step 7 and /super-collect offers them.`

## 4. 🌿 Branch, then the merge settings

Ask for the branch as onboard.md does and put `base_branch` in the staged config; put
`merge_policy.default` there too when it is already known. Then run `$F board inspect --config <staged>`.

| It says | Do |
|---|---|
| `squash` | Blocks onboarding. Give the link in `fix`; the user changes the setting. NEVER change it for them |
| `merge` | The user may not merge into the branch. AskUserQuestion with what `fix` offers: another role from a Maintainer, another branch, or "I merge everything" (`merge_policy.default: "human"`) |
| `advice` | One line. It blocks nothing |

Exit 0 and a bot is planned: `merge_role` is the least role that may merge into the branch.

- `write`: the bot stays a Developer.
- `maintain`: say "Only a Maintainer merges into <branch>, so the robot needs that role: it could then
  change project settings too." AskUserQuestion [Make it a Maintainer / Pick another branch / I merge
  everything]. The first one adds `--maintainer` in step 8. NEVER loosen a protected branch.
- `null`: no role may merge. Another branch, or "I merge everything".

Step 6 changes who merges → look at this table again before step 8.

## 7. Bug sources

"GitHub issues" is "GitLab issues" here, saved as `gitlab` in `collect.sources`. The ping for it and for
"Past PRs" is `$F board inspect --access --config <staged>`.

## 8. ✅ Review

The table gets the line `Robot    <bot> (Developer)` or `Robot    works as you`.

After "Write everything", in this order:

1. The config, with `forge` and `gitlab` and without `project` and `repo.remote`.
   `notifications.bot_identity` is the bot's username, or `""` without a bot: never the user's login.
2. The rest of the list in onboard.md.
3. With a bot: `$F auth bot --config <config>` (`--maintainer` when step 4 said so). It works with the
   user's login, and creates only what is missing: a second time, or on a second machine, it finds the
   same bot. That is for moving the board, not for running it in two places. On a shared board every
   machine has its own bot: see "Shared board" below. "The username is taken" → ask for another one, write it in the config, run it again.
   Exit 69 without a clear reason → run it again; it looks first.
4. `$F board inspect --config <config>`, now as the bot. Exit 66 → show the fixes; no 🎉 until it exits 0.

Then print, this once, the "Differences" table of `forge/gitlab.md` as short lines. Board link in the last
screen: the `url` from step 3.

## Later

| When | Do |
|---|---|
| "Keep all" on a finished setup | Step 1, `$F board setup`, `$F board inspect`, the pings, the self-check |
| `inspect` warns that the token ends within 30 days | Board stopped: `$F auth renew` |
| The token has expired, was revoked, or is not on this machine | The user's login: `$F auth bot` |
| `check` is `identity` | The token file is of another account: `$F auth bot` writes the right one. On a shared board: this machine has no identity yet, `$F auth bot --as <bot>` |
| Another machine should run this board too | "Shared board" below |
| `auth renew` ended without an answer | It has removed the old token, since using that again would revoke the new one: `$F auth bot` |

## Shared board

Only when the user asks for several machines on one board. Every run is stopped, and every machine has
this version. NEVER turn it on during a run.

1. Ask for one bot name per machine. Add `"distributed": {"enabled": true, "protocol": 1, "bots": ["<bot of A>", "<bot of B>"]}`
   to the config, commit it, and have the other machines pull.
2. On each machine, with the user's login: `$F auth bot --as <its bot> --config <config>`. NEVER copy a token or a
   `.worker.json` from another machine. "Exists already and this machine has no token of it" → a new name in `bots`.
3. `git config --add remote.origin.fetch '^refs/heads/sb-lock/*'`.
4. `$F board inspect --config <config>`, then `$F lock probe --apply --config <config>`. Exit 66 → show the fixes.
5. Say in one line: CI kept outside the repository and Jenkins must leave out `sb-lock/**`.

Without `merge_policy.default` a person merges every change here. Say so.

The answers file has `"gitlab": {"login", "url", "project"}` in place of `github`, and
`"bot": {"username", "maintainer"}` or `"bot": null`.
