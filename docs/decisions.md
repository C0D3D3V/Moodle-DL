# Decisions

Decisions that shape the code, newest first. Record a decision here when you choose between real
alternatives that a later contributor might otherwise revisit. One entry: the decision, the reason, and
what it rules out.

## 2026-12-28: yt-dlp gets the full paths of its programs

Moodle-DL looks for ffmpeg, ffprobe and a JavaScript runtime itself and gives yt-dlp full paths: the place in `yt_dlp_options`, then `PATH`, then the
package. Windows starts a program that is given only by its name from the current folder first, and that is usually the folder with the downloads. This
rules out an `ffmpeg.exe` beside `config.json` without an entry in `yt_dlp_options`, and the log names such a file. The same holds for the
other programs that yt-dlp knows (phantomjs, rtmpdump) and for `external_file_downloaders`: on Windows `main()` sets
`NoDefaultCurrentDirectoryInExePath`, but the programs of `external_file_downloaders` do not inherit it.
Programs that yt-dlp starts do. Python 3.11 ignores the variable when it searches a program of `external_file_downloaders`, and that stays so. The first ffmpeg in `PATH` wins, as before. No new option was added, because yt-dlp has one for each program.
As before, only deno is taken from `PATH` without being named. The quickjs of a package is offered beside it.

## 2026-12-28: A paused channel has a place of its own in config.json

The settings of a paused channel move from its key to `paused_notifications`. No sender has to check a flag, and an older version of Moodle-DL finds no
channel there and sends nothing. Moving is one write of the file. If a channel stands in both places, it is on. Saving keeps it paused. What was new during a pause counts as sent. This rules
out a flag inside of the channel.

## 2026-12-28: The GUI is designed before it is built, and the design book shows the real program

A designer and the implementer agree before each change ([gui-design.md](gui-design.md)). The design book is made by a script from the program, so it can not
show something that does not exist. This rules out drawn mock-ups as a reference after the build.

## 2026-12-28: 10 files are downloaded at the same time

The default of `max_parallel_downloads` was 5. A small file mostly waits for the answer of the server, so 10 at a time take
half as long at 50 ms latency. Large files are limited by the line and take the same time with 5 and with 10. A lower limit
for large files was built and taken out again, because it made nothing faster. A number that adapts itself was not faster than 10 either, and
it needs far more code.

## 2026-12-28: The requests of a run share connections, not sessions

A sync keeps its connections open between requests, but each web service call and each file has a session of its own.
A session also carries cookies and the check that no page logs a view. A shared one would send a cookie that a server
set for one file along with the next. A request whose kept connection turns out to be dead is sent once more on a
new one, without counting as a failed try, because every request of a sync only reads.

A server that mixes up its answers must not put the content of one file into another. Before a kept connection is
used again, everything that arrived in the meantime is read, and if there was something, the connection is closed. This
can not see an answer that arrives only after the next request was sent. So a file of Moodle that came over a kept
connection and has another size than Moodle lists is loaded once more on a new one, and files without a known size, links
and HEAD requests always use a new connection. What is left, if such a server sends one answer twice: two files of exactly
the same size, answers of the web service, and an error of another file, which costs a good file this run.

A connection is not used again after 4 seconds without a request, because many servers close it after 5.

## 2026-12-28: Notifications are short, in the language of the user, and have their words in one place

The subject names the courses and the count. A run sends one message about new files, with "and 12 more" at the end of a long list, and
the text of a post only if the post is the only news. Pictures, attachments and links of the post do not count as other news. Two options bring back
complete lists and texts. Discord and ntfy report problems too, but channels that were set up before stay as they were. The maintainer chose
the texts. This rules out own words in the formatter of a channel.

Texts outside the GUI use gettext and not the Qt catalogs, because the core must work without Qt. Runs of cron do not know the language of
the user, so the GUI and the wizard save the language they used in `config.json`. This is an exception to the rule that no run
writes `config.json` by itself: the GUI writes it at its start, but only if the language changed.

A message that Discord refuses is an error like in every other channel, so the changes stay pending. If a chat takes no more messages at the
moment, Moodle-DL waits as long as it is told, up to a minute each time and ten minutes in all, because complete lists need many messages.

Texts of Moodle are read up to 300,000 characters, also with the option for whole texts, and every pattern on them has to take linear time: a
long or odd text must not hold up a run.

