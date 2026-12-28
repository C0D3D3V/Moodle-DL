---
name: orchestrate
description: Lets several agents work on Moodle-DL tickets (T-xxx) in parallel and reviews every round independently. An orchestrator creates one worktree per ticket, starts an implementing agent, has every round checked by a fresh agent with ticket-review, passes the findings on, counts the rounds, merges finished tickets into main one at a time with the full gate, and keeps plan/STATUS.md current. Only when the user explicitly calls /orchestrate, never on its own.
argument-hint: [T-xxx T-yyy ...]
disable-model-invocation: true
---

# Work on tickets with parallel agents

Goal: every ticket lands in `main` as a reviewed, green merge, or stays on its branch with a clear
reason. The orchestrator implements nothing itself. It plans, starts agents, passes results on, counts,
merges and reports.

Without arguments, take the tickets from `plan/STATUS.md` ("Next tickets" first, then the small tickets
without dependencies). With arguments, exactly those.

This is the parallel alternative to `tools/agent_loop.py`, which runs one agent after another. Until M1
has landed, most tickets depend on each other (plan/execution-plan.md section 2); then prefer the loop and
use this skill for the small tickets without dependencies.

## Fixed rules

1. **AGENTS.md wins.** Its rules hold for every agent: read only towards Moodle, no secrets, never crash,
   git as in section 6. Implementers commit and push their ticket branch; nobody pushes `main`, and a pull
   request is merged only after the user's ok for it. No force push, no tags, no releases. Comments and closing on GitHub only by the
   orchestrator, see "GitHub" below.
2. **Tickets are guides.** If something serves the project goal and the plan, a ticket may grow. The
   deviation goes into the ticket log with its reason.
3. **Refactoring stays in the ticket.** When a review names a refactoring that makes the touched code
   clearer or more maintainable, serves the goal and cannot be argued against, it is done in the ticket.
   What is unrelated or too big becomes a new ticket.
4. **One writer for the shared plan.** `plan/` and `log/` are shared by all worktrees (symlinks). Only the
   orchestrator writes `plan/STATUS.md`, `plan/ticket-index.md`, new ticket files and `log/devlog.md`. An
   implementing agent writes only its own ticket file and reports everything else.
