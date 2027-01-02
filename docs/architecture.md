# Architecture

> **Last reviewed:** 2026-10-16 · **Last updated:** 2027-01-01

Section 1 describes the code as it is. Section 2 describes where it is going; tickets refer to it.

## 1. Today

### 1.1 Packages and layers

```text
moodle_dl/
  types.py, utils.py      L0  data classes (File, Course, MoodleURL, MoodleDlOpts, TaskStatus...), path and SSL helpers
  config.py               L0  ConfigHelper: the values of config.json behind getters, and saving them
  config_schema.py        L0  every option of config.json: key, kind, default, text for the reference, former names
  config_kinds.py         L0  the kinds of values (switch, list, object...): what they accept, what a wrong value clearly means, and as JSON Schema
  config_reading.py       L0  what a value that nobody can read means for a run: its default, a course left out, or the end
  config_file.py          L0  reads config.json, lets only one program save at a time, keeps copies of damaged files
  shown_settings.py       L0  what a page showed, so that it saves only what the user changed in it
  private_file.py         L0  writes config.json and its copies: private, and replaced in one step if possible
  config_migrations.py    L0  moves renamed config keys to their current place when config.json is loaded
  run_options.py          L0  parallelism, TLS and verbosity: command line flag, then config.json, then default
  censoring.py            L0  replaces secrets in everything that is logged or reported
  error_text.py           L0  describes errors and addresses without headers, queries and passwords
  logging_setup.py        L0  log handlers, verbosity
  lost_output.py          L0  a program without a console: replaces the missing streams and logs to a file
  packaged_program.py     L0  what is different in a package: included tools, environment of other programs, own path
  part_for_videos.py      L0  which yt-dlp a package uses: the included one or an installed update
  bundled_tools.py        L0  finds ffmpeg, ffprobe and a JavaScript runtime and gives their places to yt-dlp
  http_connections.py     L0  HttpConnections: the connections of one run, which stay open between its asynchronous requests
  blocking_call.py        L0  waits for a blocking request to Moodle, and leaves it alone if the scan is stopped
  database.py             L1  StateRecorder: reads and writes the entries of moodle_state.db (SQLite)
  database_copy.py        L0  a copy of moodle_state.db beside it, before its structure or its addresses change
  database_schema.py      L0  the tables of moodle_state.db and the steps from an older version to the current one
  file_comparison.py      L1  which files of a course are the same, changed, moved or new
  names_of_activities.py  L1  which activities have a folder, and which paths contain a former name of an activity
  file_naming.py          L0  how names on Moodle become names of files and folders
  answer_store.py         L1  AnswerStore: table remembered_answers in moodle_state.db, outside the schema version
  left_out_courses.py     L1  courses that a run leaves out although the user wants them, and the table left_out_courses with what the user knows of them. The table public_courses
                              tells a public course that the user has removed from an own one that has vanished
  moved_database.py       L1  gives all entries of moodle_state.db the new address of the Moodle, after a copy
  switched_off.py         L0  the note in config.json about what is off since a damaged file was replaced
  sqlite_transaction.py   L0  commit, roll back and close, for all that use moodle_state.db
  moodle/                 L1  Moodle web service client and content discovery
    request_helper.py         REST calls (sync requests and async aiohttp), retries, error parsing
    core_handler.py           site info, enrolled courses, course contents
    public_courses.py         asks for the chosen public courses, one by one if Moodle refuses all together, but not after a fault of the server
    page_guard.py             which URLs may be requested, so that no request logs a view
    pluginfile.py             recognises a file of Moodle by its address
    error_answers.py          tells an error that Moodle sends instead of a file from the file
    saved_error_answers.py    replaces such errors that older versions saved as files
    pending_files.py          tries files again that Moodle lists only once, like those of forum posts
    saved_posts.py            up to which time the archive knows a forum discussion
    forum_discussion.py       what the list of a forum says about one discussion
    skipped_discussions.py    which discussions Moodle did not send, and when they are asked for again
    known_discussions.py      what is known about the discussions of a forum, also which can show hidden answers soon
    saved_placeholders.py     replaces the placeholders of hidden posts that older versions saved
    places_of_saved_posts.py  finds saved posts that Moodle lists again under another name or id
    same_named_events.py      keeps events with the same time and name apart
    event_addresses.py        the address of an event, with its start and id
    former_addresses.py       writes the addresses of a Moodle that has moved in the way of today
    html_addresses.py         finds the addresses in the tags of a text
    unfinished_html.py        ends what a page starts and never ends, before it is converted
    offline_page.py           a saved quiz or lesson loads only pictures, sounds and videos: no scripts, no forms, links instead of frames
    old_pages.py              recognises quizzes and lessons of versions up to 2.3.13 and replaces the parts that load scripts
    offline_css.py            the part of its styles that loads nothing
    quiz_review.py            the page of a quiz attempt
    lesson_feedback.py        the answers in a lesson with their feedback, without what only teachers may see
    embedded_files.py         each file that a text shows arrives once, also in archives of older versions
    activity_updates.py       asks Moodle which activities changed since a time
    answer_fields.py          picks the needed fields out of an answer and refuses damaged ones
    login_guard.py            token, password and autologin key go only to the server that the user knows
    remembered_answers.py     calls web service functions that log a view only after a change, and keeps notes, such as
                              which posts a forum discussion had when it was read
    open_attempts.py          reads open quiz attempts, only with their option and only if their time is not over
    wanted_activities.py      which activities are left out, asked before the requests for their details
    quiz_list.py              asks for the lists of quizzes, only after a change if Moodle logs an entry for it
    quiz_rules.py             which rules block a quiz, only for the option for open attempts
    view_logging.py           opt in and "only once" for activities whose page logs a view
    cookie_handler.py         autologin key -> MoodleSession cookie for cookie only content
    event_pages.py            the page of a calendar event, in the language of the user
    site_time_zone.py         the time zone of the Moodle, for the times of events
    contents_list.py          reads and builds the table of contents that Moodle sends as JSON text
    mods/                     one class per activity type (assign, book, calendar, data, folder,
                              forum, imscp, lesson, page, quiz, workshop), listed in mods/__init__.py
    course_sections.py        checks the sections of a course: refuses the answer if a place is missing, leaves out an odd text, name or folder
    subsections.py            finds the section in which a subsection lies
    texts_in_flat_courses.py  without folders for sections, a text stays at its place when its section gets another name
    result_builder.py         merges course contents and mod results into Course.files
    always_skip.py            files the user chose to never download
    moodle_service.py         login with a password, fetch_state(), course and file filters
  file_lock.py            L0  a lock on a file that the system ends with the process
  path_identity.py        L0  whether two spellings of a path lead to the same file
  downloader/             L2  DownloadService (async task pool, status), Task (one file), extractors/ (yt-dlp),
                              guarded_clients.py (aiohttp and yt-dlp ask page_guard.py before each request and
                              redirect), existing_folders.py (reuses folders whose long names older versions cut later),
                              external_program.py (runs a program of external_file_downloaders), program_run.py (starts any
                              program of the user and ends it with its children, on Windows through windows_job.py),
                              skippable_wait.py (ends the wait for a server when the user skips the file),
                              stored_paths.py (finds the file of an earlier sync before it is moved or renamed),
                              local_links.py (points addresses in saved pages to the downloaded files,
                              which address_replacer.py finds in HTML and Markdown),
                              saved_file.py (replaces the content of a file in place)
  failures.py             L2  which kind of failure an exception is, by its type and codes
  language.py             L0  the language of the user and the catalogs in locale/, without Qt
  notifications/          L2  console, mail, telegram, discord, ntfy, xmpp; notifier.py sends to all of them.
                              news.py says what happened, message_builder.py has all words and makes a Message,
                              chat_formatter.py and mail_formatter.py write it, remote_service.py keeps it
                              short, and patient_request.py waits for a chat that is too busy
  core/                   L3  what the front ends call: Session (session.py), which Moodle is behind an address (site_check.py,
                              and public_settings.py reads what it offers, login_ways.py names the ways to offer), each way to
                              log in and the logout (login.py, and web_login.py for a login in a browser), courses and sections (courses.py), a sync
                              (sync.py), the command of the user after it (post_sync_command.py), how to watch and stop it (run_control.py), one run at a time (run_lock.py),
                              skipping files of a scan (skipping.py), missing files and outdated copies (archive.py),
                              improvements of saved pages that the user agrees to (improving_pages.py), the
                              errors of Moodle that a front end tells apart (errors.py), and what a folder is that the
                              user chooses in the window (folder_choice.py)
  cli/                    L4  interactive wizards (config, notifications, database, token),
                              prompts.py asks a question in the terminal
  gui/                    L4  PySide6 front end: pages, dialogs, QThread workers, i18n
  main.py                 L4  argparse entry point, lock of the run, Sentry, --log-responses
```

