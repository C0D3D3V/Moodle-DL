# Roadmap

> **Last reviewed:** 2026-10-16 · **Last updated:** 2026-10-16

Milestones, the current focus and what comes next. Where we stand is in [coverage.md](coverage.md)
(content kinds) and [gaps.md](gaps.md) (ranked shortfalls); [ROADMAP.md](../ROADMAP.md) is the one page
summary. Hours are agent hours for one agent working sequentially (estimates).

Status legend: done · in progress · open.

## Current focus

1. **T-000 Planning:** which further features help a student most (incl. the platform options for phones);
   the result is new tickets and an updated order of this roadmap.
2. **T-035 Local Moodle test instance:** a Docker Moodle with seeded data and snapshots, so agents can
   research and test against a real Moodle.
3. **M1 Robust core:** T-001 (core session and operations), then **T-025 login exactly like the Moodle
   app**, T-002 (typed config), T-005 (error isolation).

## Milestones

| M | Status | Content | Tickets | Estimate |
|---|---|---|---|---:|
| M0 Agent workflow | done | AGENTS.md, CLAUDE.md, docs, local plan, fake Moodle site, core, CLI and GUI tests, CI on three systems, layer and style checks | | |
| M1 Robust core | open | local Moodle instance for agents, one core for all front ends, login like the Moodle app, typed config, scriptable CLI, read only guard, error isolation, graceful stop, quality ratchet, found bugs | T-035, T-001, T-025, T-002 to T-006, T-008, T-024, T-030, T-032 | 95 to 155 h |
| M2 Content model and layout | open | typed content kinds and granular options, change detection, folder layout, size preflight, incremental sync | T-010 to T-013, T-034 | 50 to 85 h |
| M3 Full coverage | open | every standard activity and course level content, external and plugin content, course discovery | T-014 to T-019, T-026 | 65 to 110 h |
| M4 MCP and learning | open | MCP server, sync tools, local library, study tools, GUI bridge | T-020 to T-023 | 40 to 70 h |
| M5 GUI complete | open | every option in the GUI, download page fixes, library browser, languages | T-027 to T-029, T-031 | 35 to 60 h |
| M6 Verification and distribution | open | real Moodle oracle in CI, standalone packages, archive history decision | T-007, T-009, T-033 | 20 to 35 h + human |
| M7 Phones and server mode | open | server mode with a web UI usable on phones, after a design spike | T-036 | spike 6 to 10 h, then per design |

T-035 comes before M1 so every following ticket can be checked against a real Moodle. Login (T-025) is
the first feature on the new core because every student starts there. M1 comes first because M3 to M5 build on its operations layer and typed config; M2 before M3 because
new content providers should produce typed content kinds from the start. Within M3 to M5, work can run
in parallel once M1 has landed (one content provider per agent).
