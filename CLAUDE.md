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
   `plan/STATUS.md`. Sessions end abruptly; the dev log plus a green tree is how the next agent picks up.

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
- **Git ([AGENTS.md](AGENTS.md) section 6):** every ticket on its own branch from `main`
  (`t-025-login`), green commits as `T-025: ...`, merged into `main` with `--no-ff` when done, all local.
  Never push; the maintainer pushes.

## Commands

```sh
uv sync --all-extras                      # dev environment (GUI and test tools included)
uv run python scripts/ci.py               # all gates, as CI runs them
uv run python scripts/ci.py --fast        # without GUI tests and translations, while iterating
uv run pytest tests/core -q               # one area
uv run moodle-dl --path /tmp/md --gui     # the GUI against a scratch folder
python3 tools/agent_loop.py               # run agents ticket after ticket (tools/README.md)
```

## Looking at the GUI

For any GUI change, look at the result. The GUI tests drive the real `MainWindow` against the fake
Moodle site on the offscreen platform and can write screenshots:

```sh
QT_QPA_PLATFORM=offscreen MOODLE_DL_UI_SHOTS=/tmp/md-shots uv run pytest tests/gui -q
```

Open the PNGs and check them. Add a `shot(...)` call for every state your change affects. CI uploads
the screenshots of every GUI job as an artifact.

## Parallel agents

Today one agent works at a time, in the main checkout, on its ticket branch. When several agents run:
one git worktree per agent on its own ticket branch (`uv` creates a separate `.venv` per worktree);
merges into `main` happen one at a time, each followed by the full gate. `plan/` is not in a
worktree: read and update it in the main checkout. Own your files; shared files
(`moodle_dl/moodle/mods/__init__.py`, `moodle_dl/types.py`, `moodle_dl/config.py`, the GUI
`main_window.py`, `pyproject.toml`) get small, surgical edits; re-read before editing. New content
types go into a new module, not into a growing shared file.