`lint-imports` enforces that L0 to L3 never import `cli`, `gui`, `main` or Qt, that L0 to L2 never import `core`,
and that `cli` and `gui` never import each other. `cli`, `gui` and `main` import nothing from `moodle`, `downloader` and
`database`: they reach them only through `core`. The core never imports `readchar` either: only `cli/prompts.py` needs it.
A new module below the front ends has to be put into two lists in `pyproject.toml`: the layers, and the modules without Qt and prompts.

**Running from a package.** `packaged_program.py` is the only place that knows whether PyInstaller has built the
program. A package has `ffmpeg`, `ffprobe` and `qjs` in the folder `tools` of `sys._MEIPASS`. For each tool the place in
`yt_dlp_options` wins, then the system, then the package. Every program that Moodle-DL starts itself gets
`environment_for_other_programs()`, and the GUI opens links only with `gui/open_link.py`, because the libraries of the
package must not reach other programs. For its own programs yt-dlp restores the library paths itself.
yt-dlp gets full paths, because Windows starts a bare name from the current folder first, which is usually the folder with the downloads. For the
other programs that yt-dlp knows, `main()` sets `NoDefaultCurrentDirectoryInExePath` on Windows.

**Updates** (`core/updates.py`, `part_for_videos.py`, `core/trial_of_an_update.py`, `gui/updates.py`). Moodle-DL itself is only looked for on GitHub. A package
also gets a newer yt-dlp from PyPI:

- The two wheels stay packed in a private folder of the user. `installed.json` names them with their SHA-256 and is replaced last, so a half finished update is
  never used. An update gets a folder of its own, because another run can still use the one before.
- Before that, the command line of the package starts itself in a trial (`--try-update-for-videos`): the wheels load, a video of a local server arrives, and
  **every client** of yt-dlp for web pages is refused a page of Moodle that logs a view, also after a redirect. One client that gets around `page_guard.py`
  is enough to refuse the update, and so is one that opens only https and can not be tried.
- The start scripts in `packaging/` call `use_part_for_videos()` before anything imports `yt_dlp`. It checks the SHA-256, puts the wheels first in `sys.path` and
  imports them and `moodle_dl.main`, so everything of yt-dlp that a start needs. Whatever goes wrong there leads to the included yt-dlp, and an update that
  can not be loaded is forgotten. An update counts only for the version of Moodle-DL that tried it.
- pip and Docker never look for or use such an update. The command line never looks for one.

**Without a console.** On Windows such a program has no `sys.stdout` and no `sys.stderr`. `main()` and the start scripts replace them, and the
log goes to `MoodleDL.log` in the chosen folder, or in the log folder of the user if that one can not be written. The
same happens if the GUI runs from a package without a terminal. If the GUI then can not start, the error is logged first,
and after that `gui/start_error.py` shows it.

### 1.2 One sync run

1. `main.py` parses options into `MoodleDlOpts`, loads `config.json` (`Session.load_config()`), takes the
   lock of the run in the misc files folder and calls `sync()` in `core/sync.py`, which does the steps 2 to 4.
2. `plan_sync()` follows a move of the Moodle, opens the database, connects and calls `find_changes()`, which calls `MoodleService.fetch_state()` and leaves out moves whose file is missing:
   - `core_webservice_get_site_info` -> user id and Moodle version (or taken from the config);
   - optionally `tool_mobile_get_autologin_key` -> session cookie;
   - `core_enrol_get_users_courses` (+ `core_course_get_courses_by_field` for public courses), course
     filter (whitelist or blacklist). A course in both lists is loaded once, as one of the user;
   - `core_course_get_contents` per course, in parallel. A course that Moodle does not show, or whose content it refuses, is left out of the
     run like one that it no longer lists, so its files never count as deleted. If all are refused and the user is enrolled in one of them, the run ends with the error.
     Only an answer of Moodle itself (`is_refusal_of_moodle()`) counts as a refusal and is told to the user. After a fault of the server or of what stands before it (`is_fault_of_the_server()`: any HTTP
     status other than 200, a web page, no database), only this run leaves the course out (`ScannedCourses.missed`),
     and the user is told when that has lasted for more than a day and three runs (`LeftOutCourseStore.update()`). `async_load_core_contents()` asks for each course once, and then once more for those with such a fault, one after
     the other until the next fault. After a 429, or after five minutes of faults without any course, no further course is asked for. If no course
     arrives because of it, the run ends with the error;
   - every mod in `mods/` fetches its instances for all courses at once (`*_get_*_by_courses`) and the
     details per instance (attempts, submissions, discussions...), skipping work when the mod is
     switched off and using the last known timestamp per module to load only newer content. `WantedActivities` (`wanted_activities.py`)
     says which activities the user wants, and only these are asked for details; submissions and
     lesson pages come from `remembered_answers.py` unless Moodle reports a change, and the list of quizzes from `quiz_list.py`;
   - `ResultBuilder` turns sections, modules, descriptions, mod results and links found in HTML into
     a flat `Course.files` list of `File` objects. A file of Moodle that a text shows or links becomes an
     `embedded_file`;
   - after a move, `take_over_texts_before_a_move()` finds texts that differ only by the address of the Moodle;
   - in a full sync (`MoodleDlOpts.full_sync`), the mods ignore the last timestamps and read everything;
   - `use_places_of_saved_posts()` gives posts that Moodle lists again the names they have in the archive, except that of the forum, in a normal sync only
     those whose entry has the instance id of the forum or the section name of an older version;
   - `follow_sections_of_texts_in_flat_courses()` gives entries of texts the new name of their section, if the course has no folders for sections;
   - `separate_same_named_events()` removes events that the archive has, and notes one that is missing beside another one
     with the same time and name;
   - `StateRecorder.changes_of_new_version()` compares with the database: new, modified, moved,
     deleted;
   - `add_files_with_saved_error()` adds files whose saved content is an error message of Moodle;
   - `add_pending_files()` adds files of forums and calendars that did not arrive in an earlier run or were skipped,
     because Moodle is asked only for newer posts and events;
   - option and filter passes (per course options, excluded extensions, max file size, sections);
   - `settle_embedded_files()` drops embedded files that an activity lists or the archive has. It runs after the
     filters, because only a file that is downloaded can replace another one;
   - `note_files_listed_only_once()` notes the files in `always_skip_files` that Moodle lists only once.
