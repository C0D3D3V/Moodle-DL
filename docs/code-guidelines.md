# Code guidelines

How code in Moodle-DL is written. [AGENTS.md](../AGENTS.md) holds the rules that must never be broken;
this page holds the rules for clean, maintainable code. Where a tool can check a rule, the tool is named
and runs in `uv run python scripts/ci.py`. Existing code that breaks a rule is fixed when it is touched,
not left as an example to copy.

## 1. Architecture

- **Layers point downwards.** The core (`types`, `utils`, `config`, `database`, `moodle`, `downloader`,
  `notifications`, `core`) never imports a front end (`cli`, `gui`, `main`, later `mcp`), Qt or
  terminal prompt code. Front ends never import each other. Checked by `lint-imports` (contracts in
  `pyproject.toml`); a new package gets a contract in the same change.
- **Front ends only present.** A CLI wizard, a Qt page or an MCP tool parses input, calls one core
  function or operation and shows the result. If you need an `if` about Moodle, files or the database in
  a front end, the logic belongs in the core.
- **The GUI is designed first.** Before a change, a designer and the implementer agree, if [gui-design.md](gui-design.md) section 1 asks for it.
- **One module, one job.** A content provider handles one Moodle content kind. A new feature goes into a
  new module instead of growing `utils.py`, `task.py` or `result_builder.py`.
- **No hidden global state.** Pass configuration and collaborators in; don't set class attributes at
  runtime. A value that must not be forgotten gets no default (`FileNaming`).
- **Dependencies are explicit.** Constructors take what they use (config, request helper, database), so
  tests can pass fakes. No module level network or file access.

## 2. Services and their public methods

A service is a class or module that other layers call: `MoodleService`, `StateRecorder`,
`DownloadService`, the content providers, the functions in `moodle_dl.core`.

- **A public method validates what it is allowed to do.** It checks its arguments (types, ranges, ids
  that must exist, paths that must stay inside the download folder) and the state it needs (logged in,
  config loaded, feature enabled) before it does anything. It rejects bad input with a specific
  exception whose message names the parameter and what was expected.
- **Private helpers trust their caller.** Validate once at the boundary, not again in every helper. Mark
  helpers with a leading underscore.
- **Typed signatures.** Public functions and methods have type hints for every parameter and the return
  value. Prefer dataclasses or `TypedDict` over loose `dict` for anything that crosses a module boundary.
  Moodle JSON is parsed into typed objects as early as possible.
- **Small surface.** A service exposes what callers need and nothing else. Return data, not widgets,
  log lines or formatted text.
- **Errors are part of the contract.** Raise exceptions from a small, documented set (`RequestRejectedError`,
  config errors, a not supported error for unfinished features). Never return `None` to mean "failed" for
  new code. Callers that keep a run going catch the specific exception, report it and continue
  ([AGENTS.md](../AGENTS.md) section 0).
- **Side effects are visible in the name.** `fetch_*` talks to Moodle, `load_*` and `save_*` touch local
  files, `build_*` and `parse_*` are pure. A `get_*` never performs a network call.

## 3. Names

- Names say what a thing is or does, so the code needs no comment to be understood:
  `download_course_ids`, not `ids`; `files_changed_since_last_sync()`, not `process()`.
- A function does what its name says and nothing more. If the name needs "and", split the function.
- Booleans read as a statement: `is_external`, `has_submissions`, `should_download_course`.
- Units go into the name when a number has one: `timeout_seconds`, `max_file_size_bytes`, `timemodified`
  stays as Moodle names it (Unix seconds).
- Moodle terms keep their Moodle spelling (`cmid`, `modname`, `courseid`) where they mirror the API, so a
  reader can look them up in the Moodle source.
- Python naming conventions: `snake_case` functions and variables, `PascalCase` classes, `UPPER_CASE`
  constants. Qt overrides (`rowCount`, `closeEvent`) keep Qt's names.

## 4. Comments and docstrings

Comment sparingly, and only what the code cannot say. A comment earns its place by carrying a fact a
reader would otherwise get wrong:

