# Testing

```sh
uv run python scripts/ci.py                     # all gates
uv run pytest -q                                # all tests
uv run pytest -q -p no:pytest-qt -m "not gui"   # core and CLI without the GUI extra, in one process
QT_QPA_PLATFORM=offscreen MOODLE_DL_UI_SHOTS=/tmp/shots uv run pytest tests/gui -q
```

## 1. Kinds of tests

| Kind | Where | Proves |
|---|---|---|
| Unit | `tests/core/test_path_tools.py`, `tests/core/test_moodle_service.py` | file name sanitising and truncation, course filters, URL splitting |
| Sync against the fake site | `tests/core/test_sync.py` | `fetch_state` finds new files, downloads land in course and section folders, a second sync downloads nothing, the sync calls only read only functions |
| Sync into an older archive | `tests/core/test_existing_archive.py` | long names that an older version cut a few bytes later: nothing is moved, duplicated or downloaded again, and new files join the old ones in their folder |
| Older databases | `tests/core/test_database_schema.py`, `tests/core/test_new_database.py` | databases of the versions 0 to 5 (`tests/fixtures/databases/`) and every half made one of an older release keep all entries, also if the program ends after any statement, on a full disk, with two programs at once and with a 2.3.13 in between; what does not fit its version or is too new stays byte for byte. A new version adds the database of the version before as a fixture |
| Copies of the database | `tests/core/test_database_copy.py` | a database with entries gets one copy before an update, with its rights, also after a killed run and with two programs at once; without a copy nothing is updated; an invented next version gets its copy by itself |
| Names of files | `tests/core/test_file_names.py` | every kind of activity with special and long names, with the option for simple names off, on and switched on later: files, entries, skipped files and downloads are those in `tests/fixtures/file_names.json`. If a change makes this test red, the archives of all users change |
| Saved pages offline | `tests/core/test_local_links.py` | pages, descriptions and book chapters lead to the downloaded files, also after a change, a move or a late download, and never to a wrong one; files with the same name stay apart |
| Embedded files | `tests/core/test_embedded_files.py` | files shown or linked in labels, section summaries, pages and forum posts arrive once, also in an older archive; the token goes only to files of the site |
| Errors instead of files | `tests/core/test_error_answers.py` | an error of Moodle never becomes a file and arrives as a file later, real JSON and HTML files stay unchanged, one message when Moodle refuses all files, a passing error costs no file, error texts in older archives are replaced, also after a run that was killed |
| Moved files | `tests/core/test_moved_files.py` | a file that moved on Moodle moves once on disk, similar files are told apart, nothing of the student is overwritten, archives of older versions are repaired |
| Excluded sections | `tests/core/test_excluded_sections.py`, `tests/core/test_renames_in_excluded_sections.py` | no request for details of an activity in them, for each type and also in a full sync; what is saved stays without a message if a section is excluded or an activity moves into it, and nothing comes twice afterwards, also if it leaves the course page and comes back; a file that failed follows its forum into another section; a renamed activity moves its files once, when it is wanted again; an excluded exam costs no needless entry |
| Renamed activities | `tests/core/test_renamed_activities.py`, `tests/core/test_histories_of_renames.py` | every kind of activity takes its files, texts and old posts along once, without a download, also after a killed run and in older archives; random histories of renames, moves, changes and stops lose, overwrite and repeat nothing |
| Moves that wait | `tests/core/test_waiting_moves.py` | files that can not be reached, a file of the student and a killed run: nothing is guessed, and everything moves when it is back |
| Links after moves | `tests/core/test_links_after_moves.py` | if an activity moves to the place of another one, links in saved pages never lead to the wrong file, also if a file is deleted or a run is killed |
| Subsections | `tests/core/test_subsections.py` | a subsection has its folder inside that of its section, an older archive moves without a download or a second copy, a damaged course page moves, repeats and deletes nothing, and an excluded section stays out |
| Files of forums and calendars | `tests/core/test_pending_files.py` | a file, post or event that failed, was stopped or was killed arrives in the next run, without reading a forum again |
| New forum posts | `tests/core/test_new_forum_posts.py` | a normal sync finds each new post once below pinned, starred and scheduled discussions, also what an older version missed; without news it asks for no more than the first page; also with Moodle before 3.7 and damaged answers |
| Skipped discussions | `tests/core/test_skipped_discussions.py` | a discussion that Moodle does not send costs only itself, and its posts arrive once after the repair, also in random histories, after a kill, after a preview, as another user, if the student can not see it for a while, and if its old or new forum is not read; a damaged post costs only itself; which errors end the run; how many requests it costs |
| Hidden answers | `tests/core/test_hidden_answers.py` | answers in question and answer forums arrive with their files when Moodle shows them, in older archives with a full sync; a normal sync does not search those; a student who never answers costs no requests for discussions; a page or discussion that Moodle refuses costs no other post and is not asked for for ever; saved placeholders become old versions |
| Improving saved pages | `tests/core/test_improving_pages.py` | the texts of all releases are recognised, also with the line ends of Windows; only they are replaced; no sync notices it; edited, protected, locked and missing pages and a killed run cost no page |
| Full sync | `tests/core/test_full_sync.py` | what an older version missed in forums and calendars arrives, new names give no second copy, deleted files stay away, a broken discussion holds no new post back; events with the same name stay apart, also in normal syncs; forums of Moodle before 3.7 |
| Events in another time zone | `tests/core/test_event_time_zones.py` | an event has the time of the Moodle on every computer, also after a failed call; another time zone or language brings no second copy, old version or message; in an archive of an older version nothing is taken for an event of another hour as long as the time zone stays; edited and new events still arrive |
| Pages of events | `tests/core/test_event_pages.py` | words and dates in both languages, also without a locale, whole days and the change of the clock; another language loads and reports nothing; the size of an entry is the one of older versions |
| Missing files | `tests/core/test_missing_files.py`, `tests/gui/test_missing_files_dialog.py` | with each option or a section switched off, exactly those files are offered that a sync still brings; what is no entry of the database is refused; the window does not claim that nothing is missing, and its list stays visible with a large font |
| Skipping files | `tests/core/test_always_skip.py`, `tests/core/test_skipping.py` | a skipped file is found again, older entries without a type, nothing is skipped that could not be noted |
| Deleting old versions | `tests/core/test_old_files.py`, `tests/core/test_path_identity.py`, `tests/gui/test_old_files_dialog.py` | a file that a current entry names is never offered or deleted, however its path is spelled |
| Files of database entries | `tests/core/test_stored_paths.py` | which file on disk belongs to an entry, and that a file is left alone when nothing can tell |
| Addresses of Moodle files | `tests/core/test_pluginfile.py`, `tests/core/test_html_addresses.py`, `tests/core/test_address_replacer.py` | all addresses of one file are recognised; only addresses in tags and Markdown links change, never text or code |
| The command after a sync | `tests/core/test_post_sync_command.py`, `test_history_guide.py` | a command that fails, hangs, floods or is stopped never fails a sync, no secret reaches it, and the script of the guide runs with real git |
| External programs | `tests/core/test_external_program.py` | the address stays one argument, the files end up in the target folder and overwrite nothing, a program always ends with its children |
| Tools for videos | `tests/core/test_bundled_tools.py` | which ffmpeg and which JavaScript runtime wins, that none comes from the current folder, and that yt-dlp really uses them |
| Running from a package | `tests/core/test_packaged_program.py` | other programs get no libraries of the package, the path of an AppImage |
| Updates | `tests/core/test_updates.py`, `tests/gui/test_updates.py` | an update for videos from an index on this computer is tried in a second process and used by the next start; a wrong checksum, a wheel that does not load, a guard that does not hold, a full disk or a stop change nothing; a client of yt-dlp that avoids the guard is refused; an update that is damaged or fails at the start falls back to the included part; a restart leaves exactly one new window; when the window asks which website, when it shows a hint and what the restart does |
| Folder of the window | `tests/core/test_folder_choice.py`, `tests/gui/test_desktop_window.py` | what happens with each kind of chosen folder, nothing on the disk before "Continue", a lost folder is never created again, nothing of the first folder after switching |
| One window for each folder | `tests/gui/test_one_window.py` | a second double click, also a fast one, calls the open window; a crash or a window that hangs; no run is held up |
| Hint about ffmpeg | `tests/gui/test_ffmpeg_hint.py` | when it is shown, and that a wrong place can be forgotten without losing other options |
| No console | `tests/cli/test_without_console.py`, `tests/gui/test_start_error.py` | a run without `sys.stdout` works and logs to its file, a failed start is logged and shown without secrets |
| Shared connections | `tests/core/test_http_connections.py`, `tests/core/test_shared_connections.py` | a sync opens at most one connection for each slot and host, a dead kept connection costs no request, tokens and cookies stay with their site, all connections are closed after an error, a stop and two syncs at once |
| Read only page requests | `tests/core/test_page_guard.py`, `tests/core/test_view_logging.py` | no request of a sync opens a Moodle page that logs a view, also not through a redirect; the opt in opens a page once |
| Refused calls | `tests/core/test_refused_calls.py` | maintenance, a closed function or a server error at a single call for a quiz or a workshop deletes nothing; what a teacher hides counts as deleted |
| Quiz attempts | `tests/core/test_quiz_attempts.py` | files of answers arrive once; an open attempt is never read, and what an older version saved of it stays until it is finished; an unknown state deletes nothing |
| Saved pages without a server | `tests/core/test_offline_page.py` | when a page is opened, only pictures, sounds and videos are loaded, whatever a teacher or Moodle put into it, and never a page of the Moodle; what else another server would show becomes a link, after the drawing if it was in one; long hostile texts cost little time |
| Review of a quiz | `tests/core/test_quiz_review.py` | all pictures, feedback and dragged answers are there offline; what the teacher hides is not, also not the grade that Moodle sends anyway; a page is replaced if the teacher shows more later, and stays with its pictures if the teacher shows less; an older archive gets only the pictures |
| Feedback of a lesson | `tests/core/test_lesson_feedback.py` | answers and feedback of all attempts; nothing of the report for teachers that the lesson does not show |
| Functions of the site | `tests/core/test_offered_functions.py` | a function that the site does not offer is named once in the log, a missing type of activity is normal |
| Unusable numbers | `tests/core/test_unusable_numbers.py` | a file whose size or time is null, a text or far too big is downloaded once and costs no other file |
| List of quizzes | `tests/core/test_quiz_list.py` | a course with an exam is asked only if a quiz is new, changed or gone and in a full sync, all others in every sync; introductions still arrive; a refused list deletes nothing |
| Rules of blocked quizzes | `tests/core/test_quiz_rules.py` | how many entries "access prevented" each kind of blocked quiz costs, per change, per opening date and per failed question; with the option for open attempts off not one more; a course is read only if no rule can log |
| Submissions and lessons | `tests/core/test_remembered_answers.py` | they are read again only after a change that Moodle reports; new feedback, grades and pages arrive, also after a failed or interrupted sync; an activity that can not be read keeps its files |
| Behaviour of libraries | `tests/core/test_library_compatibility.py` | what an upgrade can silently change: cookies sent per host and path, content of Sentry reports, nothing of Sentry in other requests, a video through yt-dlp, no import that yt-dlp has deprecated |
| The cookie file | `tests/core/test_cookie_file.py` | odd lines are repaired or skipped, a file that can not be read costs no normal download, values are censored |
| The same in every way | `tests/contract/` | the core, the command line and the window save the same login in one write and list the same courses and sections with the same calls, and none of them shows a secret; a sync brings the same files, entries, messages and calls; missing files, outdated copies and skipped files are treated the same |
| One run at a time | `tests/core/test_file_lock.py`, `tests/core/test_run_lock.py`, `tests/cli/test_running_lock.py`, `tests/gui/test_run_lock.py` | a second run on the command line ends at once, a killed one blocks nobody, the window waits and never saves a file twice, a drive without locks |
| Stopping a run | `tests/core/test_core_sync.py`, `tests/cli/test_ctrl_c.py` | a stop before the start, in the scan, while Moodle does not answer (also to the check of the login), between the phases and in the download, and Ctrl+C: nothing is lost, nobody gets a message about it, the next run brings the rest; runs in two threads do not disturb each other |
| Skipping a running download | `tests/core/test_skipping_a_running_download.py` | Skip and Cancel all while a server is silent or slow, before the next try, in yt-dlp and in the queue; nothing unfinished counts as downloaded |
| Functions of the core | `tests/core/test_core_session.py` | a wrong argument is named before anything happens, a session notices a new login |
| CLI end to end | `tests/cli/test_cli.py` | the real entry point in a subprocess: `--version`, `--help`, usage errors (exit 2), missing config hint, sync and idempotence, `--without-downloading-files` |
| Settings from the GUI in a CLI run | `tests/gui/test_settings_reach_cli.py` | what the settings, notifications and download pages save applies to a `moodle-dl` subprocess, with a fake Telegram and Discord endpoint |
| Notifications of a CLI run | `tests/cli/test_notifications.py` | a dead or incomplete channel never stops the run or the other channels, no bot token or webhook in the log |
| Silent mail and XMPP servers | `tests/core/test_silent_notification_servers.py` | a server that never answers, or only in small pieces, ends its own channel, and the others are sent; the longer limit after the content of a mail |
| Texts of the notifications | `tests/core/test_notification_messages.py` | every kind of message in every channel in English and German, hostile names, the limits of the channels with hundreds of files, short and complete lists and texts, pictures of a mail are attached |
| Texts of posts and pages in notifications | `tests/core/test_readable_text.py`, `tests/core/test_notification_of_a_sync.py` | formulas, code, names and addresses arrive unchanged, markup does not, long and odd texts cost no time, a real sync finds author, subject and text |
| Language and kinds of failures | `tests/core/test_language.py`, `tests/core/test_failures.py`, `tests/tools/test_core_translations.py` | the language of runs without a desktop, failures are told apart without their text, no text without a translation |
| Redirects to another server | `tests/core/test_login_guard.py` | token, password, autologin key and cookies are sent to no other host or port and not from https to http, with each status and each client; no server of a video and no program learns the token; the message names only the host |
| Servers without encryption that the user allows | `tests/core/test_unencrypted_servers.py`, `tests/gui/test_unencrypted_servers.py` | only exactly the named host and port gets the token, only for listed files; no redirect, cookie, activity or web service call goes there; a broken value allows nothing; the window offers it only where it helps and asks first |
| A Moodle that has moved | `tests/core/test_moved_moodle.py` | after a login at the new address the same user is no other account if there is evidence |
| The Moodle behind an address | `tests/core/test_site_check.py` | any copied page, `www.` and redirects lead to it with few requests, nothing goes over http before the user agrees except one question for the public settings, each failure has its kind |
| Login and logout on this computer | `tests/core/test_login.py` | a token is tested before it is saved, nothing of another account stays, exactly the cookies go that a browser would send to the Moodle, also those that a run writes at the same moment, a failed logout leaves the login |
| Questions before a login | `tests/gui/test_login_decisions.py`, `tests/cli/test_web_login_on_the_command_line.py` | http and another address: nothing secret is sent before the decision, Enter never agrees, no question without a terminal |
| Login on a web page | `tests/core/test_web_login.py`, `tests/gui/test_login_page.py` | which page is opened next, an answer that is cut anywhere, foreign or used twice is never saved, nothing secret in the log |
| The same with a real browser | `tests/gui/test_web_login_in_the_browser.py` | the web view of Qt logs in to the pages of `tests/fake_web_login.py`, in a process of its own (`log_in_on_a_web_page.py`), because Chromium ends its whole process if it can not start |
| Login with the normal browser | `tests/gui/test_login_in_normal_browser.py` | the steps for each type of login, every error with its text and focus, the pasted link is saved once, not logged and gone from the clipboard, German steps and buttons fit at 800 x 600 with both font sizes; no test opens the browser of the system (`tests/gui/conftest.py`) |
| Start of the built-in browser | `tests/gui/test_browser_check.py` | the second process that tries it: it fails, hangs, is stopped or can not start, and its answer is remembered |
| Program icon | `tests/gui/test_app_icon.py` | the window has the icon in all sizes, the PNG files belong to the drawings |
| No fixed waits | `tests/tools/test_no_fixed_waits.py` | no test sleeps to give something enough time (see "Waiting" below) |
| The packages | `packaging/smoke_test.py`, `tests/tools/test_packaging.py` | the finished package, without Python and ffmpeg in the PATH: the window opens and answers, or the log of the test says where it hangs, the built-in browser shows a login page over https, an unsigned certificate is refused, a sync over https brings a file and a joined lecture; an update and the removal on Windows leave the files of the user and change nothing while Moodle-DL runs; the window gets an update for videos, both programs use it, and with a damaged one they use the included part; a file without a known licence stops the build; a foreign file with a wrong checksum is refused |
| The quality gate | `tests/tools/test_ci.py` | gates run at the same time, a red gate names itself and shows its output, a crash after the last test is red, an interrupted run leaves no process behind |
| Background threads of the GUI | `tests/gui/test_workers.py` | a thread runs to its end without its window, and closing the window while Moodle answers slowly is no crash; a finished worker is deleted at once |
| Paused channels | `tests/core/test_paused_channels.py`, `tests/gui/test_notifications_page.py` | a paused channel keeps its settings and gets nothing, also not from a run on the command line; what the wizard asks; damaged settings |
| Errors of a login | `tests/core/test_login_errors.py` | an error of a mail or chat server says what happened and never what the server answered, because the answer can hold the password |
| Writing config.json | `tests/core/test_config_file.py` | after a failed write at any point, the file and the program have the old options and nothing is left over; the file keeps its rights, its group and a link to it; copies of damaged files are private, and there is one for each content; changes that belong together are written once |
| Options of config.json | `tests/core/test_config_schema.py`, `tests/core/test_config_kinds.py`, `tests/tools/test_config_reference.py` | every key that the code reads or the window saves is in the schema, the defaults and the results for odd values stay, files of older versions lose nothing, former names are named in the log without their value, warnings stand at their options, the example in the guide is valid |
| Two programs with one config.json | `tests/core/test_config_of_two_programs.py`, `tests/gui/test_two_programs.py` | a logout, a login, a withdrawn permission and every other change of another program survive the next save, also of each page that was open meanwhile; no save of three programs or of threads gets lost; a file that was damaged meanwhile stays as it is, and only a login, a logout or a second try of the user replaces it, without old permissions; a file that is missing for a moment brings nothing old back; a channel never joins two logins; a killed program, a drive without locks and a write protected folder stop no save |
| What is off after a damaged config.json | `tests/core/test_switched_off.py`, `tests/gui/test_switched_off.py`, `tests/cli/test_damaged_config.py` | the note names exactly what had an effect, also a single course and a server, survives a restart and a second damaged file, shrinks when something is on again, and switches nothing on; broken values in it do no harm; each page shows it until it is hidden, a run without a window says it once; a logout by another program leads to the login |
| Saves that fail | `tests/gui/test_failed_saves.py` | always skip and its undo with a damaged file, a held lock and a refused write: the reason is named and read out once, rows, ticks and focus stay, and the second try replaces a damaged file |
| Info icon | `tests/gui/test_info.py` | keyboard, Escape in a dialog, what a screen reader hears |
| Look of the GUI | `tests/gui/test_theme.py` | colours reach the contrast of WCAG 2.2 AA in the light, dark and high contrast theme, computed for the colours of the theme and read from enlarged pictures of buttons, controls, lists, messages and pages; the focus of every kind of control can be seen; only `gui/theme.py` has colours, icons and fonts follow the system |
| Pages after an action | `tests/gui/test_after_actions.py` | after a failed scan, test or save, a pause and a save: no page scrolls sideways, also with a long error, and the message is in sight, in German at 800 x 600 with both font sizes; a long explanation can be read to its end with Page Down, whatever the font (`tests/gui/test_page_scroll.py` too) |
| Icons beside texts | `tests/gui/test_forms.py` | the icon of a heading stands beside its first line, the info icon grows with the font |
| Accessibility of the GUI | `tests/gui/test_accessibility.py` | every control has a name, the keyboard reaches every control in a fixed order, the keys of long lists, click targets are at least 24 x 24, German texts are not cut off at 800 x 600, also with a large font |
| Unsaved changes | `tests/gui/test_unsaved_changes.py` | leaving a page or a channel, closing, a restart and the log out ask exactly once, each answer does what it says, a failed save closes nothing, and nobody is asked without a change |
| Stopping a scan in the window | `tests/gui/test_stop_a_scan.py` | the page does not wait for a Moodle that does not answer, a late result changes nothing, a double click stops nothing, coming back starts no scan unless something was saved |
| Pages that follow a message | `tests/gui/test_page_scroll.py` | a message stays in sight while the layout changes, until the user scrolls, the focus moves or it is closed |
| Cleaning old pages in the window | `tests/gui/test_full_scan_dialog.py` | nothing changes without the tick; cleaning needs no scan and no login; a stop finishes the page in work and starts no scan; another run, a count that fails and a window that closes are no problem |
| Questions on a low screen | `tests/gui/test_confirm.py` | a long text scrolls, also with the keyboard, the buttons stay in sight, the safe answer stays the default; a question that fits does not scroll |
| A scan that fails | `tests/gui/test_failed_scan.py` | the advice and the main button for each kind of error |
| Counts and advice | `tests/gui/test_counts_and_advice.py` | moved files count like in the download, the list has the order of the page Courses, the advice after failed files fits their reasons |
| Download page | `tests/gui/test_download_page.py` | what a tick does, which buttons each state offers, the final state of every file stays until the next scan |
| No course is ticked | `tests/gui/test_no_chosen_course.py` | a choice without a course can be saved, both pages say what it means, courses that Moodle does not list are counted, and the files stay |
| Courses that are left out | `tests/core/test_left_out_courses.py`, `tests/gui/test_left_out_courses.py` | a course that Moodle refuses or does not show costs only itself and deletes nothing, one gone course does not take the other public ones with it, a fault of the server at one course is only told after a day and three runs, a server that fails gets few more requests, it is told once until it works again, also over a restart and between the window and the command line; a course in both lists is loaded once |
| Chosen courses | `tests/core/test_chosen_courses.py` | a save keeps the choice for courses that Moodle does not list at the moment |
| Settings of a course on the command line | `tests/cli/test_config_wizard.py` | Enter keeps every saved setting, an error of Moodle costs only the question it belongs to |
| Options of a course | `tests/gui/test_course_options_dialog.py` | saving changes only what the user changed |
| Design guide | `tests/gui/test_design_guide.py` | the components that docs/gui-design.md names exist and each one of the program is named, the words and their German are those of the catalog, each page has its section, and the guide stays short enough to be read in one go |
| Pictures of the GUI | `tests/gui/test_gui_pictures.py` | the scripts for the user guide, the design guide and single pages work, a single page brings only its own pictures, every state is in the list, README and guide use their addresses with an alternative text, and no picture lies in `docs/` |
| GUI | `tests/gui/test_main_window.py` | `MainWindow` on the offscreen platform: locked navigation without config, password login against the fake site saves the token and lists courses, scan and download from the Download page |