3. `download()` runs a `DownloadService`, which creates one `Task` per changed file and runs them with bounded parallelism. A
   task either downloads a Moodle file (token in the URL), writes a description (`.md`) or HTML file,
   writes a link shortcut (`downloader/shortcuts.py` decides which addresses get only a text file), or hands an
   external URL to yt-dlp, an extractor or a configured external
   program. Files that Moodle lists only once are noted in the database (`pending_files`) before the first
   download, or when the user skips them, and the note goes in the transaction that saves the file. An error that Moodle sends instead of a
   file is a failure. If it concerns all files, like an invalid token, the other files are not requested and
   one failure stands for all. A moved file only changes its place on disk. Every finished task is saved to
   the database. The placeholder of a hidden post that an older version saved becomes an old version of the post, once that is saved. At the end, addresses in saved HTML and Markdown files are pointed to the downloaded copies
   (`local_links.py`).
4. `send_news()` sends the changes and the failed tasks to the channels, and `run_post_sync_command()` starts the command of the user, if there is one; `main.py` releases the lock. The changes count as sent
   as soon as one remote channel worked, so that a broken channel never makes the others repeat a message. A retry per channel needs the state
   per channel in the database.

**A login that expires** ends a run with an `ExpiredLoginError`, before or in the middle of it. Moodle answers an expired token once
with `accessexception` and then with `invalidtoken`, but `accessexception` also stands for a closed function or for apps that are switched
off. So `MoodleService.check_that_login_is_valid()` asks once more, and only `invalidtoken` counts as expired. A scan asks also if a module
took such a refusal for a missing right, because its files would count as deleted otherwise. After a download, `find_needed_login()`
separates the files that failed because of it, and the news about the others are still sent. In a terminal, `main.py` offers a new
login once and runs again. The question ends after two minutes without a key, because a console can be one that nobody sees and the run holds
the lock. The pages Download and Courses offer the login with a button. Without a terminal, nobody is asked.

**A redirect to another server** ends a run or a login in the same way, with a `RefusedRedirectError` before anything is sent.
`login_guard.py` compares each redirect with the saved address: `www.` more or less and http to https go on, and every other host, another port
and the way from https to http do not. That holds for every status. After 301 and 302 the clients would send a GET without the token, which
looks like an expired login, so an allowed redirect of them keeps the content of the request.
An address that is not plain is refused with `InvalidURL`: another scheme, a user name, control characters, spaces or a backslash before the path,
or a host that changes when it is parsed and written again. Two clients can read such an address as two different servers, so the guard never guesses.
`find_target_of_redirect()` judges the text of a redirect in the same way before anything parses or joins it, for every client: it has to be a plain
address of a server or a plain relative one. requests then gets the checked address instead of the text of the server. aiohttp and yt-dlp read the
text again, because they offer no public way to replace it.
Downloads have the token in their address, and a server can repeat the whole address in a redirect, so `page_guard.py` asks the same rule for
each address that contains the token. Such a file only fails itself (`RefusedFileError`). `find_needed_login()` then asks the web service,
and the run ends only if that leads away too.

**The address of a file** may also be on another host that Moodle itself lists. `find_address_for_secrets()` is the only place that decides about
files that a Moodle with https lists with http: on its own host they are asked for with https, on another host they fail before anything is sent.
The user can allow such a server by name (`send_token_unencrypted_to`). `read_unencrypted_server()` reads the name by the same strict rules as a listed address, and only exactly this host and port counts,
only for a file that Moodle lists there and that is asked for with the token. Then `TokenGuard` lets the token stay at this server, and all redirects, cookies and activities are treated as without a permission.
`save_checked_login()` takes the permissions away in the same write as the new login, unless it is certain that the same account has allowed them.
For a Moodle with https, `keep_cookies_encrypted()` marks its cookies as `Secure` in each run. `GuardedYoutubeDL` takes the token out of all
headers and out of everything that it writes down, because yt-dlp names the page of a video to the server of the video and to ffmpeg.
A user name and a password for the web server in the saved address go only to the web service and into the built-in browser of the login, never
into the address of a file or into an address for the normal browser.

**After a login at a new address,** `is_of_another_account()` takes an equal user id there for the same account only with evidence: the
same token, or a saved address that leads to the new one. Cookies are kept only with the same token.

The GUI calls the same functions, because the user chooses the files between scan and download. Each worker in
`gui/workers.py` (`FetchWorker` for the scan, `DownloadWorker` for the download and the news) is a `QThread` with its own
event loop that hands the results to the page as signals.

**One run at a time.** `core/run_lock.py` holds a lock on `running.lock`. The system ends it with the process, so a file that
a crash left behind blocks nobody. The command line holds it during its whole command and ends with an error if it is taken. The
GUI holds it during a scan, during a download with its news, and while a dialog deletes something, but not while it shows the
list. If it is taken, the page waits and starts by itself. `download()` compares what the database knows with the end of the
scan, and refuses an outdated plan (`OutdatedPlanError`), so that no file arrives twice. Limits:

- A drive without locks: the file itself counts. After a crash the window asks and removes it (`LeftoverFile`), but only the file it has asked about.
  A file that can not be opened for writing belongs to another user. If the system can not lock it either, nobody knows whether that run still works, so the window only waits.
  On the command line somebody has to delete it.
- Locks reach only as far as the drive passes them on. A container in Docker Desktop and the system around it, or WSL and Windows,
  do not always see the locks of each other. Containers on the same Linux system do.
- An older version of Moodle-DL refuses to run beside a newer one, but not the other way round, because it only creates the file.

**Two programs save in one `config.json`.** The window can be open for days while the command line, a second window or an editor
changes the file. So `ConfigHelper.in_one_write()` works with what is in the file now and not with what the program knows from before:

- It locks `config.json.lock`, reads the file, runs the block, looks once more whether an editor has changed the file, and writes. Only the keys
  that the block changed are replaced. Whoever adds to a list or an object has to read it inside the block. `set_property()` is such a block too.
- The block must not wait for anything: no request to a Moodle, no question to the user, no look into the database, which a run can keep busy for seconds. Who needs this lock can already hold the lock of the run, but never
  takes the lock of the run while holding this one.
- A page has old values in its fields. It notes what it showed (`ShownSettings`). A field that the user left alone replaces no value that
  another program has changed. If both changed it, the user who saves now wins. Two things are finer: ticks of courses and sections count one by one, and
  a server without encryption that somebody took out stays out. One thing is coarser: the fields of a channel that form its login count as one value,
  so that a new password never gets to the server of somebody else. The questions of the wizard (`--config`) work like the fields of a page.
- If the file is damaged or can not be opened, nothing is written, and the page shows the reason. A file that can not be opened is never replaced. A damaged one is replaced by a program that
  could never read it, by a log out and a login (`may_replace_damaged_file`), because the window advises to log in again, and by the next save after a page has shown the
  `DamagedConfigError` (`is_known_to_the_user`, set by `Message.show_failed_save()`), if the file is still the same. What the user did not mean as a save (hiding a
  message, the language of the system, the note of a run, the corrections of a scan after a move) never replaces it (`may_replace_damaged_file=False`). All keep a copy (`config.json.broken`) and write the known settings without
  the permissions that somebody may have withdrawn in the damaged file (`needs_permission` in the schema): servers without encryption, weaker checks of the connection,
  downloads that log a view, and open quiz attempts. After each log out, before and after each login, and whenever a save of the window
  has replaced a damaged file (`on_damaged_file_replaced`), the running program checks connections as the file says now.
  Only a scan that is already running ends with the old check, because it has a copy of the options. The page Courses then shows what is off, and keeps the unsaved ticks of the user
  (`show_options_changed_elsewhere()`), because parts of this page and the windows above it save on their own. While the file
  is damaged, the page Login uses a weaker check only if a flag asks for it.
- The same write notes what was on and is off now (`switched_off_after_damage`, `switched_off.py`): options, courses, servers and the name of the copy. `SwitchedOffNotice` of the window shows it on
  each page until the user hides it, a run on the command line says it once, but not with `--quiet`. Every save takes out what is on again. The note is no permission, and a change of it is no changed setting for `load()`.
  `needs_permission` and `only_with` in the schema say what counts there, also for single courses. `gui/widgets/switched_off_message.py` needs the name of a new option, and a new sentence if no sentence there fits its risk.
