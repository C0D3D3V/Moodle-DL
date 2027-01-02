# Where Moodle-DL falls short

> **Last reviewed:** 2026-10-23 · **Last updated:** 2027-01-01 · **Change:** G7: subsections have folders

Every known shortfall, one entry each, ranked by how much it holds back the goal: everything a student
can see, downloaded fast and configurably, and usable by agents for learning. This is the work list:
take the highest ranked entry nobody is working on. When you close part of one, update its evidence and
estimate here and the matching rows in [coverage.md](coverage.md).

Hours are agent hours for one agent working sequentially, including tests and docs; they are
estimates. `T-...` are local plan tickets, `#n` GitHub issues.

## Summary

| # | Gap | Kind | Impact | Estimate | Tickets |
|---|---|---|---|---:|---|
| G14 | Read only rule | guard | high | 7 to 13 h | T-004, T-062 |
| G1 | One core for all front ends | architecture | blocks MCP and the GUI expansion | 13 to 20 h | T-002, T-004 |
| G2 | Robustness of a sync run | stability | high | 15 to 25 h | T-005, T-006, T-030 |
| G3 | Agent drivability (scriptable CLI, MCP) | automation | high | 45 to 75 h | T-003, T-020 to T-023, T-050 |
| G15 | Learning support: deadlines, what changed, calendar, reminders | learning | high | 45 to 75 h | T-042 to T-046 |
| G4 | Missing content kinds | coverage | high | 90 to 145 h | T-014 to T-018, T-039 to T-041, T-053 to T-057, T-060 |
| G5 | Granular download options | configuration | high | 30 to 50 h | T-010, T-047, T-048, T-058 |
| G6 | Change detection | correctness | medium high | 10 to 18 h | T-011 |
| G7 | Folder layout and naming | usability | medium high | 16 to 26 h | T-012, T-049 |
| G8 | GUI completeness | usability | medium high | 30 to 50 h | T-027, T-028, T-029 |
| G9 | Login as comfortable as the Moodle app | access | high | 15 to 25 h | T-025 |
| G10 | Verification against real Moodle | quality | high | 20 to 35 h | T-035, T-004, T-007 |
| G11 | Large downloads and incremental sync | performance | medium high | 12 to 20 h | T-013, T-034 |
| G12 | Distribution and languages | platforms | low medium | 14 to 26 h + human | T-009, T-031, T-051, T-059 |
| G13 | Phones and server mode | platforms | medium (long term) | 2 to 3 h, then spike 6 to 10 h | T-052, T-036 |

## G14. Read only rule
- **Done:** no request opens a Moodle page that logs a view ([AGENTS.md](../AGENTS.md) section 1), checked
  for every request and redirect. `lti`, `kalvidres` and `helixmedia` need one, so each is an opt in that is
  off by default and opens the page once.
  Submissions and lessons (both off by default) are read through functions that log a view, and only again when
  Moodle reports a change.
- **Missing:** a check of the web service functions (T-004). Several functions typed `read` in
  `db/services.php` also log views, so a check by type alone is not enough. A view free LTI launch (T-062).
- **Limit:** redirects inside yt-dlp's optional `curl_cffi` client are not checked, only the first URL. For some streams yt-dlp starts
  ffmpeg, which follows redirects by itself. It gets headers and cookies as arguments, which every user of the computer can see (never the token).
- **Limit:** if a server puts the token into a redirect in another form than plain or percent encoded, for example base64, it is not recognised.
- **Limit:** if the web server in front of a Moodle asks for a user name and a password of its own, files and pictures in texts fail
  with 401 in every run, because that password goes only to the web service. Nothing is lost, and each run tries them again.
- **Limit:** a session cookie that a Moodle with https sets anew during a download, without `Secure`, can follow a redirect to http in the same answer.
- **Evidence:** `moodle_dl/moodle/page_guard.py`, `moodle_dl/moodle/remembered_answers.py`,
  `tests/core/test_view_logging.py`, `tests/core/test_remembered_answers.py`.

## G15. Learning support
- **Missing:** a list of open deadlines with submission state, change reports that say what changed
  (old and new due date, revised instructions, new grade), a calendar file for the phone, reminders,
  digests and notification rules per channel, a built in scheduler. Other tools are built around
  exactly these (T-000 compared 16 of them).
- **Evidence:** calendar events are stored only as HTML files (`moodle_dl/moodle/mods/calendar.py`);
  notifications say "modified: X" without a diff.
- **Impact:** the archive helps a student learn only if they also learn what is due and what changed.

## G1. One core for all front ends
- **Works:** the command line and the GUI use the same functions of `moodle_dl.core` for logins, courses, syncs, stored
  files and skipping, and no setting is global.
