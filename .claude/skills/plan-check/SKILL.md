---
name: plan-check
description: Checks that the Moodle-DL plan and the public progress docs agree with each other and with the code. Looks at plan/STATUS.md, plan/ticket-index.md, the ticket files, ticket branches and worktrees, docs/coverage.md, docs/gaps.md, docs/roadmap.md and ROADMAP.md for stale states, contradictions, dead references and unanswered questions. Fixes the obvious itself and lists the rest. Use it when the user says "check the plan", "is the status current", "clean up the plan", before a release, and after a batch of tickets was merged.
argument-hint: [area, for example tickets, docs or questions]
---

# Check the plan

Goal: the plan and the progress docs say the same thing everywhere, each fact once, and it is still true.
Without an argument, check everything; with `$ARGUMENTS`, only that area and whatever refers to it.

Change only `plan/`, `log/` and docs. No code, no commits on `main` (this is not ticket work; the user
commits the docs changes). Do not run while `tools/agent_loop.py` or an orchestrator is active: both need
a clean main checkout, and the orchestrator is the only writer of STATUS.md during its run.

## Step 1: Tickets against git

```sh
git branch --list 't-*' --format='%(refname:short) %(committerdate:short)'
git branch --merged main --list 't-*'
.claude/skills/worktree/worktree.sh list
git log --oneline --merges -20 main
```

- A ticket marked `done` has a merge commit `T-xxx` on `main`. A merged branch that still exists is
  listed for the user (`git branch -d`, never `-D`).
- A ticket `in progress` has its branch, and its row in STATUS.md "In progress" names that branch. A row
  without a branch or a branch without a row is a finding.
- A branch with commits that are not on `main` and no activity for more than 14 days is listed with its
  ticket.
- A worktree whose branch is merged is listed for removal; the user or the orchestrator removes it.

## Step 2: GitHub against the plan

Read only (CLAUDE.md "GitHub"); skip with a note in the report if `gh` is not logged in.

```sh
gh run list --branch main --limit 10
gh issue list --state open --limit 100 --json number,title
gh pr list --state open --json number,title,author
gh api repos/C0D3D3V/Moodle-DL/dependabot/alerts --jq '.[] | select(.state=="open") | [.number, .dependency.package.name, .security_advisory.severity] | @tsv'
```

- The last run of every workflow on `main` is green. A red run: read `gh run view <id> --log-failed`; a
  real failure is proposed to the user as a ticket, a flaky one becomes a note.
- Every open issue is named in the "GitHub" line of a ticket, or listed for the user as unmapped.
- An issue whose ticket is done stays open until a release contains the fix; list those for the user
  after a release.
- Open pull requests: Dependabot PRs that `main` already supersedes, and contributor PRs a ticket
  covers, are listed. Closing is the orchestrator's or the user's (AGENTS.md section 6 rule 7).
- Open Dependabot alerts join an open ticket, or are proposed to the user as a new one, with the severity.

## Step 3: Plan consistency

- `plan/ticket-index.md` lists every ticket file, with the same title, milestone, dependencies and estimate.
- STATUS.md "Next tickets" contains only open tickets whose dependencies are done, in the order of
  plan/execution-plan.md section 2.
- "Open questions for the maintainer" in STATUS.md matches the "Questions for the maintainer" sections of
  the tickets: no question only in one place, no answered question still open. An answered question goes
  through the `record-answer` skill.
- The "Last updated" dates of files you change are set to today.

## Step 4: Progress docs

- ROADMAP.md, `docs/roadmap.md`, `docs/coverage.md` and `docs/gaps.md` agree on states and numbers. Recount
  the coverage rows yourself and compare with the percentages; say whether a number is measured or
  estimated (docs/agents.md "Reporting progress honestly").
- A gap or coverage row whose ticket is done is updated, or the ticket log explains why not.
- `docs/roadmap.md` milestone states match the tickets in them.

## Step 5: Dead references

In `CLAUDE.md`, `AGENTS.md`, `docs/`, `tools/README.md`, `.claude/skills/` and the open tickets: files,
modules, commands, options, config keys and test names that are mentioned are checked with `ls` and
`grep`. Statements like "planned", "not yet" or "only the fake site" are checked against the code.

## Step 6: Fix or present

- **Obvious:** a stale status, a missing index row, a dead link with a clear target, a STATUS row for a
  merged ticket. Fix it directly.
- **Contradiction:** two versions of the same fact without a clear winner. Never resolve it yourself.
  Present both with their locations and ask which holds.
- **Code against docs:** if the docs promise something the code does not do, that is a gap, not a docs
  fix. Propose a ticket.

## Step 7: Report

Plain ASCII, no dashes: what was fixed (file, old, new), contradictions to decide, branches and worktrees
to clean up, CI state on `main`, issues and pull requests the user should answer or close, proposed tickets, and every changed tracked file with the note that the main checkout is
dirty until the user commits.