The kind of a failure comes from the class, the status and the code of the exception (`failures.py`). So an HTTP status and a missing web
service are `ConnectionError` in both ways to call Moodle, and never a `RequestRejectedError`, which means that Moodle itself refused the call.

The text of a message is read from the saved file. Descriptions are saved as Markdown, and html2text does not mark which signs are its own. So a
marker, a link or an escape is only removed where it has the exact form that html2text writes, and everything unclear stays: asterisks around a
few letters are better than a formula that is wrong. This rules out general patterns for Markdown.

## 2026-12-28: Old entries keep the wrong id of their activity

An activity that Moodle does not list on the course page was stored with its instance id, which can also be the course module id of
another activity. New entries have the course module id. Old ones stay as they are, and never match a listed file by their number. The
section id tells which id an entry has: -1 means instance id, -3 course module id. A move by the address of the file is still found.

In the first sync after the update, texts and generated pages of these activities (an intro, the text of a page) are saved a second time, as
`Page intro_01.md`, and reported as new. Attachments are not downloaded again. Posts of forums are neither read nor saved again, because the forum looks
up its entries under both ids. After that, nothing is reported again. An old entry that nothing matches is not reported as deleted,
because Moodle most likely still has the file. So a real deletion of such a file is not reported either. A link that is only in a deleted
page of this kind is not saved again when another page has it: the file stays in the old folder.

The other option was to correct the entries as soon as Moodle names both ids. It would save these few copies, but it needs a translation of the
database, the notes and the skip entries for a rare case. If an older version ran in between, two entries of the same text got the same id, and each
change of the text doubled them. The maintainer decided against it. An older version after the update is very unlikely and gets no code.

## 2026-12-28: A normal sync compares each listed forum discussion with the archive

Moodle lists pinned discussions first, then starred ones, then the others by their last post or their start, if that is later.
So the time of the last saved post alone does not tell where the news end. A normal sync reads a discussion if it is newer than the
last saved post of the forum, or if its last post is newer than what the archive has of this discussion. The addresses of the
saved posts name the discussion, so the database needs no new table. Moodle before 3.7 does not send them, so Moodle-DL builds them.
Posts that were saved without one (up to version 2.3.11, and all of Moodle before 3.7) count for all discussions of their forum.

The list may end at the first discussion that is not kept on top, lacks nothing, and has its place in the list since before
the last saved post was saved. All below it was listed at that time too. The rest of its page is still compared, which costs
nothing. This covers scheduled discussions and posts that are written while a sync reads, without a rule for each. A forum with
ten or more discussions that are pinned, starred or still to start needs one more request per sync, because its first page
never shows the news.

Moodle also raises the time of a discussion for a post that the student can not see, such as a private reply. So
`remembered_answers` keeps for each discussion until when it was read and which posts it had. Without that, such a discussion
would be read in each sync. A preview writes the note too, so a post counts as known only if it is saved or noted as a pending file.

What is newer than the last saved post is read in each sync until a newer post is saved, because an edit or an answer that
becomes visible does not always change the list, and a preview may have seen it without saving it. Of older discussions only
posts that the archive lacks are taken, so that a renamed author gives no second copy.

Below the first old discussion, a broken one is skipped and tried again in the next sync, with up to four more requests each
time. Otherwise one below a pinned discussion would end each run. Forums of excluded sections are not asked for, because their
posts are never saved and would be new in each sync.

After the update, posts that a pinned discussion had hidden arrive by themselves if they are near the top.

Limits. All of these are found only on the pages that are read anyway, usually the first ten discussions, and otherwise by
`--full-sync`:

- what an older version missed, and a broken discussion that is repaired after ten newer ones were saved;
- a discussion that becomes visible or moves without a new time, for example after a change of the group;
- a post that was written during a run in which ten other discussions got newer posts;
- a scheduled discussion before Moodle 3.7, if that sorts the list only by the last post (not checked, there is no source here).

An edit that is made during a run can be missed for good if the run also saves a newer post, or for a teacher a scheduled
discussion. `--full-sync` finds it.

If the note is lost, or the archive is from an older version, some requests are made once more. If the clock of the computer was
far behind when the archive was made, each sync reads more pages and all discussions that are newer than that clock, until a new
post is saved.

