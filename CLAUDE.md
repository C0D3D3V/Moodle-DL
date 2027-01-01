# Moodle-DL: instructions for agents

Moodle-DL is a Python tool (CLI, PySide6 GUI, planned MCP server) that downloads the content of Moodle
courses through the Moodle mobile web service API, incrementally, and keeps a local state database.
The goal: download everything a student can see, fast and fully configurable, and make it usable for
learning through agents.

## Start every session here

`plan/` and `log/` are maintainer local (gitignored). Each step names the public equivalent if you
don't have them.

1. Read `plan/STATUS.md`: current milestone, the next ticket, blockers. Public: [ROADMAP.md](ROADMAP.md),
   then [docs/gaps.md](docs/gaps.md) (ranked work list) and [docs/roadmap.md](docs/roadmap.md) (current focus).
2. Read your ticket in `plan/tickets/`, the matching section of [docs/architecture.md](docs/architecture.md)
   and the code and tests you will touch. For Moodle behaviour read the Moodle source and the Moodle app
   ([docs/references.md](docs/references.md)), and the notes in [docs/moodle-api/](docs/moodle-api/).
3. Follow the autonomous work loop (`plan/execution-plan.md` section "Autonomous operation"; public
   summary: [docs/agents.md](docs/agents.md) sections 4 to 7). Don't stop to ask unless the decision
   rules list the decision as the maintainer's.
4. Before you stop, append to `log/devlog.md` (what landed, what's still open) and update
   `plan/STATUS.md` (under the `orchestrate` skill only the orchestrator writes both). `plan/` is its own
   local git repository: commit your changes there, only your own files by path
   (`git -C plan add <your files> && git -C plan commit -m "..."`). Sessions end abruptly; the dev log
   plus a green tree is how the next agent picks up.

## Non-negotiables

**Read [AGENTS.md](AGENTS.md) first; its rules override everything here.** How code is written:
[docs/code-guidelines.md](docs/code-guidelines.md) (layers, services that validate their input, names that
explain, comments only for what the code cannot say, plain ASCII prose without dashes).

- **Never crash, never lose data:** one failing course, module or file never aborts a run; every
  Moodle response is hostile input; files are replaced atomically and old versions kept.
- **Read-only towards Moodle:** no web service call that writes, logs a view or marks completion.
- **No secrets anywhere:** tokens, cookies and passwords never reach logs, fixtures, screenshots,
  commits or MCP output.
- **Layering:** the core never imports `cli`, `gui`, `main` or Qt (`uv run lint-imports`).
- **One implementation:** the CLI, GUI and MCP call the same core functions; no logic in widgets.
- **Quality gate before every commit:** `uv run python scripts/ci.py` (ruff, format, import layers,
  all tests incl. GUI on the offscreen platform, translation catalogs).
- **Git ([AGENTS.md](AGENTS.md) section 6):** every ticket (or group of small tickets, section 6 rule 1) on its own branch from `main`
  (`t-025-login`), green commits as `T-025: ...`, merged into `main` with `--no-ff` when done.
  Agents push only their ticket branch, never `main` (contributors' branches: section 6 rule 6); a pull request is merged only after the maintainer's
  ok, for it or for the whole run with conditions; no force, no tags, no releases.

## Commands

```sh
uv sync --all-extras                      # dev environment (GUI and test tools included)
uv run python scripts/ci.py               # all gates, close to what CI runs
uv run python scripts/ci.py --fast        # without GUI tests and translations, while iterating
uv run pytest tests/core -q               # one area
uv run moodle-dl --path /tmp/md --gui     # the GUI against a scratch folder
python3 tools/moodle_instance.py up       # a real local Moodle with seeded courses
python3 tools/agent_loop.py               # run agents ticket after ticket (tools/README.md)
```

## GitHub

`gh` is logged in with the maintainer's account. Everyone may read. Only the orchestrator comments on,
edits and closes issues and pull requests and opens pull requests for ticket branches, under the conditions
of [AGENTS.md](AGENTS.md) section 6 rule 7 (for contributors: the `contributor-prs` skill); nobody merges without the maintainer's ok, reviews, reruns or releases
(rule 8, enforced by the maintainer's local `.claude/settings.json`). Pushing goes through `git push` (rule 5), never through `gh`.

```sh
gh issue view 262 --comments              # the issue behind a ticket, with every comment
gh pr view 254 --comments; gh pr diff 254 # a contributor's PR a ticket builds on
gh run list --branch main --limit 5       # CI after a push of main
gh run view <id> --log-failed             # why a CI run failed
gh api repos/C0D3D3V/Moodle-DL/dependabot/alerts --jq '.[] | select(.state=="open") | .security_advisory.summary'
```

`gh api` only with GET (no `-X`, `--method`, `-f`, `-F`, `--input`). Without a login, the public API
(`curl -s https://api.github.com/repos/C0D3D3V/Moodle-DL/issues/<n>/comments`) works for issues and PRs.

## Looking at the GUI

For any GUI change, look at the result. The GUI tests drive the real `MainWindow` against the fake
Moodle site on the offscreen platform and can write screenshots:

```sh
QT_QPA_PLATFORM=offscreen MOODLE_DL_UI_SHOTS=/tmp/md-shots uv run pytest tests/gui -q
```

Before you change the GUI, read the design guide ([docs/gui-design.md](docs/gui-design.md)): rules, components, words, and the way a change
takes. Section 1 says when a designer has to agree first. New rules, words and components go into the guide in the same branch.
`uv run python scripts/make_page_pictures.py <page>` shows a page of the real window in all states, languages, themes and sizes. Make only the
pages you touch ([docs/development.md](docs/development.md) section 8).

Open the PNGs and check them. Add a `shot(...)` call for every state your change affects. CI uploads
the screenshots of every GUI job as an artifact.

## Skills

Project skills live in `.claude/skills/`:

| Skill | Use |
|---|---|
| `ticket-finish` | end of every ticket: gates, record step, independent review, merge |
| `ticket-review` | independent review of a ticket branch, in a fresh subagent; changes nothing |
| `orchestrate` | several tickets in parallel with review rounds (only when the user calls `/orchestrate`) |
| `contributor-prs` | pull requests of other contributors: own plan, review, our changes on their branch, acceptance (only when the user calls `/contributor-prs`, in a session of its own) |
| `moodle-check` | check against a real local Moodle: start, browser login, compare with a sync, record responses |
| `worktree` | one worktree per ticket with its own `.venv`; `plan/`, `log/`, `reference/` linked |
| `plan-check` | plan, ticket states, branches and progress docs agree with each other and the code |
| `record-answer` | a maintainer answer goes into the ticket, STATUS.md and the document of its topic, nowhere twice |

## Parallel agents

By default one agent works at a time, in the main checkout, on its ticket branch (`tools/agent_loop.py`);
until M1 has landed, prefer that. For parallel work use the `orchestrate` skill: one worktree per agent
on its own ticket branch (`.claude/skills/worktree/worktree.sh new T-xxx`), merges into `main` one at a
time, each followed by the full gate. `plan/`, `log/` and `reference/` are symlinked into each worktree;
only the orchestrator writes STATUS.md, the ticket index, new tickets and the dev log. Own your files;
shared files (`moodle_dl/moodle/mods/__init__.py`, `moodle_dl/types.py`, `moodle_dl/config.py`, the GUI
`main_window.py`, `pyproject.toml`, the progress docs and the GUI catalogs) get small, surgical edits; re-read before editing. New content
types go into a new module, not into a growing shared file.