- A file that is missing is read again for a moment, because many editors take the old one away first. After that it is written again with all known settings.
- If no lock is possible (a folder that is write protected, a drive without locks), the save runs without one. Then two saves in the same few milliseconds can still lose one.
  A lock file that a killed program left on a drive without locks is removed after 2 seconds. Who finds that another program was faster with that waits once more. If another program holds the lock for so long, the save fails.
  If the lock file can not be removed or belongs to another user, only the first save of a program waits for it.
- What a save took over from others still counts as a change for the next `load()`, so the page Download notices that its scan is outdated.

**Start with a double click.** The program of a package for the double click calls `start_window_program()` in `main.py`. Without `--path` its options
have no folder (`opts.path` is None). Only then `gui/desktop_window.py` takes the place of the `MainWindow`: it asks once for the folder, remembers it
in the settings of the GUI (`gui/folder_memory.py`, not in `config.json`) and can switch to another one. With `--path`, and for `moodle-dl --gui`, nothing is
asked or remembered. The log of such a start lies in the log folder of the user, because the course folder can be missing or switched. `MainWindow` builds
all pages anew for each folder, so nothing of the last one can stay.

**One window for each folder** (`gui/one_window.py`). Each window locks a file with the hash of the course folder as its name, on Linux in the
runtime folder of the session, elsewhere in the data folder of the user. It listens on a `QLocalServer` with the same name half a second after it handles its first events, so usually after its first painting, which can be slow. A second
double click finds the lock taken, calls the open window to the front and ends. If nobody listens yet, the window still starts, and the second start waits up to a
minute. An open window that switches its folder waits only 5 seconds, because it does not react meanwhile. A window that can not listen gives its lock back. A window that listens but does not answer within 5 seconds is named as one that hangs, also if it is only busy for so long. The caller ends the connection, because Windows throws away what was not read yet. This lock says nothing
about work in the folder, so an open window never holds up cron. A start from the terminal always opens its own window.

**Public courses** (`core/public_courses.py`). `parse_question()` recognises a name, an address or a number, `find_courses()` asks Moodle, and `check_public_course()` asks for the content before
`ConfigHelper.add_public_course()` saves. None of them saves by itself, so a window that is closed during a check adds nothing. The window (`AddPublicCourseDialog`) and `cli/public_courses.py` use the same functions.

**A moved Moodle** (`core/moved_moodle.py`). Only the student knows whether another address is still the same Moodle, so nothing is guessed. After the check of a login at
another address with the same user id, `find_former_moodle()` (`core/login.py`) finds out whether the folder has only entries of the old address, and the front end asks. A "yes" is
written together with the login, as `moodle_moved_from` in `config.json`. `plan_sync()` calls `follow_moved_moodle()` before it asks the Moodle anything, under the lock of the run, so a scan
never goes on without the move, and a failure is one of the scan. In one transaction, after a copy of the database (`moodle_state.before_move_<date>.db`), `change_address()` writes the new address into:
- `files`: the address, and the name of a link in a text, which is its address;
- `pending_files`: the same two fields;
- `remembered_answers`: the site, and the addresses of files inside of the answers. If an answer is there for both addresses, the new one counts and the old one goes. Notes for all users are joined, and a way back keeps them.

Links that are always skipped get the new address in `config.json`. `saved_error_answers` and `left_out_courses` have no address. Cookies belong to the old host and stay as useless as they are, the files on the disk
are not touched. The hash of a text can not be changed, because the text is not stored. So the table `former_addresses` keeps where the Moodle was, and
`take_over_texts_before_a_move()` compares each listed text also as it was at each former address. Links in texts that still have a former address count as links to the present one. An older version of
Moodle-DL ignores the table.

If only the scheme or `www.` changes, it is the same Moodle (`is_same_moodle()`), so nobody is asked: `save_checked_login()` writes the note by itself if the user id is not another one. Such a move never takes another one back.

A login back at a former address takes the move back: it is no longer a former one, and the address that the files leave does not become one, because links to another Moodle would lead to the own one after a wrong "yes".
The table also has the last remembered answer from before each move. Later ones are deleted on the way back, because another Moodle with the same ids could have given them. If somebody logs in elsewhere during a move, the note in `config.json` then names the address that the files have now.

**A moved folder** (`core/moved_folder.py`). `saved_to` has whole paths, and config.json can have them too. Before each scan of the window and each command, `find_move()` looks
at the files whose path is not in the folder for the downloads. Nothing remembers the old folder: the end of an old path that leads to a file here (at least the course folder and the
name) gives it away. `follow()` corrects config.json first and then the paths in one transaction, under the lock of the run. If it is interrupted,
the next start corrects the rest or asks again. The schema stays, so older versions read the database as before.

- Clear: no file is also in the old place, and at least half of the current files with an old path are here.
- An answer counts only as long as config.json names the same folders as in the question (`Move.saved_folders`). Otherwise the question comes again.
- Files in two places: the window asks and does not scan without an answer, because a download could rename or move files in the other folder. The command line asks in a
  terminal. Without one (cron) it ends with an error, changes nothing and tells the channels.
- Fewer than half of the files are here: a question too. If a missing file still lies in the old folder, and that folder has a config.json, it counts as two places. "Not now" and cron go on without a change, except if config.json still names the old folder.
- If no file is found here, nothing is said: then the user has only chosen another folder for new downloads.
- `misc_files_path` and `download_path` can lead to a drive that is not connected, so a missing place alone proves nothing. They only change if `misc_files_path` leads to the old folder
  of Moodle-DL: the database lies here in the same way as there, and at least one current file that it names is here too. `download_path` follows only if it lies in that folder. If both
  databases are there, this is a copy only if the other folder has a config.json too.
- Files that are missing here get their path here too, so that no run touches the old folder, also if it was a copy and the drive of the first folder comes back.
- If config.json names another folder and the database here can not be read (damaged, or locked by another program), nobody knows whether this is a copy. `find_move()` raises `UnreadableDatabaseError`,
  and the window and the command line stop before they use the other folder. The lock of the run, the cookies and `responses.log` then belong to the folder of this database. If config.json names no other folder, the run itself reports a damaged database.
  An empty file counts as unreadable too if the other folder has a config.json. If the database here is damaged and not only locked, the other folder has no config.json, and the place in `misc_files_path` exists, the program goes on with
  that place: the user has chosen it because of the damage.
- `save_places()` writes both settings. If the downloads are in a folder inside the folder of Moodle-DL, it also saves `misc_files_path`, otherwise nothing would tell the old folder.
- `delete_old_files()` and `forget_files()` do nothing before the user has answered. After "Not now" with few files, only old files in this folder can be deleted. The window also looks before it opens "Missing files" and "Outdated copies".

A `RunControl` reports the phases of a run and can stop it from any thread. A stop during the scan raises `RunStoppedError`,
which is no failure. During the download it skips what is not complete, and the user still hears about what has arrived. During the command of the user it ends only the command.
A scan ends at once while it waits for Moodle, else after the current step (comparing, writing to the database). The cookies are the exception: they are
written to a file, so a stop waits until they are fetched, for several minutes if Moodle does not answer then.
The answer to a request that logs a view is still remembered if it comes within three seconds, so that the next scan does not ask again.
An error that ends a scan starts no more requests either, see `gather_or_cancel()`.
A file ends at once while it waits for a server. yt-dlp waits in a thread that nobody can interrupt, so it looks at the wish with each
request and each piece of data, after 20 seconds without data at the latest, unless `socket_timeout` in `yt_dlp_options` says otherwise.
ffmpeg, which joins, converts or loads a video for yt-dlp, and the move of a file to another drive are not interrupted.
An activity whose page logs a view counts as opened directly before the first request, so a skip before it does not use up the only try.
Ctrl+C is different: it ends the process, during a scan after up to three seconds for the answer to a request that logs a view, and the next run sends the news. The numbers of a download change too often for
events, so who shows them reads `RunControl.download.status` at an interval of his own.

