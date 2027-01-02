# Development

## 1. Setup

Moodle-DL is managed with [uv](https://docs.astral.sh/uv/).

```sh
uv sync --all-extras          # Python env with the GUI (PySide6) and all dev tools
uv run pre-commit install     # ruff and translation hooks on every commit
uv run moodle-dl --version
```

Supported Python: 3.11 and newer for the core and CLI (CI tests 3.11.3, 3.12, 3.14), the GUI with the
versions PySide6 supports.

Optional tools: `ffmpeg` (yt-dlp merges audio and video with it, see [user/ffmpeg.md](user/ffmpeg.md)),
`deno` (yt-dlp gets all formats of YouTube with it),
Qt Linguist for translations ([../moodle_dl/gui/i18n/README.md](../moodle_dl/gui/i18n/README.md)).

## 2. Running

```sh
uv run moodle-dl --path /tmp/md --init        # interactive setup against a real or local Moodle
uv run moodle-dl --path /tmp/md               # sync
uv run moodle-dl --path /tmp/md --gui         # GUI
uv run moodle-dl --path /tmp/md --verbose --log-to-file --log-responses
```

`--path` holds `config.json`, `moodle_state.db`, logs and (unless `download_path` says otherwise) the
downloads. Use a scratch folder while developing. `--log-responses` writes every JSON reply to
`responses.log`: the starting point for a new fake Moodle scenario (anonymise it first).

## 3. Quality gates

```sh
uv run python scripts/ci.py           # all gates
uv run python scripts/ci.py --fast    # while iterating: no GUI tests, no translation check
uv run python scripts/ci.py --fix     # format and autofix first
```

The gates: `ruff check`, `ruff format --check`, `lint-imports` (layers), `check_style.py` (writing
style), `config_reference.py --check` (options of `config.json`, see below), `pytest` (GUI tests on the offscreen platform),
`check_translations.py`, and `core_translations.py` (texts outside the GUI). They run at the same time,
and the output of each gate is printed as one block, always in this order. `--fix` formats and fixes first,
before the gates start. The tests are spread over worker processes (pytest-xdist), at most 5 for those without GUI
and 6 for those with GUI. `PYTEST_XDIST_AUTO_NUM_WORKERS=2` asks for fewer of both, for example if gates of several
worktrees run side by side. Ctrl+C stops the gates and shows what each of them has printed so far.

The script is close to CI, but not the same: CI uses one worker per core and runs the tests on more systems. CI
(`.github/workflows/tests.yml`) runs the core and CLI tests on Linux (Python 3.11.3, 3.12, 3.14) and Windows,
and the GUI tests on both systems, and uploads the GUI screenshots as artifacts. macOS runs all tests only
after a push of `main`, because its jobs can wait very long for a runner. A failure there shows up after the merge and is fixed like any red run of `main`.
The tests, ruff and the translation check run in CI for every pull request and for every push of `main`. A push of
a branch without a pull request starts none of them, and neither does a pull request with a merge conflict.

### Options of config.json

Each option stands once in `moodle_dl/config_schema.py`: its key, its kind, its default and what it does. After a change run
`uv run python scripts/config_reference.py`. It writes the reference in [user/configuration.md](user/configuration.md) and
`docs/config.schema.json`, with which editors check the file. The texts are for students: simple words, and a warning if teachers can notice
something or if an option is dangerous. `since` is the first version with this key. If a key gets a new name, the old one goes into `FORMER_KEYS`.

What else a new option needs:

- Its default also goes into `test_the_defaults_of_the_users_stay`, so that nobody changes a default by mistake. A new `download_...` switch has
  to be asked for by a run, otherwise `test_a_run_asks_only_for_keys_of_the_schema` fails.
- An option that teachers can notice, or that is risky, needs the permission of the user. Its text has the warning, and `needs_permission` names
  the risk. Then it is off after a damaged file, and the log and the message about it name it, also as an option of a course. If it only has an effect
  with another switch, `only_with` names that one. A new key also needs its name in `gui/widgets/switched_off_message.py`,
  and a sentence if none there fits its risk, otherwise `test_every_permission_has_a_name` fails.

### Dependencies and advisories

```sh
uv audit                              # known vulnerabilities in uv.lock (asks osv.dev)
uv lock --upgrade-package aiohttp     # update one package, or `uv lock --upgrade` for all
```

`uv audit` is experimental and needs a recent uv (CI uses 0.14.0). It needs the network, so it is not a gate
in `scripts/ci.py`. CI runs it once a week and whenever `uv.lock` or `pyproject.toml` changes
(`.github/workflows/audit.yml`). When an advisory affects a direct dependency, also raise its lower bound in
`pyproject.toml`: people who install with pip never see `uv.lock`.

When a dependency we need drops a Python version and leaves vulnerabilities unfixed there, we drop that version too. `uv.lock` has no markers that
keep old, vulnerable packages for an old Python. pip on an older Python installs the last release that supports it.

## 4. Faster loops

```sh
uv run pytest tests/core -q                          # one area
uv run pytest -k second_sync -q                      # one behaviour
uv run pytest -x --lf -q                             # stop at the first failure, rerun failures first
uv run pytest -q -m "not gui" -n 5 --dist worksteal -p tests.worker_exits   # like the gate
QT_QPA_PLATFORM=offscreen uv run pytest -q -m gui -n 6 --dist worksteal -p tests.worker_exits   # the same with GUI
QT_QPA_PLATFORM=offscreen uv run pytest tests/gui -q
```

Measuring sync speed: `scripts/bench_sync.py` runs a first and a repeated sync against a large fake
site and reports wall time per phase, web service calls per function, HTTP requests, TCP connections
and a cProfile top list. Use it before and after a speed change and quote both numbers.

```sh
uv run python scripts/bench_sync.py --courses 50 --files 2000 --latency-ms 50
uv run python scripts/bench_sync.py --courses 50 --files 2000 --latency-ms 50 --handshake-ms 100 --no-external-links
uv run python scripts/bench_sync.py --courses 10 --files 400 --file-size 50000 --large-files 10 --mbit 100 --latency-ms 50
```

## 5. Debugging against a real site

- `--verbose --log-to-file` writes `MoodleDL.log` with every task and request (credentials censored).
- `--log-responses` plus a fake Moodle scenario reproduces most bugs offline. Turn the anonymised
  responses into a test before you fix the bug.
- The local Moodle is the oracle for behaviour that the fake site does not model:

```sh
python3 tools/moodle_instance.py up                    # prints the URL, for example http://localhost:18000
python3 tools/moodle_instance.py token --path /tmp/md  # writes a config.json for the student
uv run moodle-dl --path /tmp/md
```

Log in to the web interface as `student`, `student2`, `teacher` or `admin`, all with the password
`moodle-dl-test`. Everything else (versions, snapshots, https):
[../tools/moodle-instance/README.md](../tools/moodle-instance/README.md).

Agents use the web interface through the Playwright MCP server. Add it once, at user level, with the
browser that is installed:

```sh
claude mcp add --scope user playwright -- npx @playwright/mcp@latest --executable-path /usr/bin/chromium
```

The login steps are in the `moodle-check` skill in `.claude/skills/`.

## 6. Translations

There are two sets of catalogs, because the core works without Qt.

**Texts outside the GUI** (the notifications, later the command line) go through gettext: `translations.gettext('...')`, `ngettext` for a number,
`pgettext` for a short text that needs a context, and `N_('...')` for a text that is translated later. The language comes from
`ConfigHelper.get_language()`, the catalog from `moodle_dl.language.load_translations()`. After a change run
`uv run python scripts/core_translations.py --update`, translate the empty entries in `moodle_dl/locale/<lang>/LC_MESSAGES/moodle_dl.po` (with
Poedit or by hand), run it again and commit `.po` and `.mo`. Without `--update`, the script only checks, as in CI.
The maintainer chose the texts of the notifications.

**Strings of the GUI** go through `self.tr(...)`. After changing them run `uv run python scripts/update_translations.py`,
translate the new entries in `moodle_dl/gui/i18n/moodledl_<lang>.ts` and commit `.ts` and `.qm`.
Details: [../moodle_dl/gui/i18n/README.md](../moodle_dl/gui/i18n/README.md).

## 7. Pictures of the GUI

The pictures in the README and in [user/gui.md](user/gui.md) lie on GitHub (`github.com/user-attachments`) and not in the repository, so that
it stays small. `scripts/gui_pictures/uploads.json` has the address and the SHA-256 of each one. Make them again before a release, or when a
page or dialog in them changed:

```sh
uv run python scripts/make_gui_pictures.py         # into ui-shots/guide, which git ignores
uv run python scripts/make_gui_pictures.py --dark  # each one in the dark theme too, to look at
```

At the end the script names the pictures that differ from the uploaded ones. Only for these:

1. Look at each one.
2. The orchestrator or the maintainer uploads them as a comment on the pull request:
   `gh pr comment <n> --attach ./courses-light.png` (gh 2.108 or later). The script and other agents upload nothing.
3. Put the new address and the SHA-256 into `uploads.json`, and replace the old address in the README and the guide.

Never delete a comment with uploads. Old versions of the docs, also on PyPI, still use the old addresses.

The script drives the real window through a first use, against an invented Moodle site (`scripts/gui_pictures/demo_site.py`). It needs the font
Noto Sans and `optipng`, but no network and no display, and it leaves your own settings alone. The same versions of Qt, the font and `optipng`
give the same files. With another version, all pictures can differ although nobody sees it. Then upload only those that look different.

A new state gets its picture in `scripts/gui_pictures/first_use.py`, and in the guide an alternative text and an explanation that also helps
without the picture. `tests/gui/test_gui_pictures.py` compares the script, the list and the docs, without network.

| Asset | Author and source | Licence |
|---|---|---|
| the program icon in `moodle_dl/gui/app_icon/` and the picture of the mail header in `moodle_dl/notifications/mail/` | Moodle-DL contributors, own drawings (SVG); `scripts/make_app_icon.py` makes the PNG files | GPL-3.0, like Moodle-DL |
| the pictures in `uploads.json` | Moodle-DL contributors, made by `scripts/make_gui_pictures.py`; all courses, files and names in them are invented | GPL-3.0, like Moodle-DL |
| icons in these pictures | [Lucide](https://lucide.dev), see `moodle_dl/gui/icons/LICENSE` | ISC |

## 8. Pictures of the GUI and the design guide

After a change of the GUI, only the pictures of the pages that it touches are made and looked at:

```sh
uv run python scripts/make_page_pictures.py                      # lists all pages and their states
uv run python scripts/make_page_pictures.py download settings    # these pages, into ui-shots/pages, which git ignores
uv run python scripts/make_page_pictures.py no-new-files         # a single state
```

They show each state in light, dark and high contrast, English and German, two window sizes and with a font of 200 percent, as
`<language>/<state>/<size>-<theme>.png`. A second run names the states that look different from the first one, so run it before and after the
change (a state with a moving bar always differs). The script replaces and removes only the pictures that it made itself, which it knows from the list
`pictures.json` in the folder. It stops if there is another file in the way. The window goes the whole way through the program each time, so a single state takes nearly as
long as a small page. `login`, `courses`, `settings` and `notifications` are a page and a state: the name stands for the whole page.

`scripts/gui_pictures/states.json` lists the pages and states. A new state gets its name there and its picture in
`scripts/gui_pictures/first_use.py`, like those of the guide. A state without a name in the list stops the script.

`components` shows the parts that pages are built from. It has no window size, like a dialog. `mails` makes web pages (`mail-light.html`, `mail-dark.html`) in place of
pictures, with real mails about invented news.

The rules of the design, and the way a change of the GUI takes, stand in [gui-design.md](gui-design.md). `tests/gui/test_design_guide.py` checks its components, words and pages
against the program.

### The page of the design guide

A private artifact, "Moodle-DL design guide", shows the maintainer the guide with one picture of each page and of the components, in light and dark. No agent has to open it: the
guide in the repository counts. This command makes it, in about a minute:

```sh
uv run python scripts/make_design_guide.py    # into ui-shots/design-guide, which git ignores
```

It has no texts of its own. The orchestrator makes it once at the end of a run that changed the GUI or the guide, and before a release, on `main` in the main checkout, and
publishes it with the tools of the `claude-artifacts` server. It is never made for a single ticket.

- Its slug is `ab7f5ff4-dc7f-4250-ab73-3eb7d6c3cf3c` (<https://claude.ai/artifact/NBHGXEjT3P8HDRkeF984Wf>). `get_artifact` with it gives the live version, which is the `base_version`.
- `publish_files` gets each file as in `files.json`: `as` (its name there) and `path` (its absolute path). Only the files that the script names as changed are sent, and those that are
  not made any more go into `remove`. If nobody knows what was published last, `list_files` has the SHA-256 of each file.
- `files.json` itself is not published. The tool only reads files below the folder of the session. An artifact holds at most 512 files, one call takes 256 files and 64 MB.
- It stays private.

`ui-shots/design` in the main checkout and the artifact "Moodle-DL design book" (slug `bf93ddc1-01f9-496c-bf53-1b421c261f10`) hold the last book of all states, which is kept.
The scripts refuse this folder. Never write into it, and never publish to this slug.

## 9. Packages

`packaging/` builds what students download: an AppImage for Linux, a setup program for Windows and a dmg for macOS.
Each has the window, the command line, Python, the built-in browser, a small ffmpeg and quickjs. The workflow
`.github/workflows/packages.yml` builds and tries all three when a pull request changes something about packages, and once
a week on `main`, so that a broken build is noticed. The files are at the bottom of the page of the run for 14 days. The job
"Files of a release" prints what a release would get. Only a release gets it attached (section 10).

```sh
packaging/linux/build.sh                  # needs Docker, about 6 minutes the first time, writes to dist/
packaging/linux/smoke_test.sh             # tries it in a container without Python
packaging/linux/smoke_test.sh debian:13-slim
```

On Windows and macOS, `packaging/build.py` and `packaging/smoke_test.py` do the same after ffmpeg was built, see the
workflow for the commands. A package can only be built on its own system, except ffmpeg for Windows, which Linux builds.

- **A foreign file** (ffmpeg, quickjs, the AppImage runtime) stands with its version and checksum in
  `packaging/sources.py`. For a new ffmpeg, check the signature of ffmpeg.org first.
- **ffmpeg** has only what yt-dlp needs to join and repair recordings, and must stay LGPL. The build stops otherwise.
- **The Linux package** is built on Ubuntu 22.04, so it needs glibc 2.35 or later. Libraries that belong to the
  graphics of a desktop stay outside, because the driver needs its own versions (`FROM_THE_DESKTOP` in
  `moodle_dl.spec`). If Qt needs a new library, the build names it, and it goes into `linux/package.Dockerfile`.
- **The Windows package** takes libraries only from the Python packages and the Python of uv. `build.py` gives PyInstaller
  a PATH without other programs, and the check of the licences stops the build for any other library, also for a C++ runtime
  of Microsoft. The C runtime (`ucrtbase.dll`, `api-ms-win-*.dll`) is a part of Windows 10 and 11 and stays outside.
- **Licence texts** are collected from what is really in the package (`packaging/licences.py`). A file that belongs to
  nothing with a known licence stops the build, and the message names it. Code inside of a finished file, such as
  OpenSSL in the Python, can not be found that way: it stands in `packaging/sources.py`.
- **After an update of PySide6**, run `uv run python packaging/collect_licences_of_qt.py`. After an update of uv, which
  brings another Python, change `RELEASE_OF_PYTHON` and `PARTS_OF_PYTHON`. The build stops until both fit.
- **Update and removal on Windows** wait until Moodle-DL has ended, also a run of the task planner. The programs create
  two named mutexes for this, and `setup.iss` names them in `AppMutex`.
- **A window that hangs:** if none of two double clicks ends, the smoke test shows for both what they wrote, where Python was every 2 seconds, and
  on macOS all stacks after 8 seconds and at the end (`packaging/double_clicks.py`).
  The look at all stacks can itself hold both programs up.
- **Updates for videos:** the smoke test also installs a yt-dlp with a newer version from an index on this computer (`tests/fake_updates.py`), and damages it
  afterwards. Another one fails only in a normal start, and both programs have to forget it. It asks neither pypi.org nor GitHub. How it works is in [architecture.md](architecture.md) section 1.1.
- **No signature:** Windows and macOS warn before the first start. On a Mac the app has the free ad hoc signature, so
  nothing in it may change after the build.

## 10. Releasing

Only the maintainer releases. A release on GitHub starts three workflows: `python-publish.yml` (PyPI), `docker-publish.yml` (GHCR)
and `packages.yml` (the packages for students).

1. Check that the jobs of the commit on `main` are green, above all the macOS job, and that the last weekly run of "Packages" is green.
2. Check that `moodle_dl/version.py` has the new version. The packages and PyPI take it from there, not from the tag.
3. If the GUI changed since the last release, make the page of the design guide on `main` and publish it (section 8).
4. On GitHub, open **Releases**, **Draft a new release**, create the tag (the version, for example `2.4.0`) on `main`, and write the text. Link
   [the installation guide](user/install.md) and [the form for problems](https://github.com/C0D3D3V/Moodle-DL/issues/new?template=installation.yml) in it. Then press
   **Publish release**. All three workflows start then, not before, so you can save the release as a draft and publish it later.
   A pre-release gets the packages too, and also goes to PyPI and Docker, but the links to the latest release skip it.
5. After about 15 minutes, longer if GitHub has no free Mac, look at the page of the release. Until then the links to the latest release lead to a page
   without packages. In the end it has:
   - `Moodle-DL-Windows-Setup.exe`, `Moodle-DL-macOS.dmg` and `Moodle-DL-Linux-x86_64.AppImage`. The names never change, so the links in the guide stay right.
   - The source of ffmpeg, which its licence asks for, and `SHA256SUMS`.

   The attestations of the packages are not files. They are under **Actions**, **Attestations**.

If something is missing, open **Actions**, **Packages** and the run of the release:

- **One system has failed:** the others are attached, and the job "Files of a release" names the missing one. Press **Re-run failed jobs**. It adds the missing
  package and completes `SHA256SUMS`. This works for 14 days, as long as the files of the other systems are kept.
- **It fails again:** the reason is probably in the source code, and a second try takes the same code. Repair it on `main` and make a new release.
- **"Attach the files to the release" has failed:** press **Re-run failed jobs** too. Nothing is built again.
- **An attached package turns out to be broken:** delete it on the page of the release, so that nobody downloads it, and make a new release.

A package that failed its smoke test is never attached. It is only at the bottom of the page of the run, so that somebody can look at it.
Each action in a workflow is pinned to a commit, with its version as a comment, and a job may only read unless `tests/tools/test_workflows.py` lists it.
For a new version of an action, change both the commit and the comment.
A release takes nothing from a cache. In the workflow of the packages, only the job "Attach the files to the release" may write, and it builds nothing. The
setting "immutable releases" of the repository must stay off, because the files come after the publishing. GitHub turns the weekly run off if nothing
happened in the repository for 60 days, and shows a button to turn it on again.
