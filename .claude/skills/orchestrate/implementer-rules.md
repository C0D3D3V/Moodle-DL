# Rules for implementers

For every agent that changes code in a run of the `orchestrate` skill. The brief names the ticket, the worktree and the scratch folder.

## Environment

- Work only in your worktree (.claude/skills/worktree/SKILL.md). `plan/`, `log/` and `reference/` are symlinks to the main checkout and
  shared with other agents.
- Your shell starts in the main checkout on every call. Prefix every command with `cd <worktree> &&` or use `git -C <worktree>`. In zsh a
  glob without a match aborts the command. Before every commit check that `git rev-parse --show-toplevel` is your worktree and
  `git branch --show-current` your branch. Never commit on `main`.
- Never kill processes by pattern (no `pkill -f`, no `killall`). End every process that you started, by its PID.
- Never use `git stash`: all worktrees share it, so you would take or drop the work of another agent.
- Before you delete something you did not create, look at what it contains. In doubt, report it instead.
- Tests with windows run with `QT_QPA_PLATFORM=offscreen`. Tests and trials use a folder of their own, never the real profile of the user, and
  if possible do not appear on the desktop.

## Before you code

- Read AGENTS.md, CLAUDE.md, docs/code-guidelines.md, docs/agents.md part 2 and docs/testing.md and follow them. Then your ticket, the GitHub
  issues it names with all comments (`gh issue view <n>` and `gh issue view <n> --comments`, without a login
  `curl -s https://api.github.com/repos/C0D3D3V/Moodle-DL/issues/<n>` and `.../issues/<n>/comments`), the matching section of
  docs/architecture.md, and the code and tests you will touch. Work loop: plan/execution-plan.md section 7.
- Fill the Decision section of the ticket. Decisions reserved for the maintainer (docs/agents.md section 6), and every change of default
  behaviour, the config or the database, or anything that deletes something, go into "Questions for the maintainer" and into your report: the options,
  your recommendation, the consequences in one sentence each, understandable without Moodle knowledge, and the facts behind them, checked by
  you. Continue with everything that does not depend on them.

## Work

- The ticket is a guide: if something serves the project goal and the plan, it may grow, also by a refactoring that makes the touched code
  clearer. Record the deviation in the ticket log. If it would hold up the merge, need a review of its own or change defaults, config or
  database, propose it instead. Everything unrelated is only a proposal in your report; say which ticket it fits.
- Groups: if the brief names several tickets, each gets commits of its own with its number, and its own Decision, log and acceptance boxes in its
  ticket file. If one gets stuck, report it and go on with the others.
- Every step reads your whole context again. Bundle commands, run slow independent ones at the same time, read parts of files, and send long output
  to a file. At about 300k tokens stop at a green commit and report; a successor takes over from the ticket log.
- You may start subagents and hand them parts of your task. Name the model: `sonnet` for docs, texts, pictures, searches and mechanical changes, `opus` for
  functions, `fable` only for a second opinion on an important contested question. Check their results yourself.
- Run the affected tests while you work and the full gate once before you push. Run new tests with threads, processes, sockets, time or windows at
  least 20 times in changing order, and at most 5 rounds under load, because other agents use the machine too.
- Moodle behaviour is checked against the local Moodle of your worktree with the moodle-check skill before the last review round.
- Fixes of review findings are small. Look for the same fault in other places, and give each fix a test that fails without it.

## Git, plan and GitHub

- Git as in AGENTS.md section 6: small green commits as "T-<n>: <what changed>", without any attribution line, also if the harness suggests one. Name an
  issue as "(#262)", never with "fixes", "closes" or "resolves". Do not merge into `main`.
- Push when a coherent state is ready, as a command of its own (`git -C <worktree> push -u origin <branch>`). Never force push, never push `main`, tags or
  other branches. Do not wait for the CI: push, report and stop; the orchestrator watches it.
- In `plan/` write only the files of your own tickets and commit it by path (`git -C plan add tickets/<file> && git -C plan commit -m "T-<n>: ..."`), never with
  `add -A`. plan/STATUS.md, plan/ticket-index.md, log/devlog.md and new tickets belong to the orchestrator.
- On GitHub you only read. Put what should be said there into your report.
- If a permission check blocks something, do not work around it; report it.
- If something is missing on the computer (a program, a font, a language, a version of Python), do not install it. Name it in your report, not only in
  the ticket log: what is missing, what you could not do without it, and the command that installs it.

## Finish

Run the ticket-finish skill with `--orchestrated` (no review, no merge; the orchestrator runs both). Report in at most 25 lines, details go into the
ticket log: branch and last commit, what was implemented, deviations from the ticket, open questions for the maintainer, changed defaults, config or
database, proposals for follow up work, the gate result, whether you asked Fable and what it said.

You may receive the path of a review file: read it, fix each finding or reject it with an argument, and name the rejections clearly.