The gate runs the tests in several processes at once, and gates of other worktrees may run at the same
time. A test therefore shares nothing with others: servers listen on port 0 (the system picks a free port), files
live in `tmp_path`, `httpserver` is a web server of its own for each test (pytest-httpserver itself shares one), no test depends on the order, and time limits have a wide margin. The neighbours of a test
change with every run, so state that leaks from one test to the next can stay hidden. CI works the same way, with one
worker per core. Only after a push of `main` two more jobs run the tests without GUI and those with GUI in one process each, to find such leaks. Do the
same with `uv run pytest -p no:pytest-qt -m "not gui"`, and with `QT_QPA_PLATFORM=offscreen uv run pytest -m gui` for those
with GUI. pytest-xdist does not notice a worker that crashes after its last test, for example in Qt; the plugin
`tests/worker_exits.py`, which the gate and CI load, turns such a run red. If you start workers yourself, load it too.

`tests/conftest.py` keeps the tests fast in two ways: test servers stop at once, and databases in the test process do
not wait for the disk. Programs that a test starts, like `moodle-dl` itself, use the database as always. To find slow
tests, add `--durations=25`.

Known bugs are `xfail(strict=True)` tests that name their ticket. They turn red when the bug is fixed, so
the fixer removes the marker.

### Waiting

