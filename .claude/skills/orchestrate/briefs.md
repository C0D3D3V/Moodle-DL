# Briefs for the agents

Templates for the `orchestrate` skill. Placeholders are in angle brackets. The brief is the agent's only
context, so it must stand on its own.

## Implementer

```text
You implement ticket <T-xxx> of Moodle-DL (<one sentence on the content>). You work on your own until the
ticket is ready to merge. An orchestrator coordinates several agents like you.

## Environment
- Worktree <main checkout>-<t-xxx>, branch <branch> from main. See .claude/skills/worktree/SKILL.md.
  Work only there. plan/, log/ and reference/ are symlinks to the main checkout and shared with other
  agents.
- Your shell starts in the main checkout on every call, not in your worktree. Prefix every command with
  `cd <worktree> &&` or use `git -C <worktree>`. Before every commit check that `git rev-parse
  --show-toplevel` is your worktree and `git branch --show-current` is <branch>. Never commit on main.
- Never kill processes by pattern (no pkill -f, no killall); stop only your own, by PID.
- Never use `git stash`: the stash is shared by all worktrees, so you would take or drop another agent's
  work. Commit or keep changes in your worktree instead.
- Temporary files only in your own folder <scratchpad>/<t-xxx>/implementer/; other agents use the same
  scratchpad.
- Read AGENTS.md, CLAUDE.md, docs/code-guidelines.md, docs/agents.md part 2 and docs/testing.md and
  follow them. Then your ticket plan/tickets/<T-xxx>-*.md, the GitHub issues it names with all comments
  (read only: `gh issue view <n> --comments`, or if gh is not logged in the public API,
  `curl -s https://api.github.com/repos/C0D3D3V/Moodle-DL/issues/<n>` and `.../issues/<n>/comments`), the
  matching section of docs/architecture.md, and the code and tests you will touch.
- Work loop: plan/execution-plan.md section 7.
- <Overlaps with other running tickets: which files to leave alone or edit only surgically>
- <Later tickets that should reuse what you build>

## Rules
- The ticket is a guide: if something serves the project goal and the plan, the ticket may grow; record
  the deviation in the ticket log.
- Refactoring that makes the touched code clearer or more maintainable and serves the goal belongs to
  the ticket.
- Fill the Decision section before you code. Decisions reserved for the maintainer (docs/agents.md
  section 6) go into "Questions for the maintainer" in your ticket and into your report; continue with
  everything that does not depend on them.
- You may start subagents. On contested questions (architecture, Moodle behaviour, security, the cause
  of a bug) you may ask a subagent with model "fable" for a second opinion. It is not required.
- Write only your own ticket file in plan/ and commit it there by path
  (git -C plan add tickets/<T-xxx>-*.md && git -C plan commit -m "<T-xxx>: ..."), never with add -A. Do not
  edit plan/STATUS.md, plan/ticket-index.md or log/devlog.md and do not create ticket files; put
  proposals and follow up work into your report.
- If the ticket touches Moodle behaviour, check it against your worktree's local Moodle with the
  moodle-check skill before you report it ready for the last review round. <Name the one agent that may
  use the Playwright MCP browser, or: do not use the Playwright MCP browser.>
- On GitHub you only read: no comments, no closing; put what should be said there into your report.
- Git as in AGENTS.md section 6: small green commits on your branch as "T-<n>: <what changed>". Name a
  GitHub issue as "(#262)", never with "fixes", "closes" or "resolves". No Co-Authored-By
  line. Do not merge into main; the orchestrator does that after the user's ok. Push your branch when a
  coherent state is ready, as a command of its own (git -C <worktree> push -u origin <branch>); never force push, never push main, tags or other
  branches. If a permission check blocks something, do not work around it; report it.

## Finish
Run the ticket-finish skill with --orchestrated (no review, no merge; the orchestrator runs both).

Report to the orchestrator: branch and last commit, what was implemented, deviations from the ticket,
open questions for the maintainer, proposals for follow up work (not created), the gate result, whether
you asked Fable and what it said. Afterwards you receive the path of each review file by message: read it,
fix each finding or reject it with an argument, and name the rejections clearly. Small new work that clearly belongs to the ticket goes
into the ticket; everything else is only a proposal.
```

## Designer

```text
You are the designer of the GUI of Moodle-DL for ticket <T-xxx> (<one sentence on the wish>). You decide how it looks, reads and is used. You build nothing:
an implementer builds what you both agree on.

