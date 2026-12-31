---
name: ticket-review
description: Reviews the work on a Moodle-DL ticket (T-xxx) independently, best in a fresh session or a fresh subagent. Checks that the ticket's acceptance criteria and the Definition of Done are met, that the solution fits the project goal and the plan, that AGENTS.md and docs/code-guidelines.md are followed, that Moodle behaviour is backed by the Moodle source, and that the code is maintainable. Changes nothing and returns a list of findings with evidence. Use it when ticket-finish or the orchestrator starts a review, when the user says "review", "check the ticket" or "is this ready", and before a ticket branch is merged.
argument-hint: [T-xxx ...]
---

# Review a ticket independently

Goal: an honest list of findings, each with evidence, for the ticket `$ARGUMENTS`. Without an argument,
take the ticket id from the branch name (`t-035-...` -> `T-035`). With several ids (a group on one branch), do
step 1 for each ticket and list the requirements and findings per ticket.

**Change nothing.** No edits, no `git add`, no commit, no merge, no changes to `plan/` or `log/`. The
review judges; the session that implemented the ticket fixes.

There is deliberately no summary from the implementing session. Read everything from the ticket, the docs
and the code. Every finding needs evidence: `file:line` in the code and the source of the requirement or
rule it breaks.

## Step 1: Collect the requirements

1. Read the ticket in `plan/tickets/T-xxx-*.md`: Problem, Direction, Acceptance, Decision, Questions for
   the maintainer and Log. `plan/` lives in the main checkout; in a worktree it is a symlink to it.
2. Read the GitHub issues the ticket names, with all comments, read only: `gh issue view <n> --comments`,
   or if gh is not logged in the public API
   (`curl -s https://api.github.com/repos/C0D3D3V/Moodle-DL/issues/<n>/comments`). Users often describe
   the real need better than the ticket. If both are blocked, say so under "Not checked" and continue.
3. If the ticket names a contributor's pull request, read it too (`gh pr view <n> --comments`,
   `gh pr diff <n>`): code the ticket reuses or replaces, and what the review there already found.
4. Read the rows of `docs/gaps.md` and `docs/coverage.md` the ticket moves, and the matching section of
   `docs/architecture.md`.
5. Read the Definition of Done in `docs/agents.md` section 7 and the provider checklist in
   `docs/testing.md` section 3.

Build a list of requirements, each with its source.

## Step 2: Read the changes

```sh
git log --oneline main..HEAD
git diff main...HEAD --stat
git diff main...HEAD
git status --short          # uncommitted and new files
git diff                    # uncommitted changes
```

Read new files in full. For changed files, read the code around the change, not only the diff.

### Split large branches

If the diff cannot be read in one pass in which every file is really read (rule of thumb: more than 3000
changed lines without generated files such as `.ts` and `.qm` catalogs), split the review across
subagents. Otherwise it turns into skimming, and the structural findings get lost first.

- **Cut by area, not by line count:** one part per package (`moodle/mods`, `downloader`, `config`,
  `gui`, `cli`, ...), one for tests, one for docs and plan. Every changed file belongs to exactly one part.
- **Structure and readability get their own pass** across all areas. As the last point of a brief that
  also checks correctness, it gets too little attention, and whether a module is cut well only shows when
  several modules are read side by side.
- **Each brief stands alone:** worktree path, ticket, base, the files of the part, the docs to read, the
  sections of step 4 that apply, and the rule to change nothing. No own opinion that the subagent would
  only confirm.
- **No limit on findings.** The evidence sets the limit. Each part names at the end what it did not read.
- **Verify weighty findings yourself** before they go into the result: read the spot, read the callers,
  look for a test that already covers the scenario. The result says which findings are verified.
- Findings several parts report independently become one finding with all locations.

## Step 3: Gates as the base

```sh
uv run python scripts/ci.py
QT_QPA_PLATFORM=offscreen MOODLE_DL_UI_SHOTS=<scratch dir> uv run pytest tests/gui -q   # when the GUI changed
```

Running the gates is allowed; it changes no tracked file. Write screenshots to a scratch directory and
open the PNGs of every state the ticket changed. Note the commit the gates ran on, and whether there were
uncommitted changes.

Do not copy tool output into findings. What matters: what is red, and every new exception (`noqa`,
`type: ignore`, `pragma: no cover`, a new entry in a ruff ignore list, a relaxed import contract, a test
marked `skip` or `xfail`) and whether its reason holds. For every exception also ask whether the code
itself is the problem: code a tool cannot follow is often hard for people too. If a clear name, a small
type or a small function removes the need for the exception, that is a finding under maintainability.

## Step 4: Check

Check every point and note only real findings.

### Requirements

