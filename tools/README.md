# Developer tools

Tooling for developing Moodle-DL. Nothing here is part of the installed package.

| Tool | Purpose |
|---|---|
| `agent_loop.py` | Runs Claude Code agents one after another on the tickets in `plan/` |
| `moodle_instance.py` | A local Moodle in Docker with seeded data and snapshots, one per worktree ([moodle-instance/README.md](moodle-instance/README.md)) |

For parallel agents in git worktrees see the `orchestrate` and `worktree` skills in `.claude/skills/`.

## agent_loop.py

Starts one headless Claude Code agent per ticket. Each agent follows CLAUDE.md and the autonomous
operation protocol in `plan/execution-plan.md`, works on its ticket branch, commits, merges into `main`
when the ticket is done (AGENTS.md section 6) and ends with a structured result (`done`, `partial`,
`blocked`, `no_work`). Then the next agent starts, with a fresh context.

```sh
python3 tools/agent_loop.py                         # until no ticket can be started
python3 tools/agent_loop.py --ticket T-000 --max-agents 1
python3 tools/agent_loop.py --model opus --effort high --show-tools
python3 tools/agent_loop.py --dry-run               # print the prompt and the command only
touch log/agents/STOP                               # stop after the running agent (Ctrl+C stops at once)
```

**Usage limits.** Every Claude Code run reports the utilization of the 5 hour and the 7 day window.
Before an agent starts, the loop checks them (with one tiny request if it has no recent value). Above
`--five-hour-limit` (default 0.85) or `--seven-day-limit` (default 0.95) it waits until the window resets.
An agent that hits the limit in the middle of a ticket is resumed in the same session after the reset,
so it continues with its full context.

**Safety.**

- It starts only from a clean working tree, because agents branch from `main`. Commit or stash first.
- After every agent it checks that the tree is clean and the full gate (`scripts/ci.py`) is green. If not,
  one repair agent gets the problem; if that does not help, the loop stops.
- Agents run with `--permission-mode auto` and `--permission-prompts none`: whatever would need a
  human's approval is denied, never waited for. Run the loop only in a checkout you trust.
- One loop per checkout (`log/agents/loop.lock`).
- Agents push only their ticket branch and merge into the local `main`; the maintainer pushes `main`
  (AGENTS.md section 6). They never force push, tag or release.

**Logs.** `log/agents/<time>-<n>.jsonl` holds each run's full event stream; `log/agents/runs.tsv` one row
per run (outcome, ticket, minutes, cost, usage, summary). Both are gitignored.

Tests: `tests/tools/test_agent_loop.py` (a fake `claude` replays scripted event streams).
