# Roadmap

> **Last reviewed:** 2026-10-23 · **Last updated:** 2026-10-23

Milestones, the current focus and what comes next. Where we stand is in [coverage.md](coverage.md)
(content kinds) and [gaps.md](gaps.md) (ranked shortfalls); [ROADMAP.md](../ROADMAP.md) is the one page
summary. Hours are agent hours for one agent working sequentially (estimates).

Status legend: done · in progress · open.

## Current focus

T-000 (done 2026-10-23) evaluated which further features help students most; the ranking and its
sources are summarised in [gaps.md](gaps.md) G14 and G15 and in the ticket order below.

1. **Rule fix found by T-000:** T-038 (no request may log a view; cookie mods do today). T-037 (settings
   saved in the GUI reach every run) is done.
2. **T-035 Local Moodle test instance** (done 2026-12-27): `tools/moodle_instance.py` starts a Docker Moodle
   with seeded data and snapshots, so agents can research and test against a real Moodle.
3. **M1 Robust core:** T-001 (core session and operations), then **T-025 login exactly like the Moodle
   app**, T-002 (typed config), T-005 (error isolation).
4. **After T-001, learning support first:** deadline overview (T-043), calendar file (T-044) and a
   change set that says what changed (T-042) have the highest value for students after login.

## Milestones

| M | Status | Content | Tickets | Estimate |
|---|---|---|---|---:|
| M0 Agent workflow | done | AGENTS.md, CLAUDE.md, docs, local plan, fake Moodle site, core, CLI and GUI tests, CI on three systems, layer and style checks, planning of further features | T-000 | |
| M1 Robust core | open | read only fixes, GUI settings bug (done), local Moodle instance for agents, one core for all front ends, login like the Moodle app, typed config, scriptable CLI, read only guard, error isolation, graceful stop, quality ratchet, Moodle 5.x API drift, shared HTTP client, found bugs | T-037, T-038, T-035, T-001, T-025, T-002 to T-006, T-008, T-024, T-030, T-032, T-040, T-061 | 107 to 176 h |
| M2 Content model and layout | open | typed content kinds and granular options, change detection and change policy, folder layout, size preflight, incremental sync, availability info, imscp and pdfannotator | T-010 to T-013, T-034, T-039, T-041, T-048 | 62 to 105 h |
| M3 Full coverage | open | every standard activity and course level content, external and plugin content, course discovery and selection rules, certificates and badges, mod_hvp and Panopto spikes, choice, feedback, chat, site home | T-014 to T-019, T-026, T-047, T-053 to T-057, T-060 | 96 to 168 h |
| M4 MCP and learning support | open | MCP server, sync tools, local library, study tools, GUI bridge, change set, deadlines, calendar file, notification rules and reminders, scheduler, Markdown and course index, notes for agent output, phone docs | T-020 to T-023, T-042 to T-046, T-049, T-050, T-052 | 91 to 150 h |
| M5 GUI complete | open | every option in the GUI, download page fixes, library browser, languages, presets, token in the keyring | T-027 to T-029, T-031, T-051, T-058 | 42 to 71 h |
| M6 Verification and distribution | open | real Moodle oracle in CI, standalone packages, archive history decision, several accounts | T-007, T-009, T-033, T-059 | 28 to 49 h + human |
| M7 Phones and server mode | open | server mode with a web UI usable on phones, after a design spike | T-036 | spike 6 to 10 h, then per design |

T-037 and T-038 come first because AGENTS.md puts rule violations and silent failures before features. T-035 comes before M1 so every following ticket can be checked against a real Moodle. Login (T-025) is
the first feature on the new core because every student starts there. M1 comes first because M3 to M5 build on its operations layer and typed config; M2 before M3 because
new content providers should produce typed content kinds from the start. Within M3 to M5, work can run
in parallel once M1 has landed (one content provider per agent).
