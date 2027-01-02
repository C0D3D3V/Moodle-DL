# Read everything again: the full sync

A normal run asks Moodle only for new forum posts and calendar events. That is fast, but it never looks at old ones again. A full
sync reads all forums and calendars again and downloads what your archive lacks:

```sh
moodle-dl --path ~/moodle --full-sync
```

In [the GUI](gui.md), press "Full scan..." at the top of the Download page. The GUI explains it and asks before it starts. It counts for this
one scan, and you see what it found before anything is downloaded. If you start the GUI with `--full-sync`, only the first scan is a
full one. The GUI repeats a full scan by itself in one case: it found files, and you change the settings before you download them.

## When to use it

- **Once after an update.** Older versions missed files. Up to 2.3.13, pictures inside forum posts were not downloaded, an
  attachment that failed was never tried again, and calendar events that a teacher added for an earlier date were
  not found. If a teacher pinned an old discussion, or you starred one, newer discussions below it were missed. A normal run now fetches
  them if they are near the top of the forum, a full sync finds all. In question and answer
  forums, answers that became visible after your own one were missed too, and only a full sync finds those. The release notes say when a full sync is worth it.
- When you think that something from a forum or a calendar is missing.

Do not use it for every run. It takes one request per discussion, so it can take some minutes for forums with thousands of
them, and the server of your university has to answer them all.

## What happens

- `download_forums` and `download_calendars` still decide what is read. All other options and filters apply too.
- What it finds is reported in your notifications like any new file. In a large old archive that can be hundreds at once.
- Files you deleted from the disk do not come back, unless they changed on Moodle. A saved post keeps its name and folder, also if the author or the discussion has
  another name now.
- If an old post or event was edited since, you get the new text. The old one stays next to it, usually with the ending `_old`.
- A discussion that Moodle can not send is skipped with a warning in the log, as in a normal run. The next runs ask for it again
  ([more](download-folder.md)).
- The name and the page of an event have the time of your Moodle, on every computer and in Docker. The page names the time zone. If your Moodle does
  not tell its time zone, the time of the computer counts.
- Saved events keep their names, also if they have the time of another time zone. If such an event is edited later, its file keeps the name with the
  old time, and the page shows the time of your Moodle. Events that version 2.3.13 or older saved in another time zone than that of your Moodle arrive
  one more time, but only once, and your notifications name them. This happens above all in Docker, where the time was UTC. Later edits go to the copy, and the first file keeps the old text.
- If you stop the run while it reads, the next full sync starts again from the beginning. Once the downloads have started, a
  normal run fetches the rest.
- Submissions and lessons are not read again, because Moodle could log a view that your teacher sees. They are still read after a
  change, as in every run.
- The introductions of all quizzes are read again. If a course has an exam that needs the Safe Exam Browser, teachers then see
  ["access prevented"](cookies.md#exams-with-the-safe-exam-browser) with your name in the log.

## Clean old quizzes and lessons

Up to version 2.3.13, each saved page of a quiz or a lesson took its look from the Ruhr University Bochum and from two public services. Such a page still loads scripts, styles
and fonts from there each time you open it. These servers do not get your name or your answers from Moodle-DL, but they see your internet address and when you open a
page, and a script can also read the page it is in. Pages of newer versions do not do that.

Moodle-DL changes your saved pages only if you ask for it:

```sh
moodle-dl --path ~/moodle --clean-quizzes-and-lessons
```

It needs no Moodle, no login and only seconds. Together with `--full-sync`, the sync comes first, and if it fails, nothing is cleaned. In the GUI, **Full scan...** counts the
old pages and offers to clean them, with the scan or without it. After **Log out**, only the command line can do it, because the GUI then shows the login.
The cleaning never starts [a command after the download](history.md). With both options, that command runs after the sync and before the cleaning, so a backup gets
the cleaned pages with the next run that brings something new.

- Only the beginning and the end of a page are replaced, which were the same in all pages. Your answers and everything else of the page stay exactly as they are, and so do the
  time and the rights of the file. Only the look changes. This can not be undone.
- Old copies and pages that are deleted on Moodle are cleaned too. No later run downloads a cleaned page again or reports it.
- A page whose beginning or end you have changed stays as it is. A page that is write protected or open in another program stays too, and the next try takes it. The log
  has the names.
- A cleaned page still shows the pictures, sounds and videos that a teacher added [from other websites](configuration.md#saved-pages-of-quizzes-and-lessons), and small
  signs from your Moodle, like the flag of a question. Embedded websites and files, for example a YouTube video or a PDF, become links at its end.
- Formulas stay as source text, as in the pages of newer versions.

With `--without-downloading-files`, the missing files are only marked as known, and no later run downloads them.