A worker is deleted when it has finished: after that, only its Python attributes can be read, not `isFinished()` and other methods of Qt.
A page or dialog starts its workers through `gui/worker_slot.py`, never by itself: after a logout or a new start, an older worker can
still send a result, and the slot leaves it out. `WorkerSlot.is_running` stays true until the old worker has ended, so that no two runs
use the database at the same time. The report about a failed run and the one about courses that are left out have slots of their own and no run lock, because a channel can hang and no button must wait for it. Only `gui_main()` waits for threads, after the window is closed, never a page or dialog. Give every dialog a parent: without one, the garbage collector of Python can delete it
inside the thread of a worker, and the process crashes. Open it with `gui/dialogs/run_dialog()`, which deletes it after it was closed. A list
of rows with check boxes or buttons gets `gui/widgets/row_keys.py`: one stop for the Tab key, and arrow keys inside.

The look of the GUI has one source: `gui/theme.py` holds the colours of the light, dark and high contrast theme, the
spacing and the style sheet, and `gui/icons/` the icons. Pages are built from the parts in `gui/widgets/` and only name the
kind of a widget (`primary`, `danger`, `flat`...). A long explanation goes as `more` to `option()` or `field()`, which put it behind an info
icon. Which part is for what: [gui-design.md](gui-design.md) section 4. Do not install a Python event filter on the application: PySide6
then sees every event of the web view of the SSO login, and the process crashes.

**Does the built-in browser start?** Chromium ends its whole process if it can not start, for example without a sandbox. So
`gui/browser_check.py` tries it in a second process before the first login in the web view, and never at the start of the program. That process is
Moodle-DL itself with the hidden option `--check-built-in-browser`, which `main()` handles before all others: a package calls its own program, because
it has no Python to call, and otherwise Python runs `main()` with `-P`, so that no file of the current folder is taken for a module. It keeps the
environment of the program, because the browser needs the libraries of the package (the browser of the system gets the clean one, see
`packaged_program.py`). It shows a page in a window that stays invisible, and its exit status is the answer. After 10 seconds without one it is stopped, and
the next login tries again. Every other answer is remembered until the program ends. The log says why it failed, also if a library of the system is missing. The login then
goes on in the normal browser.

### 1.3 Data model