A test waits for an event that really happens, never for a fixed time. A fixed time is too short on a busy computer and
wasted on a fast one. A time limit only ends a test that hangs, so it has a wide margin (`LIMIT_SECONDS`, `WAIT_MS`).
If a test replaces `asyncio.sleep` by a wait of 0 to repeat requests at once, switch off what repeats itself until the end, like
`DownloadService.log_download_status`: without its pause it keeps the processor busy.

```python
# A thread or another program: an event that it sets, a file that it writes, any condition
assert has_started.wait(LIMIT_SECONDS)
wait_until(path.exists)  # tests/waiting.py

# asyncio
await wait_until_async(lambda: server.requests)  # tests/waiting.py
await wait_to_be_cancelled()  # a server that never answers

# Qt
qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)
let_qt_finish()  # tests/gui/helpers.py: the layout is done, and all signals that wait have arrived
```

- **Something must not happen:** let a later event prove it, one that can only come after it. For example, the connection
  of a process ends when the process ends, and `let_qt_finish()` also delivers a result that should be ignored.
- **The program itself waits long:** replace its clock or its limit, as `test_external_program.py` does.
- **Something must be fast:** compare the work for two sizes (`tests/run_time.py`), never seconds.

`tests/tools/test_no_fixed_waits.py` refuses `time.sleep()`, `asyncio.sleep()` and `qtbot.wait()` in tests. If there is
really no event, write the reason in the same line: `time.sleep(0.01)  # fixed wait: no event tells it`. Programs that a
test starts from a string are not checked; they may sleep until the test ends them.