Rejected: sorting the list otherwise (every order of Moodle begins with the pinned ones), only skipping pinned discussions (it
leaves the scheduled ones and the posts written during a run), and holding posts back by the `Date` of the answer (it lost
scheduled discussions).

## 2026-12-27: External programs run in a thread and in a folder of their own

A program of `external_file_downloaders` starts in a new folder inside the target folder. After success its content
moves to the target folder under free names, otherwise the folder is deleted. So Moodle-DL knows what the program
wrote, and nothing of the student is overwritten or deleted. This rules out comparing the target folder before and
after, because other downloads write there at the same time. The database stores the largest file. A part that can not
be moved stays in the folder of the program, and the link counts as downloaded, because a failure would cost the whole
recording in every run.

A program that shows no sign of life is reported again and again, but never ended. Moodle-DL can not tell a program that
hangs from one that works silently, so the user decides.

The program is started with `subprocess` in a thread, because the selector event loop that Windows needs for the
downloads can not start processes. The address comes from the course: it must start with http or https, is put into
the command after it was split, and Moodle-DL starts no shell. A user can still name a shell as the program, and the
user docs show how to do that safely. Batch files and cmd.exe are refused on Windows, because cmd.exe would read a part
of the address as a command, and Python can not quote for it. An address with the token is not given to a program,
because every user of the computer can see its arguments, and pages that need cookies would only give the login page.

A wrong entry fails the links of its host, and a wrong value of the whole option fails all links to web pages. This
rules out ignoring it with a log line, because the links would then be stored as downloaded.

## 2026-12-27: A file of Moodle in a text is a file, not a link

A file at a `pluginfile.php` address of the own site is downloaded with the token and saved next to its text, like the
Moodle app does for offline use. It is identified by its address on Moodle, so each course gets it once, and an
activity that lists it comes first. This is decided after the options, so an excluded section never costs a file that
another section shows. The options of the text decide, so there is no new option. Links to other pages of the own site
create nothing, because opening them can log a view and the text keeps the link. A file that Moodle does not have
(HTTP 404), or that is above `max_file_size`, is not stored and no notification mentions it, because old courses contain
many dead pictures. The cost is one small request per run, and the file arrives when it exists. The log and the GUI name
it as not available. If a file already arrived for a text and an activity lists it later, for example because an excluded
section is included again, it arrives a second time: the listed file has a size and a time and can be newer.

## 2026-12-27: An error message of Moodle is never saved as a file

Moodle sends most errors with the status 200, so the headers decide: Moodle names every file it sends, and it gives
errors a date no file has. Only a text in the exact form of a Moodle error counts as one, so a JSON file of a teacher
arrives unchanged. The same holds for a web page without a name, unless it has the size that Moodle lists or belongs to
an external file. If in doubt, the file is reported as failed and tried again, and nothing on disk is lost.

Only an error that Moodle checks before it looks at the file (token, account, maintenance) stops the requests for the
rest of the run, with one message, and only if the request had the token. A missing database connection can pass in
seconds, so each file is tried three times within ten seconds, and the run stops when three files in a row fail, each
started after the one before had failed. This does not depend on the number of parallel downloads. Stopping at once would cost
all other files of a run at a busy hour, and never stopping would send thousands of requests to a server in trouble.

The status 503 without an error of Moodle does not stop the run, because a cache or firewall can send it for single files in every run, and all files
behind them would never arrive. After three such failures in a row, each further file is asked for only once, until one arrives.

A link to a file of the site counts as saved if Moodle asks for a login or does not have the file, because a later run
would not change that. After any other error the link is a failure and is tried again. A web page
instead of the file counts as a login, although it can also come from a firewall, because otherwise each link to such a
page would fail in every run and lose its shortcut.

Error messages that older versions saved are found by one search of the archive and downloaded again. Only
telling the user would leave hundreds of files to repair by hand. The message stays as an old version, because
Moodle-DL deletes nothing by itself.

## 2026-12-27: A file that Moodle lists only once is noted until it is saved

