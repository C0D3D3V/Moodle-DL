# Moodle-DL roadmap

**Stage: stable downloader, agent workflow in place** · next: one core for CLI, GUI and MCP (M1)

> **Last reviewed:** 2026-10-23 · **Last updated:** 2026-10-23 · **Change:** T-000 planning: 25 new tickets, coverage rows decided, speed measured

The one page summary. Detail: [coverage](docs/coverage.md) (every content kind), [gaps](docs/gaps.md)
(the ranked work list), [roadmap](docs/roadmap.md) (milestones, current focus),
[architecture](docs/architecture.md), [MCP design](docs/mcp.md).

**Goal:** download everything a student can see in Moodle, fast and incrementally, configurable down to
the single item, and make it usable for learning through the CLI, the GUI and AI agents (MCP). Logging in
is as comfortable as in the Moodle app. In the long run Moodle-DL also runs as a server that students
use from their phone.

## Headline numbers

| | Value | Kind |
|---|---|---|
| Content breadth | ~40 % (18 of 61 kinds done, 13 partial; the list grew by 16 kinds in T-000) | measured: [coverage.md](docs/coverage.md) |
| Verified by tests | 3 of 61 kinds | measured: fake Moodle tests |
| Sync speed | 50 courses, 2000 files: first sync 44.5 s, repeated sync 1.2 s with 50 ms latency (a full rescan, 161 calls) | measured: `scripts/bench_sync.py`, 2026-10-23 |
| Front ends | CLI (interactive setup), GUI (login, courses, download, settings, notifications), MCP planned | |
| Remaining to the goal | ~430 to 730 agent hours | estimated: [roadmap.md](docs/roadmap.md) |

## By area

| Area | State | Next |
|---|---|---|
| Core architecture | works, but logic is duplicated between CLI and GUI and the config is untyped | T-001, T-002 |
| Robustness | one failing item can abort a part of the run (#240); cookie mods log views on Moodle; some GUI settings never reach the sync | T-038, T-037, T-005, T-006 |
| Content coverage | files, folders, pages, books, assignments, forums, quizzes, lessons, workshops, databases, calendar, external media | glossary, wiki, H5P, SCORM, grades, blocks (T-014 to T-017) |
| Configuration | per activity type switches, course filters, domain lists | granular options per content kind and course (T-010) |
| GUI | login incl. SSO, course selection, download preview and progress, settings, notifications, German | every option, library browser (T-027, T-029) |
| Login | password, browser SSO (GUI), token paste | every Moodle app login method, site check, re-login (T-025) |
| Agents | CLI only | MCP server and local library (T-020 to T-023) |
| Learning support | calendar events as HTML files | deadlines, change set with diffs, calendar file, reminders (T-042 to T-046) |
| Platforms | Linux, Windows, macOS, Docker | archive on the phone through a synced folder (T-052), then server mode with a web UI (T-036) |
| Quality | ruff, layers, writing style, 37 tests (core, CLI, GUI) on Linux, Windows, macOS | real Moodle oracle (T-007) |

## What's next

1. T-037 and T-038: fix the GUI settings that never reach the sync and stop every request that logs a
   view on Moodle.
2. T-035 (done): a local Moodle instance for agents, `tools/moodle_instance.py`.
3. M1 robust core (T-001, then T-025 login), then deadlines, calendar file and change set (T-043,
   T-044, T-042), M2 content model, then M3 to M5 in parallel.