## 2. The fake Moodle site

`tests/fake_moodle.py` is a real HTTP server (pytest-httpserver) that speaks the web service protocol:

- `login/token.php`: username and password -> token and private token, or Moodle's error JSON;
- `webservice/rest/server.php`: dispatches on `wsfunction` to an answer in `FakeMoodle.ws` (a value or a
  function of the request form), records every call in `FakeMoodle.calls`, rejects a wrong token and
  answers unknown functions with Moodle's `invalidrecord` error, all with HTTP 200 like Moodle;
- `webservice/pluginfile.php/...`: serves registered files when the token is right and records each
  download in `FakeMoodle.downloads`. `FakeMoodle.file_errors` answers with an error instead, see `file_error()`;
- `web_login` (`tests/fake_web_login.py`) has the pages of a login in a browser, with the settings of a Moodle that nobody has changed;
- `enable_web_login()` adds the autologin and web pages for a browser session (`FakeMoodle.pages`).
  `report_change()` lets `core_course_check_updates` report a change of an activity.
  `FakeMoodle.requests` records every request, `requests_that_log_a_view` those that log a view in Moodle.

Every mod listing call answers "no instances" by default, so a scenario only describes what it tests:

```python
def test_something(configured, fake_moodle, workdir):
    config, opts = configured  # config.json pointing at the fake site
    url = fake_moodle.add_file('42/mod_resource/content/1/slides.pdf', b'%PDF...')
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [resource_module(...)])])
    fake_moodle.ws['mod_forum_get_forums_by_courses'] = [...]  # override any function
```