Forums are asked only for posts that are newer than the last saved one, and calendars for later events. So a file that
fails, or that a stopped or killed run never tried, would be lost. Before the first download the database notes all
new files of forums and calendars, also the texts, and forgets each one in the transaction that saves it. The next run
adds what is left. Reading the whole forum again instead would cost many requests, in each run if one file never
arrives. If Moodle does not have a noted file, it is asked for again after a week. A file that fails for another reason is
reported in every run, like the files of all other activities. A note is only used for the site that is configured now,
because the token must not reach another one. The same holds for saved error messages of files that Moodle does not list.

## 2026-12-28: The user starts a full sync, nothing searches old archives by itself

Older versions missed files in forums and calendars, and a normal sync never looks at old posts and events again. One option,
`--full-sync`, reads all of it once more. An automatic search with tables of its own was built and rejected: it would
serve one job only, and the next forgotten kind of file would need another one. The full sync is the normal sync without the last timestamps, so
content that is skipped for the same reason is read without new code. Only recognising it in the archive can need a rule. The release notes say when to run it.

What it finds is reported like any new file. A saved post is recognised by its id, an attachment by its address, and both
keep their place, because a renamed author would otherwise bring a second copy of every post. Edited posts are normal changes with
an old version. Submissions and lessons are left out, because reading them again can log a view.

A broken discussion is skipped if Moodle still answers for the forum. If it does not, the run ends before anything is saved.
A normal sync reads the list only until it finds what it knows. So if the skipped one has new posts, no post of this forum
is saved that is as new or newer (with one exception, see below), and the next normal sync asks for all of them. If the
discussion stays broken, a normal sync ends at it when it is at the top of the list, and so the newer posts of its forum are
held back in every run. Below an old pinned discussion it is skipped, and the newer posts are saved.

A full sync can read for minutes, and somebody can write in a discussion that it has already read. So it also leaves out
posts that were written after Moodle sent the list of discussions: those that are newer than the `Date` of the first page and
than every discussion in the list. The next sync brings them. Being newer than the list is not enough as a rule, because a post can be
newer than its discussion for good, and then it would never arrive.

Posts that have the start time of their discussion as their time are always saved, also if another discussion was skipped,
because teachers see them before the start. The next normal sync still finds the new posts of the skipped one, if it is on the
first pages of the list.

Limits: two posts of the same second, a post written while Moodle builds the list, an answer without `Date` or with the wrong
time, and before Moodle 3.7 a new post that is edited during the run. A normal sync does not leave out such posts. It compares
each discussion with the archive, see "A normal sync compares each listed forum discussion with the archive".

## 2026-12-28: Events with the same time and name are separate files

Moodle-DL stores no id of an event, so an event and another one with the same time and name look like two versions of one
file. In every sync, an event with the same time of change and the same size of its page as a saved one is that one. The size alone can
differ, because the page contains a date in the language of the system. So of the others, events with the same time of change
are the same, but only if as many saved as listed ones are left. Otherwise one of them can be new, and a second copy is better
than a loss: if the pages have another size and an event came or went, all events of this name arrive once more.

If one saved and one listed event are left for a name, it was edited and gets an old version. If more are left, nothing tells
which one was edited. Then each listed one becomes a file of its own and nothing is replaced, because a wrong guess would mark
a valid text as old, and old versions are offered for deletion. The outdated text then stays next to the new one. If one
event was deleted and another one with its name was added, the text of the deleted one becomes the old version.

## 2026-12-27: CI tests macOS only on main

macOS jobs run for a few minutes but wait up to 17 minutes for a runner, and some never get one, which kept finished
pull requests from being merged. macOS stays tested, because it is supported and has code of its own (names,
shortcuts), and nobody develops on it. A fault that only macOS has is therefore found after the merge, not before
it, and no release is made without a green macOS run.

## 2026-12-27: A file has moved only if it is gone from its old place

A stored file explains at most one current file, and only if Moodle no longer lists it at its old path. The address on
Moodle decides first, because it stays when an activity changes its section or the section its name. Then the place
inside the activity decides. Without both, size and time must be equal, the name or the activity must be the same, and
exactly one file on each side may fit. A second download costs little, but a wrong match hides a new file for good.
Files that arrive together often have the same time, and the calls for forums and calendars list only what is new, so
similar size and time alone rule nothing in. Links are the exception: one that is already stored in the course is not
downloaded a second time for another description.