- Every requirement from step 1: implemented, partial or missing, with evidence.
- Every acceptance box of the ticket is met or visibly missing. A box ticked in the ticket without
  evidence in code or tests is a finding.
- The Decision section is filled: chosen approach, rejected alternatives, why. A decision that belongs to
  the maintainer (docs/agents.md section 6) is in "Questions for the maintainer" and in `plan/STATUS.md`,
  not silently taken.
- The ticket is a guide, not a contract. A detail that is literally in the ticket but contradicts the
  project goal, AGENTS.md or the rest of the ticket is a finding against the ticket, not against the code.
- Scope beyond the ticket is fine when it fits the topic, serves the goal and is recorded in the ticket
  log. Unrelated work in the branch without the maintainer's ok (plan/execution-plan.md section 4 rule 5)
  is a finding.

### Project goal and plan

- Does the solution serve the goal in AGENTS.md (everything a student can see, fast, incremental,
  configurable down to the single item, usable from CLI, GUI and MCP)?
- Does it block a planned ticket (`plan/ticket-index.md`), for example a data model or a config key that
  a later ticket cannot build on, or logic in a front end that T-001 must move again?
- Does it contradict the document of its topic, for example the rules in `docs/architecture.md` sections 1.5 and 1.6? Then the
  document or the code must change.
- A choice about how something works that is missing in the document of its topic, or stands there with its history, is a finding
  (docs/agents.md section 6).

### AGENTS.md

- **Never crash, never lose data (section 0):** work wrapped per course, module and file; every Moodle
  field read with `.get()` and a correct default, types checked before iterating; downloads to a temporary
  name and moved into place; `_old` copies kept; database migrations forward only and tested; config keeps
  unknown keys; every crash fix has a regression test that failed before.
- **Read only (section 1):** no web service function that writes or logs a view (`_view_`, `_submit`,
  `_save`, `_add`, `_create`, `_update`, `_delete`, attempts, enrolment, completion), and no page request
  that logs a view. A new provider extends the scenario of
  `test_sync_only_calls_read_only_web_service_functions`.
- **Secrets (section 2):** no token, private token, password, cookie or autologin key in logs, fixtures,
  screenshots, commits, docs or MCP output; new requests go through the censoring in `log_failed_request`;
  recorded fixtures are anonymised.
- **Good citizen (section 3):** parallel limits respected, retries only for retryable errors with backoff,
  incremental calls preferred, web services instead of scraping.
- **Licences (section 4):** every new dependency is GPL-3.0 compatible; ported Moodle or Moodle app logic
  names its source file and tag in a short comment; new assets are listed with their licence.
- **Engineering (section 5):** layering (`lint-imports` checks imports; the review checks that no logic
  about Moodle, files or the database sits in a CLI wizard, Qt widget or MCP handler); one implementation
  for all front ends; new GUI widgets have an `objectName`; new content kinds are configurable globally and
  per course with a good default.

### Moodle behaviour

- Every web service function used exists in every supported Moodle version, or is guarded by the version
  it was introduced in. Check `db/services.php` and the upgrade notes in the Moodle source
  (`reference/`, docs/references.md), not memory.
- Names, order and grouping match what the Moodle web interface and the Moodle app show the student.
  Where the Moodle app has a prefetch handler for the content kind, compare with it.
- Fake site answers in the tests look like real Moodle answers (fields, types, HTTP 200 with an error
  object). Behaviour that tests only assume is checked against the local Moodle instance with the
  `moodle-check` skill, or the review says it was not.

### Code guidelines (docs/code-guidelines.md)

- Public service methods validate their input and state and raise specific exceptions; private helpers
  trust their caller.
- Type hints on every public function; Moodle JSON parsed into typed objects early.
- Names say what a thing does, side effects are visible in the name (`fetch_*`, `load_*`, `save_*`,
  `build_*`, `parse_*`), units in the name.
- Comments only for what the code cannot say, no history, no ticket numbers; plain ASCII prose without
  dashes.
- Narrowest exceptions; a broad `except Exception` only at a boundary that keeps a run alive, and it logs
  with context. No blocking call inside `async def`.

### Tests

- The provider checklist of docs/testing.md section 3: happy path with files on disk, second run downloads
  nothing, hostile input, version guard, read only scenario.
- Tests are named after the behaviour, arrange, act, assert, assert on what the user sees.
- **No test was weakened, skipped or deleted to get green** (`git diff main...HEAD -- tests/`). A known bug
  is an `xfail(strict=True)` with the ticket id.
- A GUI change was agreed with a designer before it was built, if docs/gui-design.md section 1 asks for one. Make the pictures of the
  touched pages only (`uv run python scripts/make_page_pictures.py <page> --out <scratch dir>`), look at them and compare them with the agreement in the ticket. Everything that differs without a reason is a finding.