- a trap in Moodle, Qt, yt-dlp or the operating system ("Moodle returns HTTP 200 with an error object");
- an invariant ("ids in this list are course module ids, not instance ids");
- a "do not do X because Y" ("do not call `mod_forum_view_forum`: it marks the forum as viewed");
- the unit or the source of a number or rule ("ported from `mod/forum/externallib.php` at v4.5.0").

Do not:

- restate the line below, or narrate what a function obviously does; a good name replaces the comment;
- record history: no "this used to be X", "we decided against Y", "bug Z is fixed", dates, ticket
  numbers, session or task notes. Git and the ticket hold that. A comment describes the code as it is;
- leave commented out code (delete it; git keeps it);
- write long docstrings for simple functions. A docstring states the contract (what it returns, what it
  raises, units) when the signature does not.

Keep a comment short: the fact, not the story. The same applies to docstrings, file headers and comments
in config, test and Markdown files.

## 5. Writing style

For code comments, docstrings, Markdown documentation, commit messages and PR texts:

- Write clear, easy to understand sentences. Prefer two short sentences over one long one.
- Do not use dashes as punctuation: no em dash, no en dash, no ` - ` between words. Use a colon, a comma,
  parentheses or a new sentence instead.
- Use only plain ASCII punctuation: straight quotes `"` and `'`, three dots `...` instead of the ellipsis
  character, `->` instead of arrow characters.
- English for all code, comments and documentation. User facing strings are English in the code and
  translated: in the GUI through the Qt catalogs, elsewhere through gettext ([development.md](development.md) section 6).

`scripts/check_style.py` checks Markdown prose and Python comments and docstrings for these characters
and for dashes used as punctuation. String literals (user facing text, test data) are not checked.

## 6. Error handling and robustness

- Catch the narrowest exception that can happen. A bare `except Exception` is allowed only at a
  boundary that must keep a run alive (per course, per module, per file, per GUI worker, per MCP call),
  and it must log the error with context and report it.
- Never swallow an error silently. Either handle it (with a correct fallback), report it, or let it
  propagate.
- Use `.get()` with a correct default for every field of a Moodle response, and check the type before
  iterating. Build file system paths only through `FileNaming` and `PathTools` so names are sanitised and stay inside the
  download folder.
- Async code never blocks: no `requests`, `time.sleep` or large synchronous file work inside `async def`
  (use aiohttp, `asyncio.sleep`, `asyncio.to_thread`). In the downloader, work with files goes through `finish_in_thread()`, because
  a stopped task does not wait for `asyncio.to_thread`.

## 7. Tests

- Tests are named after the behaviour they prove: `test_second_sync_without_changes_downloads_nothing`.
- One behaviour per test; arrange, act, assert, separated by blank lines.
- Use the fake Moodle site (`tests/fake_moodle.py`) and `tmp_path`; never the network, never the real
  user profile, never a real account.
- Assert on outcomes the user sees (files on disk, config written, widget state, CLI exit status and
  output), not on private attributes, unless there is no observable outcome.
- A known bug is an `xfail(strict=True)` test with the ticket id in the reason, never a deleted test.

## 8. Tools

| Tool | Checks | Run |
|---|---|---|
| ruff (lint) | pycodestyle, pyflakes, import order, pyupgrade, bugbear, comprehensions, shadowed builtins, needless code, logging format | `uv run ruff check` |
| ruff (format) | formatting, line length 120 | `uv run ruff format` |
| import-linter | layer contracts | `uv run lint-imports` |
| check_style.py | writing style of prose | `uv run python scripts/check_style.py` |
| pytest | behaviour, incl. GUI on the offscreen platform | `uv run pytest` |
| check_translations.py | complete and compiled GUI catalogs | `uv run python scripts/check_translations.py` |
| core_translations.py | complete and compiled catalogs of all other texts | `uv run python scripts/core_translations.py` |

More ruff rule families are switched on one at a time, each with its own cleanup change, so the gate
never turns red for unrelated code. Candidates, in order: `ERA` (commented out code), `SIM`, `RET`,
`ASYNC` (blocking calls in async code; `downloader/task.py` has a real one), `BLE` (broad excepts outside
boundaries), `N` (naming), `PTH` (pathlib). A type checker (pyright in basic mode, for the core first)
follows once the core has type hints on its public surface.
