# Moodle-DL: rules for agents and contributors

These rules apply to every human and AI contributor. `CLAUDE.md` holds the working instructions; this
file holds the rules that must never be broken. When the two disagree, this file wins.

**The goal.** Moodle-DL downloads everything a student can see in their Moodle courses (ideally 100% of
it), quickly and incrementally, configurable down to the single item, and makes it available to the
student and to AI agents (CLI, GUI, MCP) so they can learn with it. Logging in must be as comfortable
as in the official Moodle app, with every login method it supports. In the long run Moodle-DL also runs
as a server application that students use from their phone. Every rule below serves that goal without
putting the student's account, data or university at risk.

## 0. Never crash, never lose data

Students run Moodle-DL unattended (cron, Docker, the GUI in the background) and trust it with their
course archive. A Moodle error, an unknown module, a malformed response, a broken external link, a
corrupt config or database, a full disk or a bad MCP parameter must produce an error the user (or
agent) can act on, and the run must go on with everything else. **This outranks feature work:** fix a
crash before building on top of it.

1. **One bad item never aborts the run.** Wrap the work per course, per module and per file. Report
   the failure (log, failed tasks list, notification, MCP result) and continue. A Moodle exception for
   one forum discussion (#240) must cost that discussion, not the sync.
2. **Treat every Moodle response as hostile.** Fields can be missing, `null`, the wrong type, HTML
   where text is expected, or a Moodle error object instead of the expected list. Use `.get()` with a
   correct default, check types before iterating, and never index into lists without checking.
3. **Never destroy a student's files.** Downloads go to a temporary name and are moved into place when
   complete. A changed file keeps its previous version (the `_old` copy) unless the user configured
   otherwise. Moodle-DL never deletes anything the user did not ask it to delete.
4. **The database is the user's history.** `moodle_state.db` migrations are forward only, run in a
   transaction, are covered by a test that migrates a database from every older schema version, and
   never drop data the old version could read.
5. **Config must survive every version.** Unknown keys are kept, missing keys get defaults, a wrong
   type gets a clear error that names the key. Writes are atomic.
6. **Prove it.** Every crash fix comes with a regression test that failed before the fix.

## 1. Read-only towards Moodle

Moodle-DL never changes anything on a Moodle site. It must not submit, post, reply, enrol, unenrol,
start or finish attempts, mark activities as viewed or completed, change preferences or send messages.

- Do not call web service functions that write or log events: in practice anything with `_view_`,
  `_submit`, `_save`, `_add`, `_create`, `_update`, `_delete`, `_start_attempt`, `_process_attempt`,
  `_launch_attempt`, `_enrol_` or `core_completion_update_` in its name. Many `*_view_*` functions
  look harmless but trigger completion and appear in the teacher's activity logs. `mod_quiz_get_attempt_summary` and
  `mod_quiz_get_attempt_access_information` belong to them too: their names do not show it, but they can hand in the open
  attempt of the student. The first one has an exception, see below.
- If a feature seems to need a writing call (for example temporary self enrolment in #236), stop and
  record it as a decision for the maintainer in the ticket. Do not implement it.
- **The one exception: an opt in that logs a view.** A content kind that can only be downloaded through
  a page that logs a view (today the cookie mods `lti`, `kalvidres` and `helixmedia`) may offer it as an
  option, if all of this holds: off by default, also for existing configs; labelled in the config
  reference and the GUI with "Teachers see a view, and the activity may count as completed" or equally
  clear words; the page is fetched only for the first download of a module, never on later syncs; and
  the request only reads. It never covers anything that submits, posts, enrols or changes data.
- **The same exception for submissions and lessons,** whose data is only reachable through web service
  functions that log a view (`mod_assign_get_submission_status`, `mod_lesson_get_page_data`). They keep their
  options with the label. A call that can log a view of something already read is made only after Moodle reported
  a change of the activity. An assignment that showed no feedback yet may be asked again, because that call logs
  no view until there is feedback to see. Of a lesson, only pages the student has reached are read; others only
  with an option of their own, off by default. `download_submissions` also covers `feedback_downloaded`, which
  Moodle 5.1 and later log for each download of a feedback file.
- **A known exception: the list of quizzes.** `mod_quiz_get_quizzes_by_courses` has the only introductions of quizzes, but for each quiz
  that needs the Safe Exam Browser Moodle logs "access prevented" in the name of the student. A course with
  such a quiz is asked only if it is new, if a quiz is new, changed or gone, and in a full sync (`moodle_dl/moodle/quiz_list.py`).
  Only with `download_open_quiz_attempts`, `mod_quiz_get_quiz_access_information` is asked which rules block a quiz, which logs two more
  entries for one such quiz of the course, when it is new and after each change of it (`moodle_dl/moodle/quiz_rules.py`). If this
  question fails without an answer, it is asked again after each change of the course, and otherwise at most once a day. If a quiz is
  blocked by a rule of a plugin, the list is asked for once more when this quiz opens by its date. If this quiz can be opened then, or
  loses its rule, and the course also has an exam, the exam is asked about too.
- **An exception that the maintainer allowed: open quiz attempts.** With `download_open_quiz_attempts`, off by default, also for
  existing configs, `mod_quiz_get_attempt_summary` is called for an open attempt. If its time were over, Moodle would hand it in. So
  only `moodle_dl/moodle/open_attempts.py` calls it, never twice for one look (no repetition, no kept connection, no redirect), and only after all checks of
  `find_reason_against_reading()` with fresh lists and the time of the server. What is missing or odd means no call. The risk that stays, a teacher who changes
  the time in this moment, stands beside the option everywhere.
- `tests/core/test_sync.py::test_sync_only_calls_read_only_web_service_functions` enforces this for the
  sync path; extend its scenario when you add a content provider.

## 2. Secrets and personal data

Tokens, private tokens, passwords, session cookies, autologin keys and SSO callback URLs are
credentials for the student's university account.

- They never appear in logs (`log_failed_request` censors them; keep it that way for every new call),
  test fixtures, screenshots, commits, issues, PR texts, MCP results or MCP resources. Config output to
  agents is redacted.
- Tests never use a real Moodle account. Fixtures recorded from a real site (`--log-responses`) are
  anonymised before they are committed: no real names, emails, user ids, course names that identify a
  person, tokens or URLs of a real site.
- Course material belongs to its authors. Moodle-DL downloads it for the student's personal use only.
  Never commit downloaded course material, and never upload it anywhere.
- When you fetch anything for research, send no personal details (no names or emails in user agents,
  headers or URLs).

## 3. Be a good citizen on Moodle servers

University servers are shared and sometimes slow. Respect `max_parallel_api_calls` and
`max_parallel_downloads`, retry only retryable errors with backoff, prefer incremental calls
(`core_course_get_updates_since`, `core_course_check_updates`) over full rescans when they exist,
and use a web service function instead of scraping HTML whenever one exists.

## 4. Licences and references

- Moodle-DL is GPL-3.0. Every dependency must be GPL-3.0 compatible (MIT, BSD, Apache-2.0, LGPL,
  GPL-3.0, MPL-2.0, Unlicense, PSF...). If a licence is unclear, leave the dependency out and ask.
- Moodle itself is GPL-3.0 or later and the Moodle app is Apache-2.0. Both are our primary references
  and may be read and ported (see [docs/references.md](docs/references.md)). When you port logic, name
  the source file and the commit or tag in a short comment so the next agent can compare.
- Assets (icons, images) must be openly licensed and listed with author, source and licence in the
  same change. Screenshots in the repository show only Moodle-DL with fake course data.

## 5. Engineering rules

1. **Layering.** The core (`config`, `core`, `database`, `downloader`, `moodle`, `notifications`,
   `types`, `utils`) never imports a front end (`cli`, `gui`, `main`, later `mcp`) or Qt. Front ends never import
   each other. `lint-imports` enforces this (contracts in `pyproject.toml`); a new package gets a
   contract in the same change.
2. **One implementation, many front ends.** Business logic lives in the core and is called the same way
   by the CLI, the GUI and the MCP server. No logic in Qt widgets, wizards or MCP handlers beyond
   argument parsing and presentation. Code that exists twice is a gap to close, not a pattern to copy.
3. **Everything is agent drivable.** Every user visible capability is reachable without a human: from
   the CLI with machine readable output and from MCP. Every GUI widget an agent may need gets a stable
   `objectName`.
4. **Tests are the gate.** Every change comes with tests. `uv run python scripts/ci.py` must pass
   before a change is done. Never weaken, skip or delete a test to get green; fix the code, or mark a
   known bug with `xfail(strict=True)` and a ticket id.
5. **Configurable, with good defaults.** Every new content kind can be switched on and off globally and
   per course, and the default is what most students want.

## 6. Git: branches, commits, merges and pushes

The maintainer allows agents working on a ticket in this repository to create branches, commit, merge
and push to `origin`, as follows. This is a standing permission for ticket work and for
pull requests of contributors in the `contributor-prs` skill; it covers nothing else.

1. **One branch per ticket.** Start every ticket on a new branch from the current local `main`:
   `git switch -c t-025-login main` (ticket id plus a short slug). Never work on `main` directly.
   In an orchestrated run, small related tickets can share one branch, named after the first, and a big ticket can
   have a branch for each stage.
2. **Commit properly.** Small, coherent commits, each one green (`uv run python scripts/ci.py` or at
   least `--fast` while iterating; the full gate before the last commit). Message: `T-025: <what changed>`,
   one ticket id per commit (`PR 325: ...` on a contributor's branch without a ticket), without a `Co-Authored-By` line or other attribution. Stage files by name;
   never commit `plan/`, `log/`, `reference/`, downloaded material, config files with tokens or
   screenshots of real data.
3. **Merge into `main` when the ticket is done** (Definition of Done met): if `main` moved, merge `main`
   into the ticket branch first and run the full gate again; then `git switch main` and
   `git merge --no-ff t-025-login`, run the full gate on `main`, and delete the merged branch
   (`git branch -d t-025-login`). The merge commit keeps each ticket visible as one unit. A branch with a
   pull request is merged through it instead, see rule 7.
4. **Unfinished work stays on its branch.** If a session ends before the ticket is done, leave the branch
   unmerged with green commits and note its name in the ticket log and `plan/STATUS.md`. The next agent
   continues on that branch.
5. **Push only ticket branches.** An implementing agent may push its own ticket branch
   (`git push -u origin t-025-login`). If a contributor allows no edits, the session of the `contributor-prs` skill may push a
   branch `pr-325` with the commits of the contributor and open a pull request for it. Nobody but the maintainer pushes `main`. Before every push, check the
   new commits for closing keywords (`fixes`, `closes`, `resolves` before an issue number): issues close
   only after a release. When the maintainer pushed or a pull request was merged, look at the CI runs
   (`gh run list --branch main`); a red run is fixed like a red gate.
6. **Never rewrite or discard history:** no force push, no pushing tags, no push to a remote other than
   `origin` (one exception: the session of the `contributor-prs` skill, never one of its agents, pushes to the head branch of an
   open pull request against this repository, if `maintainerCanModify` is true, after the review and a green gate, without force
   and to no other branch of the fork), no `reset --hard`, no rebase of `main` or of a pushed branch, no
   amending of pushed or merged commits, no deleting unmerged branches (local or on `origin`), no
   `git clean` of untracked files you did not create.
7. **Issues and pull requests: only the orchestrator, and only like this.** The orchestrator (the
   `orchestrate` or `contributor-prs` skill, or the maintainer's own session) may comment on issues and pull requests, edit and
   close them, and open a pull request for a ticket branch. Implementing agents, reviewers and the
   unattended loop only read.
   - A pull request for a ticket branch exists so that the CI and the maintainer can check the branch before
     it reaches `main`. When the review is done and its CI is green, the orchestrator asks the maintainer.
     Only after the maintainer's ok, for this pull request or for the whole run with conditions that it meets, it is merged, with a merge commit
     (`gh pr merge <n> --merge`). Then the merged branch is deleted locally; GitHub deletes it on `origin` by itself.
   - A comment is short, factual and in English, never promises a date, contains no personal data, and
     ends with the line `(Written by an AI agent for the maintainer.)`.
   - An issue is closed only after a release contains the fix (with a comment that names the version),
     as a duplicate (with a link), or when the maintainer said so for this issue.
   - A pull request is closed when `main` already contains what it changes (for example a Dependabot PR
     after the dependency was updated), with a comment that names the commit. A contributor's pull
     request is closed only when the maintainer said so for this pull request.
   - Nobody asks a contributor for changes. The `contributor-prs` skill makes them on the branch of the contributor, keeps
     the commits that are there, and says in one comment what was changed and why. Foreign code is read before it runs.
8. **Nothing else goes to GitHub.** Agents never open issues, never merge a pull request without the
   maintainer's ok (rule 7), never review one on GitHub, never create releases or tags, never rerun or start workflows (one exception: the `contributor-prs` skill
   allows the waiting CI of a contributor's commit that it has read, only with its script `approve-ci.sh`) and never change
   repository settings or secrets. Releases are the maintainer's.

## See also

- [CLAUDE.md](CLAUDE.md): session start and working instructions
- [docs/agents.md](docs/agents.md): driving Moodle-DL as an agent, the autonomous work loop, Definition of Done
- [docs/code-guidelines.md](docs/code-guidelines.md): clean architecture, services, naming, comments, writing style
- [docs/architecture.md](docs/architecture.md): how the code is built and where it is going
- [docs/development.md](docs/development.md), [docs/testing.md](docs/testing.md): setup, gates, test harness
- [ROADMAP.md](ROADMAP.md), [docs/coverage.md](docs/coverage.md), [docs/gaps.md](docs/gaps.md): where we stand and what to work on
