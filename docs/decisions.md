# Decisions

Ways that look tempting and were rejected, and why. How something works and why belongs into the document of its topic ([README.md](README.md)),
and the reasons behind a ticket into the ticket. A new entry here is the exception: only what somebody would otherwise build again or undo, in at
most five sentences. In the long run this file goes away: when you touch the code of an entry, move what is still needed into its topic document.

## Downloads

### 10 files at the same time, of every size

A small file mostly waits for the answer of the server, so `max_parallel_downloads` is 10 by default. Large files are limited by the line and take
the same time with 5 and with 10, so a lower limit for them made nothing faster. A number that adapts itself was not faster than 10 either, and it
needs far more code.

### Requests share connections, not sessions

Each web service call and each file has a session of its own, because a shared session would send a cookie that a server set for one file along with
the next. A server that mixes up its answers must not put the content of one file into another. So HEAD requests, links and files without a known
size always use a new connection, because nothing else would show a mixed up answer. A file with another size than Moodle lists is loaded once more
on a new one.

### Few errors stop the downloads of a run

An error that Moodle checks before it looks at the file (token, account, maintenance) stops the requests for all other files. A missing database
connection can pass in seconds, so it does that only after three failures in a row. Stopping at once would cost all other files at a busy hour, and
never stopping would send thousands of requests to a server in trouble. A status 503 without an error of Moodle never stops the run, because a cache
or firewall can send it for single files in every run, and all files behind them would never arrive.

### An external program has a folder of its own and is never ended

A program of `external_file_downloaders` starts in a new folder, and its files move to the target folder afterwards. Comparing the target folder
before and after does not work, because other downloads write there at the same time. A program without a sign of life is reported again and again,
but Moodle-DL can not tell one that hangs from one that works silently, so the user decides. A wrong entry in the option fails its links, because
with a mere log line they would be stored as downloaded.

## Archive

### A file has moved only if it is gone from its old place

A second download costs little, but a wrong match hides a new file for good. So similar size and time alone are not enough: files that arrive
together often have the same time, and forums and calendars list only what is new. If several entries name one path, nothing tells whose file is
there, and it is neither moved nor renamed. Copies that older versions downloaded twice stay, because nothing is deleted unasked.

### Long names that older versions cut later stay as they are

Older versions cut long names a little later than today. Existing files and folders are not renamed. The comparison also accepts the longer name, and
new files go into the existing folder. This needs no migration of the database, and there is no second folder with almost the same name.

### Old entries keep the instance id of their activity

Entries of activities that are not on the course page can have the instance id instead of the course module id ([architecture.md](architecture.md)
section 1.3). Correcting them needs a translation of the database, the notes and the skip entries for a rare case, so the maintainer decided against
it. The price is that the first sync after the update saves the texts and pages of these activities a second time. An old entry that nothing matches
is not reported as deleted, because Moodle most likely still has the file.

### Events with the same time and name are separate files

Moodle-DL stores no id of an event. If nothing tells which of several events was edited, each one becomes a file of its own and nothing is replaced.
A second copy is better than a wrong guess, which would mark a valid text as old, and old versions are offered for deletion.

### A file of Moodle in a text is a file, not a link

A file of the own site that a text shows or links is saved next to it, like the Moodle app does for offline use. The options of the text decide, so it
has no option of its own. If Moodle does not have the file, or it is above `max_file_size`, no notification mentions it, because old courses contain
many dead pictures. If an activity lists the file later, it arrives a second time, because the listed one has a size and a time and can be newer.

### An address in a saved page changes only if its file is certain

A wrong picture is worse than a dead address, and the original address is lost afterwards. So files are matched by their address on Moodle, never by
their name. This happens at the end of a run and not while a page is written, because the final names of its files are not known before. The paths
alone can not repair links after a move, because a new file can be at the old path of a moved one.

## Forums

### A normal sync compares each listed discussion with the archive

Every order of the list begins with the pinned and starred discussions, so the time of the last saved post alone does not tell where the news end.
Skipping only the pinned ones was rejected, because it misses scheduled discussions and posts that are written during a run. Holding posts back by the
`Date` of the answer was rejected for a normal sync, because it lost scheduled discussions.

### The user starts a full sync, nothing searches old archives by itself

An automatic search for what older versions missed, with tables of its own, was built and rejected. It would serve one job only, and the next
forgotten kind of file would need another one. `--full-sync` is the normal sync without the last timestamps, so it needs almost no code of its own.
Submissions and lessons are left out, because reading them again can log a view.