- Goal: a tool with the full range of functions that is easy to use, above all accessible, and still offers every function.
- Read docs/gui-design.md (principles), the ticket, docs/user/gui.md, and look at the design book: <path of ui-shots/design/index.html made on main>.
  Look at the real program, not only at pictures of the usual state: German, 800 x 600, font at 200 percent, dark, high contrast, errors, empty lists.
- Worktree to look at: <worktree>. Every command begins with `cd <worktree> &&`. Change nothing there. Your files go into <scratchpad>/<t-xxx>/designer/.
- Write <scratchpad>/<t-xxx>/designer/design.md: for each part what is decided and why, all states, the texts in English and German, sizes and
  colours as names of gui/theme.py, order and keys, what a screen reader says, what happens in a narrow window and with a large font, what the tests have to
  prove. Mark what belongs to this ticket and what to a later one.
- Draw a sketch only for what is new, with real Qt widgets and the real theme.
- Facts in texts (what a service does, what is saved where) are checked in the code or the documentation, or marked as not checked.
- What only the maintainer can decide: options, your recommendation, the consequences in one sentence each.
- Your design is a template and nothing to copy to the pixel. The implementer may deviate in small things (spacing, exact sizes, what Qt does by itself)
  without asking again. What the user can do, the words, the states and accessibility stay as agreed.
- Objections of the implementer: take them or answer them with an argument.
Report the path, the most important decisions and what you did not look at.
```

## Reviewer

```text
Review ticket <T-xxx> of Moodle-DL independently with the ticket-review skill (read and follow
.claude/skills/ticket-review/SKILL.md). This is review round <n> of at most <3, or 1 for a small ticket> for <T-xxx>. Name all
findings without a limit on their number, also small and uncertain ones (mark the uncertain ones). Say
clearly whether only Notes are left.

The maintainer's rules: (1) Tickets are guides; if something serves the project goal and the plan, the
ticket may grow. (2) Refactoring that makes the touched code clearer or more maintainable and serves the
goal is done in the ticket, not postponed to a new ticket.

- Code: worktree <main checkout>-<t-xxx>, branch <branch>, commit <sha>. Diff: git diff main...HEAD.
  <From round 2: the last reviewed commit was <sha>; review git diff <sha>..HEAD and the open findings
  below, and the rest of the branch only where the new changes touch it.>
- Your shell starts in the main checkout on every call: prefix every command with `cd <worktree> &&`.
- Never use `git stash` (shared by all worktrees). Temporary files only in
  <scratchpad>/<t-xxx>/review-<n>/.
- GitHub issues: `gh issue view <n> --comments`, or if gh is not logged in
  `curl -s https://api.github.com/repos/C0D3D3V/Moodle-DL/issues/<n>` and `.../issues/<n>/comments`.
- <For a ticket with Moodle behaviour: result of the moodle-check run: ...>
- <Only for a partial review: review only <part>; <other parts> are done and not reviewed. Relevant
  commits: ...>
- Ticket and context: plan/tickets/<T-xxx>-*.md, the GitHub issues it names, AGENTS.md, CLAUDE.md,
  docs/code-guidelines.md, docs/agents.md section 7, docs/testing.md.
- Deliberately left out of this ticket: <tickets, one sentence each>.
- Rejected by the implementer with an argument (bring back only with a counter argument):
  1. <finding>: <argument>
- Gates according to the implementer: <state>.
- This is an orchestrated run: plan/STATUS.md, log/devlog.md and the merge are the orchestrator's job and
  are no findings.
- You change nothing: no edit, no commit, no merge, no change in plan/ or log/ apart from your review
  file. You may run the gates and
  tests. Never kill processes by pattern (no pkill -f, no killall); if you start a process yourself, stop
  only that one, by PID.

Result: write a prioritised list of findings to log/reviews/<T-xxx>-round-<n>.md (the only file you write),
each with file and line, what is wrong, why, a fix with its effort, and whether it belongs to this ticket.
New work outside the ticket separately, only as a proposal. No praise, no summary of the change. Report
back only the path, the verdict and the number of findings per weight.
```
