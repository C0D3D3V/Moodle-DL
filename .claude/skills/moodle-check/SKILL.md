---
name: moodle-check
description: Checks Moodle-DL against a real local Moodle. Starts and seeds the Docker instance of this worktree, logs in as a test user through the web service and in the browser with Playwright, compares what the web interface shows with what a sync downloads, checks that a sync logs no view, and turns real responses into an anonymised fake site scenario. Use it to research Moodle behaviour, reproduce a bug, build or review a content provider, when ticket-finish or ticket-review needs evidence from a real Moodle, and when the user says "check against Moodle", "start the test Moodle" or "record a response".
argument-hint: [T-xxx] [--version 4.5|5.3]
---

# Check against a real Moodle

The fake site (`tests/fake_moodle.py`) knows only what we taught it. This skill gives you a real Moodle you
fully control. Reference for all commands and the seeded data:
[tools/moodle-instance/README.md](../../../tools/moodle-instance/README.md).

## Rules

- **Only this local instance.** Never a university site, never a real account. The test users and their
  password are in the README; they work nowhere else.
- **Your worktree, your instance.** Name and port come from the worktree, so `reset` and `restore` cannot
  disturb another agent. Run the script from your own checkout, and never touch the instance of another
  worktree with `--instance`, unless you are the orchestrator who cleans up.
- **The browser is shared.** There is one Playwright MCP browser per session. In a parallel run only one
  agent uses it at a time; the orchestrator says who. Without it, use `curl`, `ws` and `sql`, or Python
  Playwright in your own process (`uv run --with playwright python script.py`, with
  `executable_path='/usr/bin/chromium'`).
- **Never touch other containers.** Use the script, not `docker stop`, `docker rm` or `docker prune`.
- Scratch configs and downloads go to a folder outside the repository. The script refuses any other.
- The rule that Moodle-DL only reads (AGENTS.md section 1) is about the product. In this instance you may
  click, submit and change what you like; `reset` brings the seeded state back.

## 1. Start

```sh
python3 tools/moodle_instance.py up                    # --version 5.3 for the latest release
python3 tools/moodle_instance.py token --path <scratch>
uv run moodle-dl --path <scratch>
```

The first `up` on a machine downloads images and the Moodle source and installs Moodle. Later ones restore
the `seeded` snapshot. Check behaviour that depends on the version in both versions.

## 2. Look at Moodle in the browser

Load the Playwright MCP tools (`mcp__playwright__browser_*`), then:

1. `browser_navigate` to `<url>/login/index.php` (`url` prints the address).
2. `browser_fill_form` with target `#username` (`student`) and `#password` (the test password), then
   `browser_click` on `#loginbtn`. The selectors are the same in both versions. The first page after a start
   or reset takes several seconds; if the click times out, wait and look again instead of navigating away.
3. `browser_navigate` to `<url>/my/courses.php` and open a course, or go to
   `<url>/course/view.php?id=<id>` directly. The ids:
   `sql 'SELECT id, fullname FROM mdl_course'`.
4. `browser_snapshot` gives the page as text; prefer it to screenshots.
   Screenshots go to `.playwright-mcp/` in the main checkout (ignored by git); delete your own afterwards.
5. `browser_close` at the end.

All instances share the host `localhost`, and cookies do not know ports: logging in to a second instance in the
same browser ends the session in the first.

## 3. Compare with a sync

1. List what the student sees: the course page in the browser, or
   `ws core_course_get_contents courseid=<id>`.
2. List what arrived: `find <scratch> -type f | sort`.
3. Every item the page shows is on disk, has a row in docs/coverage.md that says why not, or is a finding.
4. Sync again: the second run downloads nothing.
5. Change something as the teacher or with `sql`, sync, and check what Moodle-DL reports.

**No view may be logged.** Moodle writes every view to its log. Run this before and after a sync; the number
stays the same:

```sh
python3 tools/moodle_instance.py sql "SELECT count(*) FROM mdl_logstore_standard_log
  WHERE action = 'viewed' AND userid = (SELECT id FROM mdl_user WHERE username = 'student')"
```

If it grew, select `eventname, contextinstanceid, origin` of the new rows. The page "Completed by
viewing" in section 6 of the showcase course must also stay uncompleted (`mdl_course_modules_completion`).
Content that needs cookies is fetched only on an https instance (README, section https).

## 4. Snapshots

- `snapshot <name>` before an experiment you want to repeat, `restore <name>` to repeat it. Put the ticket
  into the name (`t-019-lesson-essay`): all worktrees see the same snapshots.
- A snapshot is a tool for a session, not a fixture. Data that a test or another ticket depends on becomes a
  step in `tools/moodle-instance/php/`, and the seed must still work with every supported version.
- Delete your own snapshots with `delete-snapshot <name>` when the ticket is done.

## 5. Record a response for the fake site

1. Get the real answer, either one function with
   `ws <function> 'courseids[0]=<id>'`, or a whole sync with
   `uv run moodle-dl --path <scratch> --log-responses` and its `responses.log`.
2. Cut it down to the fields and items the test needs. Keep Moodle's types and odd values: they are the
   reason to record.
3. Anonymise. The seed data is invented, so the site URL is the main thing left: replace it with
   `http://moodle.invalid`. `responses.log` also holds the token of each request; copy only the answer.
   Check with `grep -nE 'localhost|token|privatetoken|sesskey'`.
4. Small answers go into the test, large ones to `tests/fixtures/<scenario>/<function>.json`
   (docs/testing.md section 2). When the test loads them, it replaces `http://moodle.invalid` with
   `fake_moodle.base_url`. Files the scenario downloads are registered with `fake_moodle.add_file(...)`.
5. Name the Moodle version the answer came from in the test, so the next agent can record it again.

## 6. Finish

```sh
python3 tools/moodle_instance.py down                  # --delete-data when the ticket is done
```

Report what you checked with version, commands and result. A difference between Moodle and Moodle-DL that does
not belong to your ticket is a proposal for a new one, with the steps to reproduce it.