- **Missing:** wrong values in the config are not checked when it is read, and mods carry no metadata.
- **Evidence:** [architecture.md](architecture.md) section 1.4. Every option stands in one schema (`moodle_dl/config_schema.py`), from
  which the reference in the user docs is made.
- **Impact:** a wrong type in `config.json` fails late and unclearly, and the GUI still describes every option by hand.

## G2. Robustness of a sync run
- **Missing:** isolation per item for Moodle errors outside of forums (a refused list of all activities of a kind ends the run), a graceful stop on
  SIGINT/SIGTERM with a persistent list of failed items (#209 comments), blocking HTTP inside async
  download code (`downloader/task.py`, ruff `ASYNC210`). Error messages of Moodle in JSON that older versions saved as
  files are replaced, but HTML pages saved under the name of a file are not recognised, and neither are new messages
  that an older version saves after the archive was searched once. A normal sync does not find what an
  older version missed in calendars, and in forums only what is on the first pages of the list of discussions. `--full-sync` finds
  the rest. It also finds an edit that was made during a run that saved a newer post, and a discussion that became visible without a new time, and maybe scheduled
  discussions before Moodle 3.7 (not checked). If the
  server sends no `Date` or a wrong one, a full sync can miss a post that is written while it runs. An event that is added for a date before the last change of a saved one is not found either.
  Events that version 2.3.13 or older saved in another time zone than that of the Moodle arrive a second time, once.
  An event that Moodle sent damaged is skipped, and after its repair a normal sync finds it only if no newer event was saved meanwhile.
  Answers of a question and answer forum that become visible without an own answer, because the student got another role, or later than seven days after the own
  answer, need a full sync or a new post in the discussion. The same holds if Moodle did not list the discussion in a sync between the own answer and that moment, or refused the
  discussion, or a page above or with it, in all syncs of seven days. The search does not go on below a refused page. The normal sync also does not find such answers that older versions missed.
  A discussion that Moodle does not send is noted and tried again (#240), but the student learns it only from the log. If the author of its first or last post is missing in the database, Moodle does not even list the discussion, so nobody notices it. After the repair a normal
  sync finds it only if it is newer than the saved posts, otherwise a full sync does. If a saved post is edited meanwhile, only a full sync finds
  the edit. If a teacher moves a discussion with saved posts to another forum, its posts are saved once more there as soon as the discussion is newer than the newest saved post of that forum, and if a discussion is moved during a full sync, between the two lists, its posts are saved in both forums. A post that is written in the same second as the newest one of its discussion, after a sync has read that, is not noticed before the next post there.
  If Moodle names its files with another host than `config.json`, failed files of forums are not tried again.
  After a move of the Moodle (docs/architecture.md, "A moved Moodle") these things arrive once more, once: a text that has two former addresses mixed, a link that has the address of the Moodle inside of another one,
  and a link of more than 254 characters that is always skipped. If the folder has only texts, links and events, without a file, nobody is asked, and they arrive once more.
  A login back at an earlier address counts as a wrong answer that is taken back, because nobody can tell it from a real move back. So after a real one, texts and links from the time in between arrive once more,
  and each submission or lesson that was read in between is read again, which logs one view for each. After a wrong answer, links to the other Moodle and links to the own one in another spelling count once as deleted and new, and a link to the other Moodle in
  `always_skip_files` leads to the own one. Files that a scan has brought from the other Moodle count as own ones, until the next scan reports them as deleted, and failed files from there are asked for at the own Moodle. If both Moodles were already in the folder
  and the option was used by mistake, the way back gives the remembered answers of the other one to the own one too; only the copy is exact.
  `--init` reads no old settings, so it neither asks nor follows a change of `http` or `www.`; `--moodle-moved-from` with the old address does. Two more changes of `http` or `www.` are not followed: one made by hand in `config.json`, and one where another account logs in at the new spelling before the first one does. If the old Moodle still runs at its address and a text links there, the link leads to the new address after a "yes".
  The same holds for other pages of its host that look like pages of a Moodle, for example `/blog/`. A typed address of a file in a text that was saved before is not pointed to the local copy.
  Files that a Moodle with https lists at another host with http are refused in every run, unless the user allows the server by name (`send_token_unencrypted_to`).
  If Moodle lists a file at another host, an error that this host sends with status 200 is saved as the file, until the next run loads the real one.
  `check_downloaded_answer()` looks only at the saved Moodle, because such an error can end the whole run, and another server must not be able to do that.
- **Impact:** unattended runs lose work or stop early; students don't learn what failed.

## G3. Agent drivability
- **Missing:** non-interactive configuration and JSON output in the CLI; the MCP server
  ([mcp.md](mcp.md)); a local library index that agents can search and read.
- **Impact:** the goal "support a student's learning through agents" is not reachable without it.

## G4. Missing content kinds
- **Missing:** glossary, wiki, H5P, SCORM, BigBlueButton recordings, generic LTI tools,
  grades, completion, course blocks, private files, embedded videos, plugin activities
  (videolecture, the comments of pdfannotator), stealth activities and restriction info
  (also a new quiz in a hidden section, until a full sync, if the course has a quiz that you can not open at the moment: not open yet, already closed, or with the Safe Exam Browser),
  certificates (`mod_customcert`) and badges, Panopto, `mod_hvp`, choice and feedback answers, chat logs
  before 5.0, site home. See
  [coverage.md](coverage.md): 28 rows missing, 11 partial (measured 2027-01-01).
- **Impact:** students miss material; the 100 % goal.

## G5. Granular download options
- **Missing:** switches per content kind, globally, per course and per module (#210), "submissions
  only" (#135), regex filters for URLs (#183), blocking single external URLs (#237).
  Also (T-000): rules over file names, sections and modification dates, course selection rules
  (category, favourites, past courses), what happens when a file changes or the student edited it
  locally, presets for a quick start.
- **Evidence:** `content_type` strings are the only typing ([architecture.md](architecture.md) 1.3).

## G6. Change detection
- **Done:** a renamed activity takes its files, texts and old forum posts to the folder with its new name (#186).
- **Missing:** descriptions and pages of an activity that moved to another section are created again and
  the old ones stay; a file that gets another name inside its activity together with a new content; identical labels downloaded again on every run (#206); a file embedded in a text that is
  replaced under the same name, because Moodle gives neither its size nor its time with the text.

## G7. Folder layout and naming
- **Done:** subsections are folders inside that of their section, without HTML in the name (#252).
- **Missing:** order prefixes matching the course page (#217), grouping by course category (#65), resource name as file
  name (#260). Folders that a move emptied stay, and saved forum posts stay in the old folder.

## G8. GUI completeness
- **Missing:** most options of `config.json` (per course options, filters, external downloaders, yt-dlp
  options, notifications per channel) are not in the GUI; no view of the downloaded library.

## G9. Login as comfortable as the Moodle app
- **Works:** the program looks at the Moodle first and then offers only its ways (#177): user name and password, a button for each
  identity provider, and the page of the university (#234), in the window and with the normal browser. A login that expires leads to a new one, and the
  run goes on.
- **Missing:** the QR code, which waits for an app on the phone.
- **Impact:** login is the first step for every student and the most common reason the tool fails.

## G10. Verification against real Moodle
- **Done:** a local Moodle instance agents can start, seed, snapshot and reset (T-035,
  `tools/moodle_instance.py`, Moodle 4.5 and 5.3).
- **Missing:** a nightly sync against that instance in CI and a check that every web
  service function we call is `read` in Moodle's `db/services.php`.
- **Evidence:** 6 of 61 coverage rows are verified, all with the fake site, and COV-05, COV-23 and COV-24 also with a real Moodle.

## G11. Large downloads and incremental sync
- **Missing:** size preflight for external media and a confirmation or limit for huge playlists and
  channels (#209, #237); incremental checks with `core_course_get_updates_since` instead of a full
  rescan. The first calls of a run (account, list of courses) and the cookie login still open a connection each.
- **Evidence (measured 2026-10-23, `scripts/bench_sync.py`, 50 courses, 2000 files, 200 external
  links):** first sync 21.3 s at 0 ms latency, 44.5 s at 50 ms. The second sync makes 161 web
  service calls (a full rescan). Each external HTML link costs a HEAD and two GETs and a new `YoutubeDL`
  (9.6 s in constructors for 150 links). One database commit per file costs about 5 s on ext4.
- **Done, measured 2026-12-28** with 50 ms latency plus 100 ms per new connection, no links: a sync keeps its connections
  open and downloads 10 files at a time. First sync 65.6 s before and 14.3 s after (25.3 s with 5 at a time), second sync 4.0 s and 1.9 s, 2116 and 22 connections, the same number of web service calls.

## G12. Distribution and languages
- **Missing:** standalone builds that survive Python upgrades (#222); more languages (#123, the GUI and the
  notifications speak English and German), the command line speaks only English. **Human:** translations need native speakers; signing installers needs the maintainer.

## G13. Phones and server mode
- **Missing:** a way to use Moodle-DL from a phone. Direction (T-000): first the archive in a synced
  folder with a phone friendly index and the calendar file (T-052, T-049, T-044), then a single user
  server mode with a web UI (T-036, design spike first). Until then the core must stay headless capable
  ([architecture.md](architecture.md) 2.5).