- `File` (one row in the `files` table) is identified by course, section, module, content path and
  name, and carries `module_modname` and `content_type` strings (`description`, `html`, `file`,
  `assign_file`, `database_file`, `cookie_mod-...`, `index_mod-...`). These strings are the only typing
  of "what part of which module" a file belongs to, which is why granular options (#210) and reliable
  move detection (#186) are hard today.
- `File.parent_section_name` is the name of the section in which a subsection lies, empty for a normal section. Compare `section_path` and show
  `section_title`, because `section_name` alone can mean two sections. Moodle allows one level, so there is one column and no tree.
- `File.module_id` is the course module id. Activities that are not on the course page have the section id -3. Entries of
  them with the section id -1 have the instance id and stay as they are, see `File.has_instance_id`. To match an entry with
  a listed file, compare `File.activity_key`, because the number alone can mean two activities. Correcting them would need a translation of
  the database, the notes and the skip entries for a rare case. So texts and pages of these activities are saved once more under the right
  id, and an old entry that nothing matches is not reported as deleted, because Moodle most likely still has the file.
- The version of the database is the number of `STEPS` in `database_schema.py`. A new version needs one function and its entry there. All steps and
  the indexes are one transaction, so an end in the middle changes nothing. If all is there, opening writes nothing.
- Before the steps, `database_copy.py` saves a copy (`moodle_state.before_update_to_<version of Moodle-DL>.db`) if any table has an entry. A new step needs
  nothing for it. It is made under the lock of the transaction, so nobody writes in between and two programs make one. Without the copy
  nothing is updated. If the update has failed for sure, the copy is removed again. After a killed or interrupted one it stays, and
  the next start finds the same content and uses it. The program never deletes a copy after its update.
- What a new step may do stands at `STEPS`. An older Moodle-DL goes on with a newer database as
  long as it finds all tables and columns that it knows. If one is missing, it writes nothing and says that a newer Moodle-DL made the database.
- A step looks before it acts, because releases up to 2.3.13 could end in the middle of an update and leave half of it behind. Since version 4
  the columns of `files` count, if the number in the database does not fit them. If the number is too low, as in a copy made with `.dump`, the steps
  from version 4 on run again. Before, if the columns do not fit the number, or if `files`
  and `old_files` both have entries, the database stays as it is, and the message says why.
- Tables that are created on first use (`pending_files`, `saved_error_answers`, `remembered_answers`, `left_out_courses`, `public_courses`, `former_addresses`)
  have no part in the version, and older releases ignore them.
- `Course` holds the files and the per course options (`overwrite_name_with`,
  `create_directory_structure`, excluded sections).
- The config is a JSON object. `config_schema.py` names every option with its kind and default, and the reference for users, the JSON
  schema, the run options and the required keys of the channels come from there. Keys that it does not know stay in the file. A wrong value
  whose meaning is clear is used (`config_kinds.py`). Otherwise its default counts, except if the option has `must_be_readable` in the schema, because it leaves something
  out or says where files go: then `plan_sync()` ends before the first request, or the course is left out (`config_reading.py`). An option with `needs_permission` is only on with
  a real `true`. `load()` names wrong values and unknown keys in the log, never the value, and changes nothing. A page saves no wrong value that the user left alone.
  The getters for the options of a course come in two kinds: `get_options_of_course()` gives what is in the file, `get_option_of_course()` what it means. A sync never writes `config.json`, so a flag of one run is never saved. The GUI saves the language of the system at its
  start, because cron does not know it. A paused channel lies in `paused_notifications` and has no flag, so no sender has to check one,
  and an older version sends nothing there either.
- The choice of courses and of sections is saved only for what Moodle offered. An id that was not offered, for example of a hidden
  course, stays in its list. If the user changes between whitelist and blacklist, the list of courses starts anew with the offered ones.
  If the mode is unknown or its list can not be read, a sync ends before the first request, because it could bring courses that the user left out.
  The window keeps both until the user changes the choice. A missing mode means blacklist.

### 1.4 Known structural debt

| Debt | Effect | Ticket |
|---|---|---|
| `content_type` strings instead of typed content kinds | no granular options, unreliable moves | T-010, T-011 |
| Mods carry no metadata | nothing to build coverage docs, options or GUI from | T-004, T-010 |

### 1.5 Rules of the archive

- **Same file or another one** (`file_comparison.py`): the path in the course decides. If several files of an activity share it, like the
  pictures of an intro and of a page, the address on Moodle decides. A file that is gone from its path has moved to the place with the same address,
  then to the same place inside the activity, and only then to a file with the same size and time, if there is exactly one. In doubt it is
  downloaded again: a second copy costs little, but a wrong match hides a new file for good, and files that arrive together often have the same
  time. If several entries name one path, the file belongs to the one that took the path last, because a download and a move only
  take a free path. If entries can share a file, or one was stored without a download, nothing tells whose file is there, so it is neither moved nor renamed.
- **Moves on disk** (`stored_paths.py`): before a file moves, its old and new path are noted in `moves_with_outdated_links`, under the negative id of the entry. The transaction
  that stores the new path and the new name deletes the note. `find_changes()` in `core/sync.py` completes what a killed run left before the scan (`complete_interrupted_moves()`), so nothing is
  guessed from names. If the file is at neither path, the note stays.
  A file that moves takes no path that another entry still names, also if nothing is there, and none in the note of another killed move (`is_path_of_other_file()`). It gets a number instead. Otherwise `join_moves()`, which knows moves only as pairs of
  paths, would take the moves of both for two moves of one file, and links in saved pages would lead to the wrong file.
  A file that is gone is downloaded again after a move to another section, and a new version always arrives. Only if something tells that the archive can not be reached (`is_out_of_reach()`),
  the file fails and its entry keeps its path: an error on the way to it, a link that leads nowhere, or not one file of the whole archive at its path. This is asked once, before the
  download starts. The docstring of `claim_previous_place()` has a table of all cases. A file that arrives in the empty place of a missing drive ends the doubt, so the next run downloads
  the others there too. If only one course is on a drive that is missing, its files are downloaded again at once.
- **A new name of an activity** (`names_of_activities.py`) is no new path: the comparison finds the entry without the name. Then `is_path_outdated()` asks whether the path
  contains it, as the folder of the activity or as the name of its text or page. If so, the file moves or its new version arrives in the new folder, together with the `_old` copy.
  Names are compared after `FileNaming`, so a space more moves nothing.
  - For the name alone nothing is downloaded (`File.has_renamed_activity`). If the file is not at its path, entry and file stay as they are,
    also in the preview, and the next sync tries again (`StoredPaths.leave_out_waiting_moves()`). So it makes no difference whether the student deleted it or its drive is away.
  - What Moodle does not list, like old posts or the content of a switched off option, moves as a copy of its entry (`follow_new_name()`, `File.is_only_in_archive`).
    No option holds back such a move, except an excluded section and a file that is always skipped. The section that the activity has now
    decides, not the one of the entry: the files of an excluded activity keep the old name until its section is included again.
  - Older versions saved a text once for each name of its activity. One entry goes to the present name, if possible the one that has it. The others are reported as deleted,
    and their files stay.
- **Names** (`file_naming.py`): `FileNaming` makes the names of files and folders. It carries the option `restricted_filenames` and has no default. The
  scan takes it from the config and gives it to the mods, and each `Course` keeps it for its download. Another name moves a file or downloads it again and
  brings back a skipped one, so `tests/fixtures/file_names.json` holds the names as they are. Older versions cut long names a little later. Such
  files and folders are not renamed: the comparison accepts the longer name, and new files go into the existing folder (`existing_folders.py`).
- **Every file lies in the folder it belongs to.** A name from Moodle or a website becomes exactly one name on the disk, also by the rules of Windows, and parts of a
  path that stand for a folder above are left out (`file_naming.py`). A course without a usable name gets a folder with its number. `downloader/storage_folder.py`
  checks the finished path before a file is created or moved, and the one that yt-dlp reports: if it is not inside the download folder, only this file fails. It compares
  names and not the disk, so that the download folder and the folders in it can be links. So a link to another folder that an external program leaves is removed.
  An old version stays beside its file, also if the user has changed the download folder since then.
- **A subsection lies in the folder of its section** (`moodle/subsections.py`), as on the course page. Without a listed parent, for example a hidden one, it lies in the
  folder of the course. Only the tag that Moodle adds for the app is removed from the name, because every other change of a name would move files. An excluded section
  does not exclude its subsections: the choice knows only ids, and Moodle lists each subsection with an id of its own.
- **An excluded section** (`moodle/wanted_activities.py`) costs no request for an activity in it, and everything that the archive has of these activities counts as
  not read, so it stays, also if the activity was in another section before. A section that a teacher hides is an exception: Moodle does not list its activities at all, so what
  was saved of them elsewhere counts as deleted. The lists of a whole course are still asked for, because only they name
  activities that the course page does not show, such as one that is made available in a hidden section. The user can exclude these too, with the section id -3, or -1 in a config of an older version. Then a course without
  a wanted quiz is left out of the list of quizzes, and a quiz that is not on its page counts as not read, also if it was deleted. The same holds for entries of older versions
  with an instance id. A noted file (`moodle/pending_files.py`) follows its forum: it comes if the section of today is wanted and gets the id of that section, but the section name and the folder of the
  time when it was noted, like the other files of its discussion. If Moodle does not list the forum, the section in the note decides. A change of an excluded quiz is no reason to ask for the list of quizzes. Its rules are
  asked only with `download_open_quiz_attempts` and only if the course also has a wanted quiz, because they decide whether the list of the course logs something, and those of the wanted quizzes first.
  The answers of an excluded activity in `remembered_answers.py` count as not used. If its section is included again after more than a year, its views are logged once more.
- **A damaged course page** (`moodle/course_sections.py`) never moves or repeats a file. If a section, an activity, or the name, id or type of one can not be read, nothing
  tells where its files are, so the course is left out of this run like one that Moodle refuses. An odd summary, description or address of an activity, and a file with an odd
  name or folder, are left out alone, and no file of the course counts as deleted in this run. The same holds if an activity whose only file is its address, like an external tool,
  has none. If the list of chapters of a book can not be read, only its table of contents is left out, and the saved one stays. A file with an odd address or type stays, so that a failed download is reported.
- **Events with the same time and name** (`same_named_events.py`) are separate files. If nothing tells which
  one was edited, nothing is replaced: a wrong guess would mark a valid text as old, and old versions are offered for deletion.
- **An event is recognised by its start, its title and its id** (`event_addresses.py`), not by its file name, which holds the local time of the Moodle. The start and the id are
  part of its address in `content_fileurl`. An event keeps the file name that it has. An entry up to 2.3.13 has no address and never gets one, so its
  file name decides. Nothing guesses its time zone, because a wrong guess hides an event that Moodle shows, and a second copy is harmless. That copy has an
  address, so it comes only once.
- **The time of an event** (`site_time_zone.py`) is that of the Moodle (`tool_mobile_get_config`), so all computers give an event the same name. The last zone that it told
  is a note in `remembered_answers`, so a failed call changes nothing. Without one, for example if Moodle has only an old offset like `5.5`, the time of the computer
  counts. Python has no time zone files on Windows, so `tzdata` (Apache-2.0) is a dependency there, and a part of the package for Windows.
- **The page of an event** (`event_pages.py`) is in the language of the config, never in that of the process. `measure_event_page()` gives the size of its entry, which
  is the same in every language, so another language is no change.
- **A file of Moodle in a text** (`embedded_files.py`) is saved next to it, like the Moodle app does for offline use. The options of the text decide, so it has
  none of its own. If Moodle does not have it, or it is above `max_file_size`, no notification says so, because old courses contain many dead
  pictures. If an activity lists it later, it arrives a second time, because the listed one has a size and a time and can be newer.
- **What could not be read is not deleted:** if Moodle refuses a call or leaves something out, the provider names that part with
  `add_unread_part()`. Its files stay as they are until Moodle sends them again. In quizzes and workshops a teacher can hide a single part for good, and
  that counts as deleted. `add_refused_part()` tells the two apart by a short list of error codes, so an unknown error never deletes anything.
- **The site tells which functions it offers** (`functions` of `core_webservice_get_site_info`). `RequestHelper` logs the first call of each function that is
  missing there, so a function that a new Moodle removed is noticed. A type of activity without any function is left out quietly if no course has such an
  activity. Where Moodle replaced a function, `offers()` chooses, like the Moodle app does.
- **An open quiz attempt is not read by default**, because the call for it can hand it in ([quizzes.md](moodle-api/quizzes.md)). It arrives when it is finished. With
  `download_open_quiz_attempts`, `open_attempts.py` reads it: `find_reason_against_reading()` holds all checks, and it gets lists that were read right before the call.
- **The list of quizzes of a course with an exam is asked for only after a change** (`quiz_list.py`), because Moodle logs "access prevented" for each quiz with the
  Safe Exam Browser in it. The same check leaves out the field `hasquestions`, so a course in which every quiz has it can cause no entry. All these courses are asked in
  each sync, in one call. For the others a note keeps the last list, and they are asked again if the quizzes on the course page are others than before, or if Moodle reports a
  change of the settings or of a file of the introduction. If Moodle can not say what changed, the note is used. Versions before 3.2 can never say it, but do not know the
  Safe Exam Browser either, so they are asked every time. A refused list costs only the quizzes.
- **With `download_open_quiz_attempts`, `quiz_rules.py` finds out which rules block a quiz,** and the note keeps them until the quiz changes. A question that failed
  is noted too and repeated after a change of the course, or after a day by the clock of the server, because Moodle can log its entries and then fail. If none of them logs anything,
  the course is asked in each sync and its open attempts are read. With the Safe Exam Browser or an unknown rule they are left out, because the look right before each call would log an entry.
- **A size or a time that is no usable number** counts as unknown (`get_file_size()` and `get_file_time()` in `answer_fields.py`), and the file is saved like any other.
- **Missing files** (`core/archive.py`) are offered without those that the next scan would not bring for one of these reasons: the course or the section is not chosen,
  the kind is switched off, or the filters for file types, sizes and cookies leave them out. For an activity with an option of its own, `MoodleMod.is_switched_off()` says which of its saved files need the option.
- **Skipped files** (`core/skipping.py`): a file that Moodle lists only once is noted before it is skipped, otherwise no later scan would offer it. An
  older entry in `always_skip_files` has no type, and a description and a file can share it, so restoring removes it only if the file has no entry of its own.
- **IMS content packages** (`mods/imscp.py`) come from the course page, and the function of the activity only adds the intro. So a refusal of it, or a damaged
  answer, costs only the intro. If the Moodle does not have the function at all, the text on the course page takes its place. After any other refusal it does not: the two texts differ a
  little, so the intro would count as changed twice.
  That one call is only made with `download_ims_packages` (on by default) and an option that shows something of the intro: `download_descriptions` or `download_links_in_descriptions`.
  So the default config needs no call for packages. Without the call, the saved intro and its files are an unread part and do not count as deleted.
  The table of contents gets the addresses on Moodle, and `LocalLinks` points them to the files. Its hash has the paths in the package instead of the addresses, because each
  upload of the package changes the addresses. So it is saved again if a title, the order or the target of a link changes, also if a target
  is added to or missing in the list of files. A new name of the package moves its files and the table of contents together, so the links between them stay. The heading in the table of
  contents keeps the old name until the table changes itself.
  The revision in the address belongs to the file, because each one can have another content. Moodle only has the current one, so a copy also stands for the addresses with an older revision, but never for
  one with a newer revision (`PluginFile.is_at_least_as_new_as()`). `LocalLinks` and `embedded_files.py` use this rule.
- **Plugins are not asked for with `core_files_get_files`.** It lists the files of an activity only for teachers ([pdfannotator.md](moodle-api/pdfannotator.md)).
- **Forums** (`mods/forum.py`): a normal sync reads the list of discussions until one that lacks nothing was at its place before the last saved post.
  The time of the last saved post alone does not tell where the news end, because pinned and starred discussions come first in every order. Skipping
  the pinned ones is not enough: scheduled discussions and posts that are written during a run would be missed.
  A note in `remembered_answers` keeps which posts a discussion had, because Moodle also raises its time for posts that the student can not see. A
  full sync leaves out posts that were written after Moodle sent the list (its `Date`), and the next sync brings them. A normal sync must not do that, because it
  would lose scheduled discussions.
- **Hidden answers** (`known_discussions.py`): in a question and answer forum, the same note keeps which discussions have fewer posts than Moodle counts. If the
  student has answered there, each sync reads the discussion again until nothing is hidden, but at most until seven days after the own answer. Without an own
  answer it is not read, because the own answer raises the time of the discussion. Then also the time of hidden answers is no reason to read it, otherwise a student who
  never answers would cost one request per question in each sync. An error of a page that is read only for a waiting discussion ends only this
  search. The next syncs repeat it until seven days after the first failure. Answers that older versions missed are left to the full sync, which also notes what is still hidden.
- **Skipped discussions** (`skipped_discussions.py`): a discussion that Moodle does not send is skipped, and newer posts are saved. Nothing in the list would lead
  back to it, because the newest saved post tells where the news end. So one note for all forums in `remembered_answers` keeps its id. It is stored before any post of the forum is handed on. If
  that fails, the forum is left for the next run. After all forums are read, a normal sync asks for the noted discussions directly, wherever they stand in the list: for 7 days in each sync, then once a day, without an
  end (the 7 days start again when Moodle sends posts again), and at most 10 per forum and sync. A full sync asks this way only for those that no forum lists.
- **Which forum gets the posts of a skipped discussion:** the one that Moodle names in the answer, because a teacher can have moved the discussion. If that one is not read in this run (excluded, hidden or refused), nothing is saved and
  the discussion waits as after a failed try. Only if Moodle names none, the forum that listed it last gets them. If that one is not read either, a warning names the full sync as a way, unless the student has excluded
  the forum. If the last forum is not read any more, its discussions are asked for once a day from the start. A course that is not read is not asked about. Only posts that the archive lacks are added, because an author can
  have another name after the repair.
- **When an entry ends:** when the archive has the posts that Moodle sent to each user who asked, or if Moodle says that the discussion is gone. So a preview or a kill loses nothing. The note is stored for all users (`AnswerStore.for_all_users()`, user id 0), does not get too old
  and survives the way back of a moved Moodle, but each entry keeps by user id what Moodle has sent, because two users of an archive can see different posts. An answer without a visible post is no success: Moodle sends it without
  an error if the student can not see the discussion at the moment, for example in another group. Then it is asked for once a day, or as soon as the list shows it, without a warning. For a user who has all posts, the discussion is a normal one again.
- **A broken discussion or a Moodle in trouble** (`find_reach_of_fault()`): errors of the login, maintenance and overload end the run. Only `codingerror` and a discussion that is gone are surely faults of the discussion. After
  every other refusal of a discussion that is not noted yet, in a forum that is read, its list is asked for once more, at most twice per forum and run, and the discussion is noted only if that works. A forum whose list is refused or damaged is left for the next run.
  A noted discussion gets one try per sync, so a missing answer costs the time limit only once. A damaged post is left out, the healthy ones of its discussion are saved, and the discussion is noted.
- **A forum without any saved post** has no end of the news, so its list is read completely in each sync. That also holds if all of its discussions are broken.
- **Full sync:** only the user starts it, nothing searches old archives by itself. It is the normal sync without the last timestamps, so a kind of file that
  older versions forgot needs no search and no tables of its own. Submissions and lessons are left out, because reading them again can log a view.
- **A page that logs a view** gets its database entry before it is opened, so that no later run opens it again by itself, also after a failed download.
- **Links in saved pages** (`local_links.py`): `moves_with_outdated_links` keeps the moves that a page still lacks, and
  `documents_with_updated_links` up to which move a page is current. So no link follows a move twice. A file is matched by its address on Moodle, never by
  its name, because a wrong picture is worse than a dead address. This happens at the end of a run, because the final names are not known before.
- **Improving saved pages** (`core/improving_pages.py`): that links lead to the local copies is upkeep. To remove or replace content needs the consent of the user, for
  each improvement by its own name, because a line in cron must not agree to later ones. An improvement is an `Improvement` there: which pages it knows, and what it makes of
  them. It works without Moodle, recognises a page only by its exact bytes, changes nothing in the database, and a second run finds nothing. The one that exists cleans
  quizzes and lessons: `--clean-quizzes-and-lessons`, after the sync, and the window of "Full scan...", before the scan, because a scan can fail after the user has agreed.
  It is no sync and brings no changes of Moodle, so it does not start the command after a sync.
- **The policy of a saved page** is a second barrier behind the filter of `offline_page.py`. In a cleaned page it is the only one, because its content stays byte for byte.
  It does not stop a redirect (`<meta http-equiv="refresh">`) in such a content, and not a picture with a network path, which Windows would open.
  A picture with another name of the same Moodle (`www.`, another port) counts as one of another website, because nobody knows these names.
  Firefox applies no policy to files on the disk, so a downloaded script or page that such a content embeds still runs there.
  The links below a cleaned page replace what it embeds, and a relative address gets none if it can leave the folder of the downloads or the content has a `<base>`: this helps, but is no barrier, because the content can hide a `<base>` from the check and can hold any link itself.
- **Line ends:** content of Moodle is written with `newline=''`, so an archive is the same on every system.

### 1.6 Rules of the downloads

- **10 files at the same time, of every size** (`max_parallel_downloads`): a small file mostly waits for the answer of the server, and large ones are limited by the
  line. Neither a lower limit for large files nor a number that adapts itself was faster in measurements.
- **Connections are shared, sessions are not** (`http_connections.py`): each call and each file has its own cookies. A server that mixes up its answers must
  not put the content of one file into another. So HEAD requests, links and files without a known size always use a new connection, because nothing else would
  show the mix up, and a file with another size than Moodle lists is loaded once more on a new one. A download that broke is continued only if its first part came
  over a new connection or was announced with the listed size, otherwise it starts again. On a new connection every size is right, because Moodle can list a wrong one.
  Two limits are accepted, because only a new connection for each request would remove them: another file with exactly the listed size is not noticed, and neither is a mixed up answer to a web service call.
- **Which errors stop the other files** (`download_service.py`): one that Moodle checks before it looks at the file (token, account, maintenance) does so at once. A missing
  database connection can pass in seconds, so it does so only after three failures in a row. A status 503 without an error of Moodle never does, because a cache or
  firewall can send it for single files in every run, and all files behind them would never arrive.
- **The command after a sync** (`core/post_sync_command.py`) runs under the lock of the run, after the notifications, and gets the changes of `send_news()`. It raises nothing but Ctrl+C:
  the caller gets a `CommandResult` and tells the channels about a failure. Its list is a temporary file as standard input, because a pipe would block if the command never
  reads. `RunControl.start_command()` makes a stop from now on end the command. Messages that the user has to act on come before it. Arguments, paths and output can hold secrets of other
  programs, so all about it goes into `PROGRAM_LOG`. Of an external program, an error names only the program without its folder, the reason and the exit status. `connect_sentry()` drops that, and the command lines that Sentry notes itself. The option has `needs_permission`: it can only be removed by hand, and who damages the file with that must not get the command back.
- **External programs** (`external_program.py`) start in a new folder, and their files move to the target folder afterwards. Comparing the target folder before and after would
  not work, because other downloads write there too. Nothing tells a program that hangs from one that works silently, so Moodle-DL reports it and the user
  ends it. A wrong entry in the option fails its links, otherwise they would be stored as downloaded.

## 2. Target

### 2.1 Layers

```text
L0  types, utils, config schema            pure data and helpers, no I/O beyond files
L1  moodle (client + content providers),   talks to Moodle; reads and writes local state
    database, library (local index)
L2  downloader, notifications              does the work
L3  core: Session + functions              the only API front ends use
L4  cli, gui, mcp                          presentation only
```

Front ends never import each other, and only L4 may import argparse prompts, Qt or the MCP SDK.

### 2.2 Operations

`moodle_dl.core` has one `Session` (options, config, database, Moodle client) and one module of plain functions
for each area. A function takes the session first (one that only sends messages takes the channels), has types, refuses a wrong argument with a `ValueError` that names it,
and returns data without texts for the user. Errors stay exceptions; `failures.py` says which kind one is, and each front
end has its own sentence for a kind. A bad HTTP status is a `ConnectionError`; a `RequestRejectedError` means that Moodle itself refused the call. Long work also takes a `RunControl`, which reports the phases and can be asked to stop. The
CLI maps options to these functions, the GUI calls them from workers, and an MCP tool is a small function with a
description that calls one. A new capability is a new function plus thin front end code.

Login, courses, sections, syncs, stored files and skipping work this way today.

### 2.3 Content providers

Each Moodle content kind (an activity type like `mod_glossary`, a course level kind like grades or
blocks, an external source like Opencast) is a provider module that declares:

- the `modname` values or course level kind it handles and the minimum Moodle version;
- the web service functions it calls (checked by a test against the read only rule, and used to
  generate the function table in [coverage.md](coverage.md));
- the typed content kinds it produces (for example `glossary.entry`, `glossary.attachment`), each of
  which is a configuration switch, globally and per course;
- how to fetch and how to turn the result into files.

The Moodle app's module prefetch handlers (`src/addons/mod/*/services/handlers/prefetch.ts`) are the
reference for what "download this activity completely" means.

### 2.4 Login

Login lives in the core as one service that offers every method of the Moodle app: site check
(`tool_mobile_get_public_config`), password, browser SSO, embedded browser SSO, identity providers,
QR code, and the token lifecycle (expiry, re-login). Front ends only render the steps (a browser
window or a pasted link in the GUI, a pasted link in the CLI, URLs in MCP, a web page in server
mode). Ticket T-025.

How it works today: `check_site()` finds the Moodle and what it offers, with at most 6 requests and nothing secret. It
raises a `SiteCheckError` for the two decisions of the user, a Moodle without encryption and one with another address,
so a front end can not forget to ask. `find_moodle()` is for a front end that shows the found Moodle first: it follows
the other address and says that it did. A consent to a connection without encryption counts only for an address where
https leads to no Moodle. `find_login_ways()` (`core/login_ways.py`) says which ways to offer, in which order. A way to
log in first checks and saves nothing (`check_password()`, `check_token()`, `check_web_answer()`), which asks the Moodle
whose token it is. Then the front end asks the user if `is_of_another_account()`, and `save_checked_login()` saves
address, token, user and version in one write. A run asks for user and version again, and the saved ones only help if
exactly this function of the Moodle fails.

A login of another account and `log_out()` remove the cookies that a browser would send to this Moodle
(`moodle/cookie_file.py`), and nothing else in `Cookies.txt`. At the same name with or without `www.` only the cookies that
Moodle itself sets go, because another website can be there. If nobody knows whose the old login was, it counts as another
account. The order is: cookies, config, cookies once more. The first two are done in one `in_one_write()`, so they belong to the login that is in the file
at that moment, also if another program has just logged in. A run in another thread or program writes its cookies first and
then looks at the config on the disk. If its login is no longer there, it removes them. So whoever is last finds them, and
nobody has to wait. If the cookies can not be removed, the config stays as it was. If only the second removal fails, the log
says so, and another `log_out()` tries it again, also if nobody is logged in any more.

### 2.5 Platforms

Today: CLI and Qt GUI on Linux, Windows and macOS, and a Docker image. Long term: a server mode with a
web UI that students open on their phone (ticket T-036). This is a rule for every change now: **the core
runs headless, without a desktop, a terminal or a display, and behind a server.** No core code may
prompt, open a browser, assume a single local user at a keyboard, or block on interactive input; such
steps are events or callbacks that the front end handles.

### 2.6 Local library

After a sync the student's archive is indexed (course, section, module, kind, dates, text extracted
from PDFs, slides and HTML) so the GUI and agents can search and read it without going back to Moodle.
The MCP server's study tools ([mcp.md](mcp.md)) work on this index.