A move is stored right after the file moved on disk, and undone on disk if it can not be stored. If the file can not
be moved, for example because it is open on Windows, the task fails and the next run tries again. This rules out a
second copy next to a blocked one. If several database entries name one path, nothing tells whose file is there, so it
is neither moved nor renamed. An entry deleted on Moodle does not count when a later download took its path, because
downloads only take free paths. Two entries with the same address, such as one video in two links, keep the file where
it is.

Archives of older versions, where the move is missing in the database, are repaired when the file is found at its new
path with the size and time Moodle lists. For generated pages, such as quiz attempts, the time and the name decide,
because Moodle lists no size for them. If two files of one name moved to one folder, or the student changed the moved
file, it is downloaded again. Copies that older versions downloaded twice stay, because nothing is deleted unasked.

Links in saved pages are updated at the end of a run. `moves_with_outdated_links` keeps the moves that at least one page
lacks, and `documents_with_updated_links` up to which move a page is current. So an interrupted run or a page that is
open in another program gets its links later, and no link follows a move twice. This rules out a repair from the paths
alone, because a new file can be at the old path of a moved one. A page that is missing during the sync, for example on
a drive that is not connected, counts as removed and gets no links for the moves of that time.

## 2026-12-27: The GUI ends its background threads in one place

Qt aborts the process when a `QThread` is destroyed while it runs. So `AsyncWorker` keeps every running worker
referenced, and only `gui_main` waits for them after the window is closed: first for a normal end, then for
the cancelled coroutines, which delete their unfinished files. A thread in blocking code can still run then, and
the process ends with `os._exit`. This rules out waiting in pages and dialogs, `QThread.terminate`, which can stop
in the middle of a write to the database, and waiting without a limit for a Moodle that does not answer.

## 2026-12-27: Saved pages and descriptions keep the line ends of Moodle

A saved page is written as Moodle sends it, on every platform. A description is Markdown, whose line
breaks are `\n`, and only code blocks keep the line ends of Moodle. Windows does not get its own line
ends, because the conversion doubled the line ends Moodle already sends and gave different files for the
same course. Files that are already saved stay as they are, so an archive on Windows can hold both kinds.
This rules out text files without `newline=''` for content of Moodle.

## 2026-12-27: Saved pages lead to the downloaded files

Moodle's addresses in a saved page need the token, so they show nothing in a browser. At the end of every download
run, the addresses in all saved HTML and Markdown files that name a downloaded file of the Moodle site become
relative paths to it. Checking all saved texts each time also links files that arrive later and archives of
older versions, and repairs an interrupted run. This rules out linking while a page is written, when the final
names of its files are not known yet.

A page is parsed only if it names a file area with a downloaded file. 2000 pages of 20 KB cost 0.3 s if none does, and
about 8 s if all have to be parsed: when they are linked for the first time, in a run that moved a file, and in every
run if a linked page also has a dead address of the same file area. Book chapters are parsed in every run.

An address is replaced only when it is certain which local file it means: a wrong picture is worse than a dead
address, and the original address is lost afterwards. So files are matched by their address on Moodle, never by name,
and only files that are downloaded with the token count: those that Moodle lists for an activity and those embedded in a
text. If several database entries claim one path, or the entry is only a link, the address stays. Links to other sites and HTML files uploaded by teachers stay too.

Only addresses of links and pictures change, in place and without an `_old` copy. Text, permissions and modification
time stay, and write protected files are not touched. The file is replaced as a whole, so a hard link to it keeps
the old content, and other owners or extended permissions are lost.

## 2026-12-27: Files with the same name in one activity are told apart by their address on Moodle

The intro and the content of a page can both have an `image.png`. When stored and current files are compared, a file
with the same address on Moodle (without the site and the page revision) wins. Only without one, the path decides
as before, because a replaced file can get a new address. Existing archives download nothing again; only a picture
that an older version had mixed up with another one is fetched once.

## 2026-12-27: Logged errors create Sentry events, the log stream stays off

Most errors cost one file or module and are only logged, so a user with a `sentry_dsn` would miss them if
only aborted runs were reported. Events and the log lines attached to them are censored before they are sent.
sentry-sdk 3 can also send every log line as a separate stream that does not pass this censoring. It stays
off, which rules out a `level` for the logging integration.

## 2026-12-27: Python 3.11 is the minimum version