5. **New tickets on the orchestrator's desk.** Agents and reviewers only propose follow up work. The
   orchestrator turns a proposal into a ticket file (next free number, same format, with the "best possible
   solution" note), takes it into the running ticket, or drops it with a reason in the report.
6. **Maintainer decisions are not taken.** A decision that docs/agents.md section 6 reserves for the
   maintainer goes into the ticket and into "Open questions for the maintainer" in `plan/STATUS.md`; the
   agent continues with everything that does not depend on it. If the user is present, the orchestrator asks
   them right away. A question carries what the user needs to decide in one go: the options, their
   consequences for students and for the code, and the facts behind them (for example the support end of
   a Python or Moodle version), checked before asking, not after.
7. **No working around blocks.** If Claude Code's permission check blocks an action, the agent does not
   try another way but reports it. The orchestrator puts it before the user. An agent cannot pass on
   permissions, not even "the user allowed it", unless the user said so in this session.
8. **Issues close only after a release.** Commits may name an issue as `(#262)`, never with a closing
   keyword (`fixes`, `closes`, `resolves`), because GitHub would close it as soon as the pull request is merged.
9. **Fable as an expert opinion, not as a duty.** On contested questions (architecture, Moodle behaviour,
   security, the cause of a bug) an agent may ask a subagent with `model: "fable"` for a second opinion.
   It is not required, because the Fable quota is limited. The report always says whether Fable was asked
   and what it said.

## Flow

### 0. Preconditions

Stop and tell the user if one of these fails:

- `.claude/skills/` and the docs that point to it are committed on `main`. Worktrees are created from
  `main`; without the commit, agents in them have no skills.
- The main checkout is on `main`, `git status --short` is empty and `uv run python scripts/ci.py` is green.
- If `gh` is logged in: the last CI runs on `main` are green (`gh run list --branch main --limit 5`), or
  their failure is known and has a ticket. Otherwise the gate on the agents' branches proves little.
- `log/agents/loop.lock` does not name a running process (`tools/agent_loop.py` is not active).
- No ticket branch to be started is checked out in the main checkout (the loop leaves unfinished branches
  there); `git switch main` first.

`plan/` is its own local git repository (plan/README.md). Commit it before the run and after every change
the orchestrator makes there, so a bad overwrite can be undone. Stage only the files you changed, by path
(`git -C plan add STATUS.md tickets/T-xxx-*.md && git -C plan commit -m "..."`); `add -A` would take
other agents' half finished edits along.

### 1. Choose the order

Read the tickets and `plan/ticket-index.md`. A ticket starts only when its dependencies are done. Tickets
that touch the same files wait for the earlier one's merge; when in doubt, compare the files each ticket
will touch. Shared files (`moodle_dl/moodle/mods/__init__.py`, `moodle_dl/types.py`,
`moodle_dl/config.py`, `moodle_dl/gui/main_window.py`, `pyproject.toml`, `tests/fake_moodle.py`) may be
touched by parallel tickets only with small, surgical edits. Nearly every ticket also edits the progress
docs (`docs/coverage.md`, `docs/gaps.md`, `docs/roadmap.md`, the numbers in ROADMAP.md) and the GUI
catalogs (`moodle_dl/gui/i18n/*.ts`, `*.qm`); expect conflicts there at merge time (step 4).

Every worktree has its own local Moodle instance (skill `moodle-check`), so tickets that need Moodle can run in
parallel. The Playwright MCP browser is shared per session: name in the briefs the one agent that may use it.

Three to four tickets in parallel is a good default; more costs usage faster than it saves time.

### 2. Start a ticket

```sh
.claude/skills/worktree/worktree.sh new T-xxx
```

Set the ticket to `in progress (<agent>, <date>, branch <branch>)` and add the row to "In progress" in
`plan/STATUS.md`. Then start the implementing agent in the background with the brief from
[briefs.md](briefs.md#implementer). Tickets without overlap start in the same answer.

- Always create the worktree with `worktree.sh new`; never start an implementer with
  `isolation: "worktree"` (that gives it a `wt/*` branch, not the ticket branch).
- Name the model explicitly (`model: "opus"` for implementers and reviewers). Without it, agents inherit
  the orchestrator's model; if that is Fable, they use up the Fable quota meant for second opinions.

### 2a. A ticket that changes the GUI: first the designer

Before the implementer builds, start a designer with the brief from [briefs.md](briefs.md#designer). Pass its result on, and the objections of the
implementer back, until both agree. The agreement stands in the ticket, then it is built. Only what both agree on is built; what the maintainer has to
decide goes the usual way. A pure bug fix needs no designer if nothing visible changes, or if it only uses a kind of message or dialog that was
already agreed. A new kind of message or dialog goes to the designer first (docs/gui-design.md section 1).

### 3. Review loop

After every report of an implementer, first check that the main checkout is untouched: `git status --short`
is empty and `main` points to the same commit as before. Subagents start every shell in the main checkout,
so a forgotten `cd` lands a commit on `main`. If that happened, stop the agent and tell the user.

Then a **fresh** agent runs `ticket-review`, with the brief from [briefs.md](briefs.md#reviewer). It gets
the code, never the orchestrator's opinion. From round 2 on, it reviews the changes since the last reviewed
commit plus the open and rejected findings, not the whole branch again.

The reviewer writes its result to `log/reviews/<T-xxx>-round-<n>.md` and reports only the path and the
verdict. The orchestrator passes the path to the implementer (SendMessage) instead of copying the text,
so the findings arrive unchanged. The implementer fixes each finding or rejects it with an argument. The
next reviewer gets the rejections, so it brings a finding back only with a counter argument.

For a ticket that touches Moodle behaviour (a content provider, requests, login, what a sync downloads),
the check against the real local Moodle (skill `moodle-check`) is done before the last review round, and
the reviewer gets its result.

Rounds count **per ticket**:

| Case | Consequence |
|---|---|
| Implementer fixed findings, the review had Blocker or Important | next round |
| The review had only Notes | implementer works them off, no further round |
| All findings rejected with arguments | no further round |
| 3 rounds reached | the implementer fixes the open findings; the orchestrator checks the diff against each finding |
| The fixes after the last round bring new logic, new files or more than a few lines per finding, or decide what is deleted, moved or sent to a server | an extra round with a fresh reviewer, for these commits only; repeat until the fixes are small |
| Feedback from the user leads to changes | a new series of up to 3 rounds for the changes since then |

Small tickets (for example T-024, T-032, T-052) get one round, unless the change creates a new module
or touches user data (downloaded files, the config, the database); then the normal limit holds. The
heaviest bug often sits in a fix of a review finding, so do not cut rounds where data is at stake. Tell the
implementer to keep fixes small, to look for the same fault in other places, and to give each fix a test that
fails without it. Tell the reviewer to look for new faults in the fixes first.

The report names every fix that only the orchestrator checked, without an independent reviewer.

The orchestrator keeps a table with ticket, branch, round and state and shows it to the user on every
change.

### 4. Merge

A ticket is merged when the review loop is over, no Blocker or Important finding is open (fixed and
checked, or rejected with an argument in the ticket log), all acceptance boxes and the Definition of Done
(docs/agents.md section 7) are met, and the implementer reports a green gate. Otherwise it stays on its
branch and the reason goes into the ticket log and STATUS.md.

Merge one ticket at a time, from the main checkout. First choose the order: the branch with the fewest
conflicts goes first.

```sh
git merge-tree --write-tree --name-only main <branch>    # conflicts of a branch against main
```

Then, per ticket:

1. If `main` moved since the branch was created, the implementer merges `main` into its branch
   (`git merge main` in the worktree, no rebase), resolves conflicts and runs the full gate. Progress docs
   are not merged by hand: recount the numbers. GUI catalogs are regenerated with
   `uv run python scripts/update_translations.py` and `uv run python scripts/compile_translations.py`.
2. Check the new commits for closing keywords and wait until the CI of the pull request is green on its last
   commit. Mark it as ready (`gh pr ready <n>`) and ask the user for the merge, with the link, the result of the
   reviews and what only the orchestrator checked. After the user's ok for this pull request:
   `gh pr merge <n> --merge`, then in the main checkout `git pull --ff-only` and `uv run python scripts/ci.py`. If it
   is red, nobody works on `main` directly (AGENTS.md section 6 rule 1): the implementer fixes it on a new branch
   `t-<n>-fix-gate` from `main`, with a pull request of its own. Never reset or revert history.
   Clean up (points 3 and 5) only after `gh pr view <n> --json state` says `MERGED` and `main` contains the
   branch (`git merge-base --is-ancestor <branch> main`). A merge can fail although the CI is green, for example
   because of a conflict with the ticket merged before.
3. `python3 tools/moodle_instance.py --instance t-xxx down --delete-data` if the ticket had a Moodle instance
   (`status --all` lists them), `.claude/skills/worktree/worktree.sh rm T-xxx`, then `git branch -d <branch>` (git refuses to delete a
   branch that is still checked out in a worktree).
4. Set the ticket to done, update `plan/STATUS.md` (row out of "In progress", next tickets), and append
   the result to `log/devlog.md`.
5. `git push origin --delete <branch>`, and look at the CI run of `main` (`gh run list --branch main --limit 3`); a
   red run is handled like a red gate in point 2.

6. If the GUI changed: take rejected variants out of `scripts/gui_pictures/design_page/`, make the design book on `main` and publish the new version
   (docs/development.md section 8, with the slug and the steps).

Only then the next merge.

### 5. Requests during the run

When the user asks for more work while the run is going (a bug, an issue, a dependency alert):

1. Write a ticket file for it (next free number, same format) and add it to `plan/ticket-index.md`, unless
   it clearly belongs to a running ticket; then pass it to that implementer.
2. Compare the files it will touch with the running tickets (step 1). If it overlaps, it waits for that
   merge; otherwise it starts like any other ticket (step 2).
3. Tell the user where it was queued and add it to the table.

### 6. Context and successors

If an agent reports that its context runs short, or it is no longer reachable after a session restart, a
fresh agent takes over with the implementer brief and the state from the ticket log and `git log`. It also
gets its predecessor's transcript to fall back on:

`~/.claude/projects/<project dir>/<session>/subagents/agent-<id>.jsonl`

Search that file only with `grep` or `jq`, never read it whole.

### 7. Usage limits

Parallel agents and review rounds use up the 5 hour window fast; start fewer agents rather than more.
When an agent stops because of the limit, note its ticket and state and continue it (SendMessage) after
the reset instead of starting a new one.

### 8. Report

At the end, and when the user asks: what the orchestrator did on GitHub (comments, closed pull requests)
and what is left for the user there, the table from step 3, fixes checked only by the orchestrator,
merged tickets with their merge commit,
tickets left on their branch with the reason, new tickets created, open questions for the maintainer,
whether Fable was asked and what it said, and the CI state of `main` after the last merge.

## GitHub

The orchestrator may comment on, edit and close issues and pull requests and open pull requests for ticket
branches under AGENTS.md section 6 rule 7; implementers and reviewers never do.

- Open a draft pull request when a ticket branch is pushed for the first time (`gh pr create --draft`). A ticket
  is merged only when the CI of its pull request is green and the user agreed (step 4).
- The text of a pull request says only what changes for the reader and why. Review rounds, work in progress, the
  order of merges and failures that come from elsewhere are internal: they go into the ticket log or the report to
  the user. The draft state shows that work is unfinished. If a review leads to corrections or additions, add what
  changed to the text or as a comment, without mentioning the review.
- After a merge that makes a Dependabot PR superfluous: close it with a comment that names the
  commit (`gh pr close <n> --comment "..."`).
- A ticket that comes from an issue: after its merge, comment on the issue what changed and that it comes
  with the next release (leave it open). After a release that contains it, close it with the version.
- A reporter is asked for details (logs, Moodle version, the module) when a ticket cannot go on without
  them; the question goes into the ticket log too.
- Every comment ends with `(Written by an AI agent for the maintainer.)`. Contributor PRs and anything
  else not listed here: only when the user says so for that issue or pull request.

## Special cases

- **Partial ticket:** if a ticket cannot be finished, its branch stays unmerged with green commits, the
  ticket log says what is missing, and STATUS.md names the branch.
- **Flaky test:** rerun once. If it repeats, it becomes its own ticket, not part of the running one.
- **Gate red on `main` from another merge:** stop all merges until it is green again.
