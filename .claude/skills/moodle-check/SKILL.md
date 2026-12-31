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
- Scratch configs and downloads go to a folder outside every checkout. `token --path` refuses a folder in one.
- The rule that Moodle-DL only reads (AGENTS.md section 1) is about the product. In this instance you may
  click, submit and change what you like; `reset` brings the seeded state back.

## 1. Start

```sh
python3 tools/moodle_instance.py up                    # --version 5.3 for the latest release
python3 tools/moodle_instance.py token --path <scratch>
uv run moodle-dl --path <scratch>
```

**Run the first `up` of a version on a machine in the background** (`run_in_background`, or `nohup` with a log
file). It downloads about 1 GB and installs for minutes, longer than a shell command may take, and an
installation that is cut off starts from zero. Afterwards `up` restores the `seeded` snapshot in about 20 s
(`snapshots` shows whether there is one). Check behaviour that depends on the version in both versions.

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

This browser blocks `file:` addresses. To look at a saved page (an HTML file of a sync), use headless Chromium
through Python Playwright (see Rules).

All instances share the host `localhost`, and cookies do not know ports: logging in to a second instance in the
same browser ends the session in the first.

## 3. Compare with a sync

1. List what the student sees: the course page in the browser, or
   `ws core_course_get_contents courseid=<id>`.
2. List what arrived: `find <scratch> -type f | sort`.
3. Every item the page shows is on disk, has a row in docs/coverage.md that says why not, or is a finding.
4. Sync again: the second run downloads nothing.
5. Change something as the teacher or with `sql`, sync, and check what Moodle-DL reports.

**Nothing may be logged in the name of the student.** The seeded state holds no such event, so after a sync the list must be
empty:

```sh
python3 tools/moodle_instance.py reset
python3 tools/moodle_instance.py token --path <scratch>
uv run moodle-dl --path <scratch>
python3 tools/moodle_instance.py views                 # only the CSV header: nothing was logged
```

- Each line is an event with origin (`ws` a web service, `web` a page) and course module id: all of web services except
  the call itself, for example an attempt that was handed in, and the views, downloads and reviewed quiz attempts of pages.
  Do not use the browser as the student between `reset` and `views`; it logs too.
- Exception: `download_submissions` and `download_lessons`, which `token --path` turns on. The first sync logs one
  `feedback_viewed` per assignment with feedback and one view per lesson page the student has reached, a second sync nothing more.
  Moodle 5.1 and later also log one `feedback_downloaded` per feedback file. Set them to
  `false` in the `config.json` to check everything else.
- The page "Completed by viewing" in the last section of the showcase course must stay uncompleted.
- The last label of that section links to a forum discussion, a folder download, the dashboard, the course and
  the page above. To check that a sync does not follow them, also set `download_linked_files` and
  `download_also_with_cookie` to `true` and use an https instance.
- Cookie content needs an https instance and options that `token --path` leaves off (README, section https). The
  options named `download_<mod>_and_log_view` log one view per activity, as their name says.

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
   `http://moodle.invalid`. Known tokens, keys and passwords are already `[censored]`, others are still possible.
   Check with `grep -nE 'localhost|token|privatetoken|sesskey|accesskey'`.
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