Python 3.8, 3.9 and 3.10 are end of life. The security fixes of urllib3 and aiohttp need at least 3.10, and
the newest yt-dlp already needs 3.11, so its next fix would not reach 3.10. A tool that talks to a student's
account and to foreign video sites must not run on known vulnerable versions, so the minimum rises to 3.11.
pip on an older Python keeps installing the last Moodle-DL release that supports it. When a dependency we
need drops a Python version and leaves vulnerabilities unfixed there, we drop that version too. This rules
out per version markers that keep old, vulnerable resolutions in `uv.lock`.

## 2026-12-27: Flag, then config.json, then default, for every front end

Parallelism, chunk size, TLS switches and verbosity can be given as a flag and saved in `config.json`.
A flag wins for that run, a saved value applies to every run including cron and Docker, and a switch can
be turned off with its `--no-...` form. Saving in the GUI never writes a flag of the session. An invalid
saved value is reported and replaced by the default, because an unattended run must go on. Renamed config
keys are moved in memory when the file is loaded and written with the next saved setting. This rules out
runs that rewrite `config.json` by themselves.

## 2026-12-27: A failing notification channel is reported and the run goes on

Each channel is called on its own. The changes count as sent as soon as one remote channel worked, so
working channels never repeat a message because another one is broken. If every configured remote channel
fails, the changes stay pending for the next run. The same holds inside a channel: it only counts as failed
if none of its webhooks or messages got through, and what was lost is reported. This rules out a retry per
channel until the database stores the state per channel.

## 2026-12-27: Archives with names cut by older versions stay as they are

On Linux a long name is now cut to the exact limit in bytes; older versions cut it 1 to 4 bytes later.
On Windows the limit now counts UTF-16 units instead of characters, so a long name with emoji is cut
earlier than before.
Existing files and folders are not renamed. Some content providers store the cut name in the database,
so the comparison with Moodle also accepts a stored name that gives the current name when it is cut
again. New files of a course, section, module, discussion or submission go into the existing folder if
there is one with the longer cut name. That rules out a database migration and a second folder with
almost the same name.

## 2026-12-27: What could not be read is not deleted

If Moodle refuses a call or leaves something out, only the files that would have been listed there are protected: they do
not count as deleted until Moodle sends them again. What was read is compared as usual, for example the attachments of
an assignment whose submission is refused. A lesson with missing pages replaces the stored one only if that one is
incomplete too or if a page that was read is newer; the previous version stays as an old copy. This rules out marking
files as deleted because of an error of the server. The limit: what Moodle refuses for good keeps its files, also when
they are gone.

## 2026-12-27: Submissions and lessons are read again only after a change

Their data is only reachable through web service functions that log a view. The options stay, off by default
and with the label, and Moodle is asked again only when it reports a change of the activity
(`core_course_check_updates`, which logs nothing). What the files need from the last answer is kept in
`moodle_state.db` and used instead of the call, so a skipped activity looks the same to the rest of the sync and
none of its files look deleted. Answers that no sync used for a year are removed; not earlier, because a teacher can
hide an activity until the next semester, and reading it again would log a view.
Moodle does not report that a hidden grade becomes visible, and not every change of a group submission by another
member. So a graded assignment and a group assignment are asked on every sync until the answer contains feedback.
These calls log no view, except the one that brings the feedback. Where Moodle can not say whether something
changed (before 3.2, or if the function is not allowed), the activity is not read again. This rules out reading them
on every sync.

Moodle 5.1 and later log `feedback_downloaded` when a feedback file is downloaded. There is no other way to the file,
so this belongs to `download_submissions`.

## 2026-12-27: Of a lesson, only the pages the student has reached are read

Reading a page logs a view, and a view of a page the student never opened is wrong. So only pages that Moodle
records as opened are read, and the others follow on the next sync after the student went on. The first page and the
page behind an answered question are not recorded; they arrive when they are answered or left. A cluster, its end and
the end of a branch are never read by default: Moodle shows another page instead, for a cluster a random question, and
logs a view of that one. If Moodle does not say which pages were
reached, no new page is read. `download_all_lesson_pages` (off by default) reads all pages of a started lesson. A
whole lesson that an older version saved is never replaced by a shorter one: it stays as it is, also without later
corrections, until all pages are reached or the option is on.

## 2026-12-27: On the Moodle site only files are requested, and an opened page is remembered first

