# Agents

Moodle-DL is meant to be driven by AI agents (to help a student learn) and is largely built by them.
Part 1 covers using Moodle-DL from an agent. Part 2 covers developing Moodle-DL as an agent.

# Part 1: driving Moodle-DL

## 1. Today: the CLI

Everything the CLI can do runs without a terminal prompt once a `config.json` exists:

```sh
moodle-dl --path ~/moodle                              # sync: fetch changes, download, notify
moodle-dl --path ~/moodle --full-sync                  # also read old forum posts and events again
moodle-dl --path ~/moodle --clean-quizzes-and-lessons  # old saved pages no longer load scripts, needs no Moodle
moodle-dl --path ~/moodle --without-downloading-files  # mark everything as known without downloading
moodle-dl --path ~/moodle --log-responses              # write every Moodle JSON reply to responses.log
moodle-dl --path ~/moodle --verbose --log-to-file      # full debug log in MoodleDL.log
```

Exit status is 0 on success and non zero on an error. The interactive wizards (`--init`, `--config`,
`--new-token`, `--change-notification-*`) need a human or the GUI. Making every option scriptable
and every result machine readable is ticket work (see [gaps.md](gaps.md) G3).

## 2. Planned: the MCP server

`moodle-dl mcp` will serve the Model Context Protocol on stdio, so an agent can configure Moodle-DL,
run syncs and work with the downloaded material: find lecture notes, read them, list deadlines,
summarise what is new. The design, the tool list and the conventions are in [mcp.md](mcp.md). Until it
lands, use the CLI.

## 3. Verifying GUI work

Before a change of the GUI is built, a designer agrees with it. The way it takes, and which bug fix needs none: [gui-design.md](gui-design.md) section 1. That guide also has
the rules, components and words for every screen: read it before you change one.

Look at the result of every GUI change:

1. Drive the feature in a test under `tests/gui/` with `qtbot` against the fake Moodle site
   (`tests/fake_moodle.py`): set inputs, click by widget, wait for the worker with `qtbot.waitUntil`.
2. Assert on widget state and on the files and config the action produced.
3. Call `shot(main_window, '<name>')` for every state you changed, run with
   `QT_QPA_PLATFORM=offscreen MOODLE_DL_UI_SHOTS=<dir>` and open the PNGs.
4. Look at the touched pages in all states, languages, themes and sizes: `uv run python scripts/make_page_pictures.py <page>`
   ([development.md](development.md) section 8).

Screenshots you commit show only Moodle-DL with fake data ([AGENTS.md](../AGENTS.md) section 2).

# Part 2: developing Moodle-DL

## 4. Orientation, in this order

1. [AGENTS.md](../AGENTS.md): absolute rules.
2. [CLAUDE.md](../CLAUDE.md): working instructions and non-negotiables.
3. [ROADMAP.md](../ROADMAP.md) for the summary, then [gaps.md](gaps.md) (ranked shortfalls),
   [coverage.md](coverage.md) (what we download, content kind by content kind) and
   [roadmap.md](roadmap.md) (milestones, current focus).
4. [architecture.md](architecture.md), then the code and tests you will touch.
5. [development.md](development.md) and [testing.md](testing.md).
6. For Moodle behaviour: [references.md](references.md) and [moodle-api/](moodle-api/).

Maintainers also keep a local planning folder, `plan/` (gitignored). It holds the status file, the
execution plan and one file per ticket. If you don't have it, everything you need is in the public docs;
pick a [gaps.md](gaps.md) entry or a GitHub issue.

## 5. Autonomous work loop

1. **Orient.** Take the next open ticket from `plan/STATUS.md` (or the highest ranked open gap). Read
   the ticket, the code it touches and the relevant Moodle source and Moodle app code. If the ticket
   already has a branch, continue on it; otherwise create one from `main`
   (`git switch -c t-<n>-<slug> main`, [AGENTS.md](../AGENTS.md) section 6).