Fixtures (`tests/conftest.py`): `fake_moodle`, `workdir` (a fresh `--path`), `configured` (loaded
`ConfigHelper` and opts), and the helpers `make_opts()` and `write_config()`.

Each test fails if the program asks for or saves a key of `config.json` that `config_schema.py` lacks, also a key of a course or a channel
(`tests/known_config_keys.py`). A test that needs invented keys compares them with the fixture `unknown_config_keys` and clears it. Not seen are keys
inside an object that is given to `set_property()`, and programs that a test starts as a process of their own.

### Adding a scenario from a real site

1. Run `moodle-dl --log-responses` against the site and pick the responses you need. Prefer the local
   instance (section 6): its data is invented and everyone can record it again.
2. Anonymise them: names, emails, user ids, course names, hostnames, tokens, file names that identify a
   person ([AGENTS.md](../AGENTS.md) section 2).
3. Put them into the test (small) or under `tests/fixtures/<scenario>/<wsfunction>.json` (large) and
   load them into `fake_moodle.ws`.

The test servers keep connections open like a real web server (`tests/keep_alive.py`) and answer each connection in a
thread of its own, so handlers can run at the same time. `tests/fixtures/self_signed_localhost.pem` is the certificate of
servers with https, valid for `127.0.0.1`. A handler that must know the connection of a
request takes `request.environ['werkzeug.socket']`, never `REMOTE_PORT`: a new connection can get the port of a closed one.

