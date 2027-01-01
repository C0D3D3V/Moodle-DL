---
name: ticket-finish
description: Finishes the work on a Moodle-DL ticket (T-xxx). Runs the full quality gate and fixes what it finds, completes the record step (ticket, plan/STATUS.md, coverage, gaps, roadmap, user docs, dev log), starts ticket-review in a fresh subagent, fixes its findings, then commits and merges the ticket branch into main as AGENTS.md section 6 allows. With --orchestrated it skips the review and the merge, because the orchestrator does both. Use it when an implementation is complete, when the user says "finish", "done", "wrap up" or "ready to merge", and at the end of every ticket in the autonomous loop.
argument-hint: [T-xxx ...] [--orchestrated] [--no-merge]
---

# Finish a ticket

Goal: the ticket branch is green, the record is complete, an independent review has happened and its
findings are fixed or answered, and the branch is merged into `main` with the full gate green on `main`.

This skill runs the mechanical checks and fixes them itself. The judgement comes from `ticket-review`,
which runs in a fresh context so it does not adopt this session's view of the task.

Arguments in `$ARGUMENTS`:

- the ticket id; without it, take it from the branch (`git rev-parse --abbrev-ref HEAD`, pattern
  `t-<n>-<slug>` -> `T-<n>`). If none can be found, stop and say so.
  A group of the `orchestrate` skill has several ids: do steps 1 and 3 for each ticket.
- `--orchestrated`: the orchestrator runs the reviews and the merge. Skip steps 4 and 6.
- `--no-merge`: do everything except step 6 (for example when the maintainer wants to look first).

Git follows AGENTS.md section 6 exactly: stage files by name, commit as `T-<n>: <what changed>` without a
`Co-Authored-By` line, never commit `plan/`, `log/`, `reference/`, config files with tokens or screenshots
of real data. Push as AGENTS.md section 6 rule 5 allows: only the ticket branch, never `main`,
never force, never tags.

## Step 1: Ticket and state

Read the ticket in `plan/tickets/` if this session has not read it yet. Check
`git status --short` and `git log --oneline main..HEAD`: you must be on the ticket branch, not on `main`.

## Step 2: Gates

```sh
uv run python scripts/ci.py
```

For a GUI change also write and open the screenshots:

```sh
QT_QPA_PLATFORM=offscreen MOODLE_DL_UI_SHOTS=<scratch dir> uv run pytest tests/gui -q
uv run python scripts/make_page_pictures.py <page> --out <scratch dir>    # only the touched pages; without a page it lists all
```

When the ticket depends on Moodle behaviour (a content provider, login, a web service call), also check it
against a real Moodle with the `moodle-check` skill: compare a sync with the course page, sync a second time,
and check that no view is logged. Note version and result in the ticket log.

Rules for findings:

- Fix every finding. Never delete, skip or weaken a test to get green (AGENTS.md section 5 rule 4).
- Before adding an exception (`noqa`, an ignore list entry), check whether the code can become clearer. A
  tool that cannot follow the code is often a sign that people cannot either. A clear name, a small type or
  a small function beats an exception.
- A false positive that remains gets the narrowest exception at the spot, with the reason in one short
  comment. An exception for whole files or rule families needs the maintainer.
- A real problem that does not belong to the ticket and needs more than a few lines is not fixed on the
  side. It becomes a proposal in the report, and without `--orchestrated` also under "Open questions for
  the maintainer" in `plan/STATUS.md`. A new ticket is only created after the maintainer's ok
  (plan/execution-plan.md section 4 rule 5).

After each fix, rerun the affected gate until everything is green. Commit green steps.

## Step 3: Record

Check with `git diff main...HEAD --stat` and the ticket:

- **Ticket:** acceptance boxes ticked only with evidence, Decision section filled, Log entry with date,
  what landed, what is still open and the actual hours (plan/execution-plan.md section 6). The status
  stays `in progress`; it becomes `done` only after the merge (step 6).
- **plan/STATUS.md:** the "Next tickets" list is current; the "In progress" row stays until the merge.
  With `--orchestrated` leave STATUS.md to the orchestrator.
