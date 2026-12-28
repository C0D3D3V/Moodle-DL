# MCP server (design)

> **Status:** planned (tickets T-020 to T-023). This page is the specification the implementation follows;
> update it in the same change when the design moves.

`moodle-dl mcp` serves the [Model Context Protocol](https://modelcontextprotocol.io) on stdio, so an
agent (Claude Code, Claude Desktop, any MCP client) can set up Moodle-DL, keep a student's archive in
sync and help the student learn with the material. It is a thin front end over the operations in
`moodle_dl.core` ([architecture.md](architecture.md) section 2.2), built on the official Python MCP SDK.

## 1. Modes

| Mode | Command | Drives |
|---|---|---|
| Headless | `moodle-dl mcp --path ~/moodle` | an in process session on that working directory |
| GUI bridge | `moodle-dl mcp --bridge 127.0.0.1:9876` | the running GUI started with `moodle-dl --gui --control 9876`, for agents that test or demonstrate the GUI |

The control channel of the GUI listens on `127.0.0.1` only and speaks JSON lines
(`{"id":1,"method":"ui.elements"}` -> `{"id":1,"ok":true,"result":...}`).

## 2. Tools

Every tool has a `title` and the four hints (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
`openWorldHint`) so a client can run read only tools without asking.

| Group | Tool | Purpose |
|---|---|---|
| Setup | `site_check` | is the URL a Moodle with the mobile service; which login types it allows (password, browser SSO, embedded SSO, QR) |
| | `login_password`, `login_token`, `login_qr` | store a token; `login_sso_start` returns the URL the student opens (browser SSO or an identity provider), `login_sso_finish` takes the callback |
| | `config_get`, `config_set`, `config_schema` | read (redacted) and change options, with the schema that documents every key |
| Courses | `courses_list`, `courses_search`, `courses_select` | enrolled and public courses, search by name or category, choose what to sync |
| Sync | `sync_plan` | what would be downloaded now: new, changed, moved, deleted, with sizes where known (read only) |
| | `sync_run` | download (all, or a subset from `sync_plan`); progress notifications, cancellable |
| | `sync_status`, `sync_failures` | running job, last result, failed items with their errors |
| Library | `library_tree` | the downloaded archive as course > section > module > files |
| | `library_outline` | one course in course page order: sections, modules, files, page counts, new markers; the basis for exam preparation |
| | `library_search` | full text search over downloaded material (titles, PDFs, slides, HTML, forum posts) |
| | `library_read` | the text of one file (extracted), by page range, with page or slide numbers and the Moodle URL of its module |
| Changes | `changes_since` | the structured change set since the last sync, a sync id or a date: new, changed with a diff summary, moved, deleted, newly available, deadline old and new, new grade |
| | `changes_diff` | the full text diff of one changed item (page, description, assignment instructions) |
| Study | `study_deadlines` | assignments, quizzes and calendar events with due dates and submission status, from the data stored at the last sync with its `as_of` time; `refresh: true` asks Moodle again |
| | `study_grades` | grades and feedback per course and activity |
| | `study_course_overview` | the structure of a course with completion state, for planning |
| | `study_calendar_ics` | writes or returns the local ICS file of open deadlines; never the Moodle feed URL |
| Notes | `notes_save`, `notes_list` | save what the agent produces (summaries, flashcards as Markdown or Anki CSV) into `notes/` beside the archive, never into it; no overwrite without `overwrite: true` |

Tools without `refresh` in the `library_*`, `changes_*` and `study_*` groups read only local data
(`readOnlyHint: true`, `openWorldHint: false`). `notes_save` is the only local write besides sync and
config. Flashcards, summaries and quizzes are agent work on top of these tools; the server only stores
the result. Not offered: the Moodle notification bell and personal messages (docs/coverage.md COV-46).

Bridge mode adds `ui_elements`, `ui_click`, `ui_type`, `ui_key`, `ui_screenshot` and `ui_inspect`,
addressing widgets by `objectName`.

## 3. Resources and prompts

- `moodle-dl://config` (redacted), `moodle-dl://courses`, `moodle-dl://course/{id}/tree`,
  `moodle-dl://course/{id}/outline`, `moodle-dl://changes/latest`, `moodle-dl://deadlines`,
  `moodle-dl://file/{path}` (`application/json` or the file's type).
- Prompts: `study_plan` (deadlines and new material of the next weeks), `whats_new_digest` (what
  changed and what to do now, from `changes_since`), `prepare_exam` (a course's material in reading
  order, from `library_outline`), `flashcards` (cards from chosen files, saved with `notes_save`),
  `weekly_review` (deadlines of the next 14 days, new material, grade changes).

## 4. Conventions

- **Strict arguments.** An unknown argument is a JSON-RPC `-32602` error that names it and lists the
  accepted ones, never silently ignored.
- **Errors.** A failing operation is an `isError` result with the core's message. The server never
  crashes on bad input: a malformed request gets a `-32700` or `-32602` error and the server keeps
  serving; an unexpected exception becomes `internal error: ...` and the session stays usable.
- **Long jobs.** `sync_run` runs as a background job. With a `progressToken` the server sends
  `notifications/progress` (files and bytes done, current item) at most every 250 ms; a
  `notifications/cancelled` stops the job, leaves out the files that are not complete, keeps everything finished and reports
  the rest as not downloaded. `sync_status` answers while a job runs.
- **No secrets.** Tokens, private tokens, passwords and cookies are never part of a result, a resource
  or a log line. `config_get` replaces them with `"<set>"`. `login_*` results say only whether the login
  worked and as whom.
- **Read only towards Moodle** ([AGENTS.md](../AGENTS.md) section 1) holds for every tool. No tool
  submits, posts, enrols or marks anything on Moodle.
- **Paths stay inside the archive.** `library_read` and `moodle-dl://file/` reject paths outside the
  download folder.
- **Calendar feed.** The Moodle calendar export URL is a permanent credential; no tool returns it.

## 5. Remote use

In server mode (T-036, [roadmap.md](roadmap.md) M7) the same tools can be served over streamable
HTTP at `/mcp`: opt in, behind the server's authentication, with the login and config tools not offered
remotely by default. Phone clients reach remote MCP servers only over public HTTPS, which needs a tunnel or a
reverse proxy and strong authentication (the MCP authorization spec); the T-036 spike decides how.

## 6. Registering the server

```sh
claude mcp add moodle-dl -- moodle-dl mcp --path ~/moodle
```

```json
{ "mcpServers": { "moodle-dl": { "command": "moodle-dl", "args": ["mcp", "--path", "/home/me/moodle"] } } }
```

The repository's `.mcp.json` will register a headless server on a scratch working directory with the
fake Moodle site for development.

## 7. Tests

Every tool gets a test through an in process MCP client session against the fake Moodle site: its
annotations, strict argument errors, the happy path, a Moodle error, and, for `sync_run`, progress and
cancellation. A test enumerates `tools/list` and fails for a tool without a title, hints or test.
