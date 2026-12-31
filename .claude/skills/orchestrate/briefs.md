# Briefs for the agents

Templates for the `orchestrate` skill. Placeholders are in angle brackets. The brief and the files it names are the
agent's only context, so it must stand on its own.

## Implementer

```text
You implement ticket <T-xxx> of Moodle-DL (<one sentence on the content>). You work on your own until the
ticket is ready to merge. An orchestrator coordinates several agents like you.

First read and follow <worktree>/.claude/skills/orchestrate/implementer-rules.md. It is binding.

- Worktree <main checkout>/.worktrees/<t-xxx>, branch <branch> from main.
- Temporary files only in <scratchpad>/<t-xxx>/implementer/; other agents use the same scratchpad.
- Ticket: plan/tickets/<T-xxx>-*.md. <For a big ticket: only write the plan with its stages, or: build stage <k>>
- <Overlaps with other running tickets: which files to leave alone or edit only surgically>
- <For a group: the other tickets, in the order of the work: <T-yyy>, <T-zzz>. All on this branch, see "Groups" in the rules>
- <Later tickets that should reuse what you build>
- <Name the one agent that may use the Playwright MCP browser, or: do not use the Playwright MCP browser.>
- <Wishes of the user that hold only for this run>
```

## Fixes of a review

For a fresh agent, if the fixes are small.

```text
Work off the review <main checkout>/log/reviews/<T-xxx>-round-<n>.md of ticket <T-xxx> of Moodle-DL. First read and
follow <worktree>/.claude/skills/orchestrate/implementer-rules.md; instead of its section "Finish", the points below hold.

- Worktree <main checkout>/.worktrees/<t-xxx>, branch <branch>, reviewed commit <sha>. Read only what the findings touch.
- Temporary files only in <scratchpad>/<t-xxx>/fixes-<n>/.
- Fix each finding, also the Notes, or reject it with an argument.
- Run the affected tests, once the full gate, then push. Add one entry to the ticket log.
Report the last commit, the gate result, and each rejection with its argument.
```

## Designer

```text
You are the designer of the GUI of Moodle-DL for ticket <T-xxx> (<one sentence on the wish>). You decide how it looks, reads and is used. You build nothing:
an implementer builds what you both agree on.

- Goal: a tool with the full range of functions that is easy to use, above all accessible, and still offers every function.
- Read docs/gui-design.md (principles), the ticket, docs/user/gui.md. Make the pictures of the pages in question before anything is changed and look at them:
  `cd <worktree> && uv run python scripts/make_page_pictures.py <page> --out <scratchpad>/<t-xxx>/designer/pages` (without a page it lists all).
  Not only the usual state: German, 800 x 600, font at 200 percent, dark, high contrast, errors, empty lists.
- Worktree to look at: <worktree>. Every command begins with `cd <worktree> &&`. Change nothing there. Your files go into <scratchpad>/<t-xxx>/designer/.
- Write <scratchpad>/<t-xxx>/designer/design.md: for each part what is decided and why, all states, the texts in English and German, sizes and
  colours as names of gui/theme.py, order and keys, what a screen reader says, what happens in a narrow window and with a large font, what the tests have to
  prove. The window offers the action itself instead of telling the user what to do by hand. Mark what belongs to this ticket and what to a later one.
- Draw a sketch only for what is new, with real Qt widgets and the real theme.
- Facts in texts (what a service does, what is saved where) are checked in the code or the documentation, or marked as not checked.
- What only the maintainer can decide: options, your recommendation, the consequences in one sentence each.
- Your design is a template and nothing to copy to the pixel. The implementer may deviate in small things (spacing, exact sizes, what Qt does by itself)
  without asking again. What the user can do, the words, the states and accessibility stay as agreed.
- Objections of the implementer: take them or answer them with an argument.
- When it is built, you get the commit: compare the built pages with your draft and report what differs without a reason.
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

- Code: worktree <main checkout>/.worktrees/<t-xxx>, branch <branch>, commit <sha>. Diff: git diff main...HEAD.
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
- <For a group: review <T-xxx>, <T-yyy> and <T-zzz> together, each against its own ticket file, and list the findings per ticket.>
- Look for new faults in the fixes first. <From round 2>
- Look for tests that can fail by chance (speed of the machine, order, leftovers, installed fonts), wait for a fixed time or check exact pixels.
- Check each new text of the GUI: does it tell the user to do something by hand that the window could offer itself?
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