- **Public docs:** `docs/coverage.md` and `docs/gaps.md` when a content kind or a gap moved,
  `docs/roadmap.md` and the numbers in ROADMAP.md (measured or estimated, docs/agents.md "Reporting progress
  honestly"), user docs under `docs/user/` when behaviour or options changed, the document of its
  topic for a choice about how something works (docs/agents.md section 6).
- **Design guide:** every new rule, word and component of a GUI change stands in `docs/gui-design.md`, as its section 1 says, and nothing there became untrue.
- **GUI strings:** new `tr()` strings are in the `.ts` catalogs and the gate's translation check passes.
- **Comments in the diff** follow docs/code-guidelines.md section 4: no history, no ticket numbers.
- **log/devlog.md:** one entry: what landed, what is open, which branch. With `--orchestrated` put the
  entry into your report instead; the orchestrator writes the dev log.

Fix gaps directly and commit. Changes in `plan/` are committed in its own local repository
(`git -C plan add tickets/T-<n>-*.md && git -C plan commit -m "T-<n>: ..."`, plan/README.md). Stage only
your own files by path, never `add -A`: other agents may have half finished edits there.

## Step 4: Review in a fresh context

Skip with `--orchestrated`.

Start a subagent with the Agent tool (`subagent_type: "general-purpose"`, not `fork`, so it does not know
this session). The prompt contains only:

```
Run the ticket-review skill (.claude/skills/ticket-review/SKILL.md) for T-xxx in <absolute path of the
checkout or worktree>, branch <branch>, commit <sha>. Change no files.
```

No summary of your own, no list of what was implemented, no guess about weak spots. The review reads the
state itself.

Then work through the findings:

- Fix **Blocker** and **Important**, then rerun the gates from step 2.
- If a finding is wrong from this session's point of view, do not skip it silently. Put it with your
  reason into the ticket log and the report.
- Fix **Notes** only when they are small and belong to the ticket; larger ones become proposals in the report.

If the review had Blocker or Important findings, or the fixes bring new logic, start the review once more, again
with a fresh subagent, which reviews only the changes since the last reviewed commit. At most two review rounds.

## Step 5: Commit

Commit the remaining changes on the ticket branch. `git status --short` must be empty afterwards, apart
from files that never get committed (`plan/`, `log/` are gitignored).

## Step 6: Merge

Skip with `--orchestrated` or `--no-merge`; then the branch stays unmerged and its name goes into the
ticket log and the report.

Only when every acceptance box and the Definition of Done (docs/agents.md section 7) are met and no Blocker
or Important finding is open (fixed, or rejected with an argument in the ticket log). Otherwise the ticket
is partial: leave it on its branch.

```sh
git log --oneline HEAD..main                                            # did main move?
git merge main                                                          # only if it moved
uv run python scripts/ci.py                                             # full gate again after that merge
git switch main
git merge --no-ff <branch>
uv run python scripts/ci.py                                             # full gate on main
git log origin/main..main --format='%B' | grep -iE '(fix(es|ed)?|close[sd]?|resolve[sd]?) #[0-9]+'   # must print nothing
git branch -d <branch>
```

The maintainer pushes `main`, not you.

If the gate on `main` turns red, do not work on `main` directly (AGENTS.md section 6 rule 1): create
`t-<n>-fix-gate` from `main`, fix, run the gate and merge it with `--no-ff`. Never reset or revert history.

Then set the ticket to `done`, remove its "In progress" row from `plan/STATUS.md` and add the merge to the
ticket log.

If the branch lives in a worktree, `git switch main` fails there (`main` is checked out in the main
checkout). Merge with `git -C <main checkout> merge --no-ff <branch>`, run the gate there, and leave both
`worktree.sh rm` and `git branch -d` to whoever created the worktree.

## Step 7: Report

Short, plain ASCII, no dashes:

1. Result of every gate, with the number of fixed findings and every new exception with place and reason.
2. Requirements table from the review: implemented, partial, missing.
3. Review findings: fixed, open with reason, rejected with reason.
4. Proposals for follow up work. A new ticket only after the maintainer's ok.
5. What changed in plan and docs.
6. Merged into `main` (commit), or the branch that stays open and why.