Address test servers as `127.0.0.1`. On Windows each connection of requests or urllib to `localhost` takes about
two seconds, because `::1` is tried first. Use `localhost` only for a second site that must not share cookies with
the first one: cookies know hosts, but not ports.

## 3. What every content provider needs

- the happy path: the expected files, names and folders on disk;
- the second run downloads nothing (no `_old` copies, no "modified" files);
- hostile input: missing fields, `null`, empty lists, a Moodle error object instead of the list, an
  exception for one instance (the others still download);
- the version guard: an older `site_version` that lacks the function does not call it;
- the read only rule: `test_sync_only_calls_read_only_web_service_functions` with the provider's
  scenario.

## 4. GUI tests

Use `qtbot` from pytest-qt. Create the window through the `window` fixture. Every GUI test has its own
`QSettings` file, home folder and folder for locks (`tests/gui/isolation.py`); GUI code opens the settings only with `open_gui_settings()`. In the test,
interact with real widgets (`qtbot.mouseClick`, `setText`), wait for workers with `qtbot.waitUntil`,
and assert on widgets, `config.json` and files. Call `shot(main_window, '<name>')` for each state; with
`MOODLE_DL_UI_SHOTS=<dir>` the PNGs are written there, and CI uploads them.

A test checks what the user notices: in sight, readable, usable, nothing cut off. It never compares exact sizes, places or pixels, because each system has
other fonts and smooths letters in another way. A long text may need more room than the page has: use `is_in_sight(text, below=button)` and
`can_be_read_with_the_keyboard()` of `layout_checks.py`. A rough limit with a clear reason is fine. A new pair of colours belongs into `TEXT_PAIRS` or
`CONTROL_PAIRS` of `gui/theme.py`. Whether a control really uses readable colours in each state is checked with `drawn_contrast()` in `test_theme.py`. It enlarges
the picture, so that letters of every font are areas in the colour that the program has chosen.

## 5. Contract tests

`tests/contract/` checks what must be the same in the core, on the command line and in the window. A test takes the fixture `way` and runs
once for each; `ways.py` says how each does the work (the window with the marker `gui`). Compare what the user gets: files, `config.json`,
messages and the calls that Moodle received.

## 6. A real Moodle

The fake site proves that the code does what we believe Moodle answers. Whether Moodle answers that way shows
only a real one: `tools/moodle_instance.py` starts it locally, seeded with every standard activity
([../tools/moodle-instance/README.md](../tools/moodle-instance/README.md)). It is not part of `scripts/ci.py`. Use it

- before you write a scenario, to record what Moodle really sends;
- before a content provider is done: sync, compare with the course page, sync again, in every version;
- to check that a sync logs no view.

The `moodle-check` skill in `.claude/skills/` has the steps.

## 7. Planned

- **Real Moodle oracle** (nightly): the local instance in CI with the supported LTS and latest versions,
  and a sync of the seeded courses whose download tree is compared with a
  golden listing. This is what "verified" in [coverage.md](coverage.md) will mean for a content kind.
- **Hostile response fuzzing**: every provider fed with mutated responses must not raise.