- The change follows docs/gui-design.md. A new rule, word or component that has no line there, or a line that the change made untrue, is a finding.
- A GUI change has a `tests/gui` test with a `shot(...)` for every changed state, and the screenshots show
  what the ticket promises.

### Maintainability

Yardstick: an experienced developer who does not know the project reads the code and finds nothing they
would merge, rename, move or simplify. The review looks for exactly these spots, also beyond the diff.
Every finding names the concrete gain: less code, one place instead of two, a name that replaces a
comment, or a bug that can no longer happen. A suggestion without such a gain is taste, not a finding.

This part is not answered from the diff. It needs the whole files, the file list of each package and an
existing module to compare with.

**Shape**

- Can the job of every new module and class be said in one sentence without "and"? Signs of too much: a
  class with many unrelated collaborators, methods that split into groups without shared state, files that
  only share a package.
- Does the new code sit where a reader would look for it? Moodle knowledge belongs in `moodle/`, file
  handling in `downloader/`, not in `utils.py` or a front end. Something two callers need lives where both
  can import it under the layer contracts, not where it was first needed.

**Core flows**

Read the two to four most important flows of the ticket from the entry point (CLI, GUI action, sync step)
to the end, top to bottom, like someone looking for a bug. Findings are:

- a spot that only a comment makes understandable where a name, a small type or a small function could;
- a function with two jobs, deep nesting, a condition repeated in several places;
- detours without benefit: a parameter with only one value, a wrapper that only passes through, an
  abstraction with one implementation and no test that needs a second;
- a comment that no longer matches the code or only retells it;
- the same error or state translated in several places instead of one.

**Duplicates and patterns**

- **Search for duplicates actively.** For every new function, constant, exception and helper, `grep` the
  whole repository for the same or similar names, literals and flows, especially in `moodle/mods/`,
  `downloader/`, `utils.py`, `gui/workers.py` and `main.py`. Every duplicate is a finding with all
  locations.
- **Point out refactoring.** If the touched code and its direct surroundings can be cut, merged or named
  more clearly, that is a finding, also for older code when the ticket copies or continues its pattern.
- **Keep patterns consistent.** If the ticket solves something differently from an existing provider
  (error handling, version guards, path building, config options), either the ticket or the old code is
  aligned; the finding says which side and why. Two patterns side by side do not stay.

Every finding of this part names the change (what goes where, what it is called afterwards), the gain,
the rough effort (small, medium, large) and whether it belongs to this ticket.

### Docs and plan

- The record step of docs/agents.md section 5 is done: ticket status, Decision and Log, `plan/STATUS.md`,
  `docs/coverage.md`, `docs/gaps.md`, `docs/roadmap.md`, ROADMAP.md numbers, user docs under `docs/user/`
  when behaviour or options changed, translations when GUI strings changed, `log/devlog.md`.
- Progress numbers are honest (docs/agents.md "Reporting progress honestly"): measured or estimated is
  stated, partial work is not counted as done.
- Not findings before the merge: the merge box of the Definition of Done, the ticket status `done`, and
  in an orchestrated run `plan/STATUS.md` and `log/devlog.md`, which the orchestrator writes.

## Step 5: Result

In English, plain ASCII punctuation, no dashes.

1. **Verdict** in a few sentences: can this be merged, and what must be fixed first? Which commit the gates
   ran on.
2. **Requirements:** a table with requirement, source, state (implemented, partial, missing) and evidence.
3. **Findings**, ordered by weight:
   - **Blocker:** a requirement or acceptance box missing, an AGENTS.md rule broken, a red gate, a weakened
     test, a secret leak, a writing or view logging call.
   - **Important:** architecture, tests or docs not according to the rules, clearly worse maintainability,
     duplicate code, unverified Moodle behaviour the ticket depends on.
   - **Note:** smaller improvements, and refactoring around the ticket that does not belong to it. Larger
     items become a proposal; say whether they fit the topic of this ticket.

   Every finding with `file:line`, the broken requirement or rule with its source, and a concrete fix.
4. **Structure and readability** as its own section: one paragraph on how the code reads for someone who
   does not know the project, what is cut well and where they stumble. Below it the maintainability
   findings, ordered by gain, each with change, effort and "this ticket" or "proposal". The section is
   always there, even if it only says the structure holds.
5. **Questions** for the maintainer, when a requirement is unclear or ticket and docs contradict each other.
6. **Not checked:** what the review did not read or run, and in a split review, which findings are not
   verified.

There is no limit on the number of findings. If there are none, say so clearly. Never invent findings to
fill the list.