An allow list of scripts that serve files decides which URLs of the Moodle site may be requested, with or
without cookies. A list of known view pages would miss others, for example the folder download or any
plugin. The HTTP clients enforce it for each redirect. For the opt in below, the database entry is written
before the page is opened, so a failed or interrupted download is not repeated by itself; the user removes
the entry to try again. This rules out saving Moodle pages as HTML and automatic retries of these downloads.

## 2026-12-27: Downloads that log a view are an explicit opt in

Kaltura and Helix media videos (and LTI tools until T-062) can only be downloaded through
`mod/<mod>/view.php`, which logs a view and can complete the activity. Switching them off would take
lecture recordings away from students who archive them today; allowing them silently breaks the read
only rule. So they become an option per content kind, off by default, labelled with what it does on
Moodle, and fetched once per module. The rule is general (AGENTS.md section 1) and holds for future
content kinds. It rules out any opt in for requests that write.

## 2026-10-23: What else to build, from the T-000 research

- **Rule violations and silent failures before features.** Requests that log a view on Moodle (cookie
  mods, links fetched with cookies) and settings that never reach the sync are fixed before M1 feature
  work (T-038, T-037).
- **Learning support is local first.** Deadlines, change reports, the calendar file and the reading
  order are built from data stored at the last sync and answered offline with an `as_of` time, not by
  live calls from MCP or the GUI. The Moodle calendar feed URL is treated as a credential.
- **"Won't do" is a coverage status.** Notifications (they repeat archived course events), personal
  messages (other people's data), competencies and blogs (rarely used, their view functions log) and
  plugins without mobile support are not downloaded unless users ask again. Plugin content through
  `tool_mobile_get_content` only with a per plugin allow list, because some handlers write.
- **Phones:** the synced folder path first, then a single user server with a web UI (T-036); no iOS
  app and no rewrite.

## 2026-12-27: Agents push ticket branches, pull requests are merged after the maintainer's ok

Implementing agents push only their ticket branch, never `main`. The orchestrator opens a pull request for
it, so that CI checks Windows and macOS before the code reaches `main`: the local gate runs on one platform
and did not see that `main` was red on the others. The orchestrator merges a pull request with a merge
commit, only after the maintainer's ok for that one. It may also comment on, edit and close issues and pull
requests: superseded Dependabot PRs, issues after the release that fixes them, and anything the maintainer
names; each comment says that an AI agent wrote it. Force pushes, tags, releases, workflows and settings
stay with the maintainer (AGENTS.md section 6, enforced by the maintainer's local `.claude/settings.json`,
which is not in the repository). This replaces the "no pushing" part of the entry from 2026-10-16.

## 2026-10-16: Local branch per ticket, merged into main, no pushing

Agents start every ticket on a branch from `main`, commit green steps with the ticket id and merge the
branch into `main` with `--no-ff` when the ticket is done. Everything stays local; the maintainer pushes.
This keeps each ticket separable from the start, while only one agent runs. When several agents run in
parallel, the same branches can become pull requests without changing how agents work.

## 2026-10-16: Agent workflow adopted from the sibling projects

- **Local plan.** `plan/` (status, execution plan, one file per ticket) and `log/devlog.md` are
  maintainer local and gitignored. Public progress lives in `ROADMAP.md`, `docs/coverage.md`,
  `docs/gaps.md` and `docs/roadmap.md`. GitHub issues stay the place where users report; tickets
  reference them.
- **Documentation in the repository.** The wiki moved to `docs/user/` and `docs/moodle-api/`, so code
  and docs change in the same commit and agents find everything locally. The outdated development
  environment page was replaced by `docs/development.md`.
- **Tests against a fake Moodle site** (a real local HTTP server) instead of mocking `requests` and
  `aiohttp`: the same scenario drives the core, the CLI in a subprocess and the GUI.

## 2026-10-16: Read only towards Moodle

Moodle-DL never calls web service functions that write or log views. This rules out features such as
automatic self enrolment (#236) or marking downloaded activities as viewed, unless the maintainer
decides otherwise for a specific, opt in case.

## 2026-10-16: Tooling ratchet

Ruff rule families are switched on one at a time with their cleanup, never all at once, so the gate
stays green. `import-linter` enforces the layers. `scripts/check_style.py` enforces the writing style
of prose. A type checker follows once the core's public surface is typed.
