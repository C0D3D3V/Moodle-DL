---
name: worktree
description: Creates a git worktree for a Moodle-DL ticket inside the main checkout (.worktrees/t-035), on the ticket branch from main, with its own .venv and plan/, log/ and reference/ linked to the main checkout, so several agents can work in parallel without touching each other's files. Use it when several agents work at the same time, when the orchestrator starts a ticket, and when a worktree is listed or cleaned up.
argument-hint: [new T-xxx | status | list | rm T-xxx]
---

# Worktrees for parallel work

The script lives next to this file: `.claude/skills/worktree/worktree.sh`. It runs from any worktree and
finds the main checkout itself.

## What a worktree gets

| | Main checkout | Worktree |
|---|---|---|
| Directory | `Moodle-DL` | `Moodle-DL/.worktrees/t-035`, ignored by git |
| Branch | `main` | an existing `t-035-*` branch, otherwise `t-035-<first three words of the ticket file>` from the local `main` |
| `.venv` | its own | its own, from `uv sync --all-extras` (about a minute the first time) |
| `plan/`, `log/`, `reference/` | the real folders | symlinks to the main checkout |

Names that are not tickets (for example subagents with `isolation: "worktree"`) get the branch
`wt/<name>`.

Because `plan/` and `log/` are shared, two agents can write the same file. In parallel work only the
orchestrator writes `plan/STATUS.md`, `plan/ticket-index.md` and new ticket files; an implementing agent
writes only its own ticket file (see the `orchestrate` skill).

In the container (claude-box), start the box in the main checkout, never in a worktree. It mounts only the
folder it is started in, so from a worktree the links to `plan/`, `log/` and `reference/` lead nowhere.

## Workflow for a ticket

1. `.claude/skills/worktree/worktree.sh new T-035` from any checkout. If the session was started with
   `claude -w T-035`, the hook has done this already and the session sits in the worktree.
2. From now on work only in the worktree: absolute paths in `<main checkout>/.worktrees/t-035`, or `cd` there. Never
   change files in the main checkout or in another agent's worktree (the shared `plan/` and `log/`
   follow the rule above).
3. Gates, tests and the GUI run as usual (`uv run python scripts/ci.py`); they use the worktree's `.venv`.
4. Commit on the ticket branch as AGENTS.md section 6 says. The merge into `main` happens from the main
   checkout, one ticket at a time (`ticket-finish` or the orchestrator).

## Commands

```sh
worktree.sh new <name> [--base <ref>]   # create and set up; an existing directory is only set up again
worktree.sh setup [path]                # uv sync and symlinks again, for example after pyproject.toml changed
worktree.sh status                      # branch, commits ahead and behind main, open changes
worktree.sh list                        # all worktrees with branch and state
worktree.sh rm <name|path> [--force]    # remove the worktree; the branch stays
```

## Rules

- **`rm` only when the user or the orchestrator says so,** and only for a worktree whose branch is merged or
  whose work is committed. `rm` refuses with open changes; `--force` only on the user's explicit word.
- **Never delete a branch here.** After the merge, `git branch -d <branch>` (never `-D`) removes it.
- **Each worktree has its own local Moodle instance** (`tools/moodle_instance.py`, port from the ticket
  number); a reset or restore touches only that one. The Playwright MCP browser is shared by all agents of a
  session, so only one agent uses it at a time.
- **Throw the instance away before `rm`:** `python3 tools/moodle_instance.py down --delete-data` in the
  worktree. Afterwards it still works from any checkout with `--instance t-035`.
- **Every shell starts in the main checkout** for subagents. Prefix commands with `cd <worktree> &&` or use
  `git -C <worktree>`, and check the branch before every commit.
- **Never `git stash`.** The stash is shared by all worktrees of the repository; a `stash pop` in one
  worktree can take another agent's changes.
- Never kill processes you did not start. Stop only your own, by PID.

## Claude Code with `-w`

The local `.claude/settings.json` (not in the repository) binds the script to the hooks `WorktreeCreate` and
`WorktreeRemove`. So
`claude -w T-035` creates the worktree exactly like this and starts the session in it. When Claude Code
removes a worktree, the hook refuses if there are open changes. A ticket branch always stays; a `wt/*`
branch is deleted with `git branch -d` if it is merged (unmerged work stays).