2. **Research the best solution, not the first one.** Every ticket asks for the best possible solution.
   Look at how the Moodle app solves it (its prefetch handlers are exactly "download this activity for
   offline use"), which web service functions exist in every supported Moodle version, and what the
   ticket's users actually asked for in the GitHub issue and its comments. Write the chosen approach and
   the rejected alternatives into the ticket before coding.
3. **Plan tests first.** Write the acceptance test (usually a fake Moodle scenario plus the expected
   files on disk) before the code.
4. **Implement and test**, committing each green step on the ticket branch as `T-<n>: ...`.
5. **Verify.** Run `uv run python scripts/ci.py`. For GUI work, look at the screenshots (section 3).
6. **Record.** Update the ticket (status, what was done, what is still open), [coverage.md](coverage.md)
   and [gaps.md](gaps.md) when a content kind or gap moves, the user docs in [user/](user/) when
   behaviour or options change, `plan/STATUS.md` and `log/devlog.md`.
7. **Merge.** Commit the last changes, merge `main` into the branch if it moved and rerun the gate, then
   merge the branch into `main` with `--no-ff`, run the full gate on `main` and delete the branch. The
   maintainer pushes `main`. A branch with a pull request is merged through it after the maintainer's ok
   ([AGENTS.md](../AGENTS.md) section 6 rules 5 and 7). Then move on to the next ticket.

Steps 5 to 7 are what the `ticket-finish` skill in `.claude/skills/` does, including a review by a fresh
agent that does not know your session, before the merge.

To run this loop unattended, one fresh agent per ticket, with waiting for usage limits and a health
check after each agent, use `tools/agent_loop.py` ([../tools/README.md](../tools/README.md)). To work on
several tickets in parallel, each in its own git worktree with independent review rounds, use the
`orchestrate` skill in `.claude/skills/`.

## 6. Decision rules

Don't block on choices you can make yourself:

- **Behaviour.** Match what the Moodle web interface and the Moodle app show the student: the same
  names, the same order, the same grouping. If that is not decidable, choose what most students would
  expect, make it configurable if reasonable, and describe it in the document of its topic, as it is and without history.
  Name a rejected way there only if somebody would otherwise build it again, in one sentence with the reason.
- **Compatibility.** Support every Moodle version the tool supports today. Check `MOD_MIN_VERSION` style
  guards against the version a web service function was introduced in (the function's `db/services.php`
  and its upgrade notes).
- **Ask the maintainer only about:**
  - anything that writes to Moodle or changes the student's account (AGENTS.md section 1);
  - dependencies with licences outside the allowlist, or heavy new dependencies;
  - storing or sending personal data in a new way (new notification channel, telemetry, uploads);
  - breaking changes to the config file, the database schema or the download folder layout that an
    automatic migration cannot handle;
  - spending money, publishing, releasing, anything on GitHub beyond the pushes AGENTS.md section 6
    allows;
  - destructive git operations (anything [AGENTS.md](../AGENTS.md) section 6 rule 6 lists);
  - a new ticket. Work that fits the topic of the running ticket is done there, if nothing speaks against it;
  - anything AGENTS.md leaves unclear.

## 7. Definition of Done

A ticket is done when:

- [ ] the behaviour lives in the core and is reachable from the CLI (and from MCP once it exists);
- [ ] the GUI exposes it where a student would look for it, with translated strings (`tr()`) and
      updated `.ts` catalogs, and new widgets have an `objectName`;
- [ ] it is configurable globally and per course where that makes sense, with a sensible default;
- [ ] new content has an option of its own from the start, globally and where possible per course. It is on by default only if collecting it needs no extra call;
- [ ] files that an older archive lacks arrive after an update only if a normal sync reads their source anyway. What a sync skips, because it has not changed, gets
      them only in a full sync, and the full sync says so;
- [ ] an update improves files that are saved already only if the user explicitly agrees. That links in saved pages lead to the local copies is upkeep
      and needs no consent;
- [ ] tests cover it: a fake Moodle scenario for the happy path, hostile input (missing fields, Moodle
      error objects, old Moodle versions), and the second run that must download nothing;
- [ ] a GUI change was agreed with a designer if [gui-design.md](gui-design.md) section 1 asks for one, a new rule, word or component stands in that guide, the change has a `tests/gui` test, and you looked at its screenshots,
      also after an action with a long error text;
- [ ] all gates pass (`uv run python scripts/ci.py`);
- [ ] a fresh agent reviewed the branch (`ticket-review`); Blocker and Important findings are fixed or
      answered with an argument in the ticket log;
- [ ] user docs, [coverage.md](coverage.md), [gaps.md](gaps.md) and the ticket are updated;
- [ ] it is committed on its ticket branch with the ticket id and merged into `main` with `--no-ff`,
      the full gate passes on `main` after the merge, and if it has a pull request, its CI run is green.

### Working with a real Moodle

Every worktree can run its own local Moodle with seeded courses (`tools/moodle_instance.py`). The way from a
question to a test:

1. `up` starts and seeds it, `token --path <scratch>` writes a config, `moodle-dl --path <scratch>` syncs.
2. Look at the course in the browser with Playwright and compare it with the files on disk.
3. Change something, `snapshot <name>` to keep it, `reset` for the seeded state.
4. Record the answers with `--log-responses` or `ws <function>`, anonymise them and turn them into a fake site
   scenario ([testing.md](testing.md) section 2).

The `moodle-check` skill in `.claude/skills/` has the details, the commands are in
[../tools/moodle-instance/README.md](../tools/moodle-instance/README.md).

### Reporting progress honestly

[ROADMAP.md](../ROADMAP.md) and [coverage.md](coverage.md) keep two numbers: **content breadth** (is
there a downloader for this content kind?) and **verified** (does a test prove it against a Moodle
response?). When you update either:

- say how a number was obtained: *measured* (counted rows, a test you ran) or *estimated*;
- count a partial implementation, a workaround through yt-dlp or an untested path as partial, never as
  done;
- record known bugs and limitations in [gaps.md](gaps.md) and the ticket, not only what works;
- don't raise a percentage without evidence a reviewer can rerun.
