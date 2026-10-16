# Where Moodle-DL falls short

> **Last reviewed:** 2026-10-16 · **Last updated:** 2026-10-16 · **Change:** first assessment

Every known shortfall, one entry each, ranked by how much it holds back the goal: everything a student
can see, downloaded fast and configurably, and usable by agents for learning. This is the work list:
take the highest ranked entry nobody is working on. When you close part of one, update its evidence and
estimate here and the matching rows in [coverage.md](coverage.md).

Hours are agent hours for one agent working sequentially, including tests and docs; they are
estimates. `T-...` are local plan tickets, `#n` GitHub issues.

## Summary

| # | Gap | Kind | Impact | Estimate | Tickets |
|---|---|---|---|---:|---|
| G1 | One core for all front ends | architecture | blocks MCP and the GUI expansion | 25 to 40 h | T-001, T-002 |
| G2 | Robustness of a sync run | stability | high | 15 to 25 h | T-005, T-006, T-024, T-030 |
| G3 | Agent drivability (scriptable CLI, MCP) | automation | high | 45 to 75 h | T-003, T-020 to T-023 |
| G4 | Missing content kinds | coverage | high | 60 to 100 h | T-014 to T-019 |
| G5 | Granular download options | configuration | high | 15 to 25 h | T-010 |
| G6 | Change detection | correctness | medium high | 10 to 18 h | T-011 |
| G7 | Folder layout and naming | usability | medium high | 10 to 16 h | T-012 |
| G8 | GUI completeness | usability | medium high | 30 to 50 h | T-027, T-028, T-029 |
| G9 | Login as comfortable as the Moodle app | access | high | 15 to 25 h | T-025 |
| G10 | Verification against real Moodle | quality | high | 20 to 35 h | T-035, T-004, T-007 |
| G11 | Large downloads and incremental sync | performance | medium | 12 to 20 h | T-013, T-034 |
| G12 | Distribution and languages | platforms | low medium | 10 to 20 h + human | T-009, T-031 |
| G13 | Phones and server mode | platforms | medium (long term) | spike 6 to 10 h | T-036 |

## G1. One core for all front ends
- **Missing:** a `Session` with operations that the CLI, the GUI and MCP share. Today `gui/workers.py`
  re-implements parts of `main.py`; the config is an untyped dict; mods are discovered by scanning
  `globals()` and carry no metadata.
- **Evidence:** [architecture.md](architecture.md) section 1.4; 19 config keys read by the code are not
  in the user docs (counted 2026-10-16), and the docs listed `videopasswords` and `youtube_dl_options`,
  which the code never read.
- **Impact:** every front end feature has to be built twice; MCP would be a third copy.

## G2. Robustness of a sync run
- **Missing:** isolation per item for Moodle errors (#240 aborts the forum load), a graceful stop on
  SIGINT/SIGTERM with a persistent list of failed items (#209 comments), blocking HTTP inside async
  download code (`downloader/task.py`, ruff `ASYNC210`), file names up to 3 bytes over the limit on
  Linux (`tests/core/test_path_tools.py`, xfail).
- **Impact:** unattended runs lose work or stop early; students don't learn what failed.

## G3. Agent drivability
- **Missing:** non-interactive configuration and JSON output in the CLI; the MCP server
  ([mcp.md](mcp.md)); a local library index that agents can search and read.
- **Impact:** the goal "support a student's learning through agents" is not reachable without it.

## G4. Missing content kinds
- **Missing:** glossary, wiki, H5P, SCORM, IMS packages, BigBlueButton recordings, generic LTI tools,
  grades, completion, course blocks, private files, embedded videos, plugin activities
  (videolecture, pdfannotator verification). See [coverage.md](coverage.md): 22 rows missing,
  13 partial.
- **Impact:** students miss material; the 100 % goal.

## G5. Granular download options
- **Missing:** switches per content kind, globally, per course and per module (#210), "submissions
  only" (#135), regex filters for URLs (#183), blocking single external URLs (#237).
- **Evidence:** `content_type` strings are the only typing ([architecture.md](architecture.md) 1.3).

## G6. Change detection
- **Missing:** reliable move and rename detection (#186); identical labels downloaded again on every
  run (#206).

## G7. Folder layout and naming
- **Missing:** order prefixes matching the course page (#217), subsections as subfolders without HTML in
  the name (#252), grouping by course category (#65), resource name as file name (#260).

## G8. GUI completeness
- **Missing:** most options of `config.json` (per course options, filters, external downloaders, yt-dlp
  options, notifications per channel) are not in the GUI; after a download the progress bar shows 0 %
  and rows still say "New" (seen in the GUI test screenshot 2026-10-16); no view of the downloaded
  library.

## G9. Login as comfortable as the Moodle app
- **Missing:** the site check the Moodle app does (#177) and every login method it supports: browser and
  embedded SSO for every client, identity provider buttons, QR code login, re-login on expired tokens.
  Users on SSO only sites currently copy tokens from an archived desktop app (#234).
- **Impact:** login is the first step for every student and the most common reason the tool fails.

## G10. Verification against real Moodle
- **Missing:** a nightly sync against real Moodle versions (moodle-docker) and a check that every web
  service function we call is `read` in Moodle's `db/services.php`.
- **Missing:** a local Moodle instance agents can start, seed, snapshot and reset (T-035).
- **Evidence:** 3 of 53 coverage rows are verified, all against the fake site.

## G11. Large downloads and incremental sync
- **Missing:** size preflight for external media and a confirmation or limit for huge playlists and
  channels (#209, #237); incremental checks with `core_course_check_updates` instead of a full rescan.

## G12. Distribution and languages
- **Missing:** standalone builds that survive Python upgrades (#222); more GUI languages (#123, German
  exists). **Human:** translations need native speakers; signing installers needs the maintainer.

## G13. Phones and server mode
- **Missing:** a way to use Moodle-DL from a phone. Direction: a server mode with a web UI (T-036, design
  spike first). Until then the core must stay headless capable ([architecture.md](architecture.md) 2.5).
