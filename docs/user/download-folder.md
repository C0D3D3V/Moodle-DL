# Change the download folder

Unless otherwise configured, `moodle-dl` downloads all course files to the current working directory. This working directory can be changed with the command `cd path/in/which/you/want to change`.

The `--path PATH` option defines the storage location for the configuration, logs and downloaded files. This option can be appended to all `moodle-dl` commands.

There are also two settings which can be specified in the config.json `download_path` and `misc_files_path`.
    
- `download_path`: specifies the download path of the files on moodle itself
- `misc_files_path`:  specifies the path for metadata files of moodle-dl 

```
    "download_path": "C:\\PATH\\TO\\DOWNLOAD\\LOCATION",
    "misc_files_path": "C:\\PATH\\TO\\FILES_LIKE_moodle_state.db_and_Cookies.txt",
```

In `config.json`, write each backslash twice.

So you could use the `--path` option to specify in which folder the `config.json` is located and then specify within the `config.json` in which folder the files should be downloaded (`download_path`) and where the local database and other metadata should be stored (`misc_files_path`).

## The copy before an update

Moodle-DL remembers in the file `moodle_state.db` what it has already downloaded. Sometimes a new version has to change the structure of this file. Before that, it
saves a copy beside it, for example `moodle_state.before_update_to_2.4.0.db`: the list as it was before the update to Moodle-DL 2.4.0. If the name is already taken,
a number follows. The log names the copy.

- **Is all well after the update?** Then you can delete the copy. Moodle-DL never deletes it and does not need it.
- **It is private.** Like `moodle_state.db` itself, it can hold texts of your submissions and the feedback of your teachers. Do not give it to anybody.
- **Without room for the copy** nothing is updated, and the run ends with an error that names the reason. Your list stays as it is. Free up space, or allow Moodle-DL
  to write into the folder, then start it again.

**You want to go back to an older version of Moodle-DL?** You do not need the copy for it. The older version goes on with your list, also with what has arrived since the update. Close Moodle-DL first.

- **To 2.4.0 or newer:** take the file of this version from the [list of all versions](https://github.com/C0D3D3V/Moodle-DL/releases).
- **To 2.3.13,** the last version before 2.4.0: it has no window and no file to install. With [Python](https://www.python.org/) 3.9 to 3.13, run `pip install "moodle-dl==2.3.13"` in a terminal,
  then `moodle-dl --path` and your folder. If you had installed Moodle-DL with a file, remove that first, see [Install Moodle-DL](install.md).

### Go back to a copy of the list

Do this only if something is wrong with the list itself, for example if the older version reports an error with the database. The copy does not know what has arrived since. So new files
are downloaded once more and lie beside the first ones, and changed files get one more old version.

1. Close Moodle-DL, and stop runs that start by themselves, for example with cron.
2. Open the folder with `moodle_state.db`. It is the folder of `config.json`, or the one that you chose with `misc_files_path`. If your computer hides endings like `.db`, let it show them first.
3. Make a new folder in it, for example `newer list`. Move **all** files whose names begin with `moodle_state.db` into it. Usually it is one. After a crash there can be a second one, and it must
   not stay behind.
4. Make a duplicate of the copy, and give the duplicate the name `moodle_state.db`. If there are several copies, take the one from the day of the change that you want to undo.
5. Check that there is exactly one file `moodle_state.db` beside the copy again. Without it, Moodle-DL would download everything once more.
6. Start Moodle-DL, and turn the runs on again that you have stopped.

## Folders of sections

Each section of a course gets a folder. A subsection (Moodle 4.5 and later) gets one inside the folder of its section, for example `Week 1/Exercises`.
If you switch off **Create a folder for each section** (`create_directory_structure`) for a course, the files of all its sections are in one folder.

Older versions saved a subsection beside the sections, in a folder like `<span class="course-mod_subsection">Exercises</span>`. The next run moves its files to
the new place without downloading them again. Descriptions and pages are saved once more there, and the message of this run lists the old ones as deleted. They stay on your
disk in the old folder, and you can delete them there.

Saved forum posts stay in the old folder too, with their pictures and attachments. **They exist only there, and a deleted one does not come back.** So
keep the folders of the forums in it. New posts are saved in the new folder. In a course without folders for sections, everything stays where it is.

## Folders of activities

Assignments, books, databases, folders, forums, lessons, pages, quizzes, website packages and workshops have a folder with their name. If a teacher gives such an activity another name, the next run moves your
files to the folder with the new name, and nothing is downloaded again. Files that are named after their activity, like the description of a file or a link, get the new name too.
You get one message for each file, for example "moved, was in Essay".

- Files that you have changed move with your changes. If a file of yours already has the name in the new folder, it stays, and the one of Moodle-DL gets a number, like `sheet_01.pdf`.
  The same happens if another activity had the name until this run, or if it belonged to a file that you deleted and that Moodle still has, so that links
  in saved pages do not show the wrong file. The number goes away with the next new name or section, if the name is free then.
- Files that you have deleted do not come back, unless they changed on Moodle. A page counts as changed when it gets a new name. If you put a file back at its old place, the next run moves it.
- If the drive with your files is not connected, nothing is lost. The files move in the first run that finds them again.
- If none of your files can be found, a file that moved to another section or changed together with the name fails with the question whether the drive is connected. Connect it and start again. If the drive is
  missing for several runs, or if only one course is on it, files can arrive a second time in the empty place. Your old files stay on the drive. Files that are not in their folder when the drive is back are
  listed under [Missing files](gui.md#missing-files), and **Download again** brings them back.
- If you deleted all your files on purpose, open [Missing files](gui.md#missing-files), tick what you want back and press **Download again**.
- This also moves what you have switched off in the settings by now. Only the files of activities that are in a section that you left out now stay where they are.
- If you gave the folder the new name yourself, Moodle-DL does not know your files there. Give it the old name back, and the next run moves them.
- Your own files, older `_old` copies and the old folder stay where they are. You can move or delete them yourself.
- Forum posts stay in their section, as described above. If a forum gets a new name and moves to another section at once, its old posts go to a folder with the new name in the old section.
- If a file changed on Moodle at the same time, the new version and the `_old` copy of the one before are both in the new folder.

Older versions left the files in the folder with the old name. **The first run after the update moves them once**, also for names that changed long ago. If they saved a description
twice, in the old and in the new folder, the message lists the old one as deleted. It stays on your disk, and you can delete it there.

## Pages and pictures without internet

Saved pages and descriptions show the pictures and files that Moodle-DL downloaded, also without internet. Keep the
folder structure when you copy or move them, because a page finds its files relative to its own place. Pages from
older versions are changed with the next download, on the command line with the next run. A file that was not
downloaded keeps its address on the Moodle site.

Pictures and files inside a section summary or a description are saved next to it if `download_descriptions` or
`download_links_in_descriptions` is `true`. Those inside pages and forum posts are always saved with them. A file that
several texts of a course show is saved once. If an older version saved only a link or an error message under this
name, it is kept as an old version, usually with the ending `_old`. You can delete these files with `moodle-dl --delete-old-files`.

## Error messages instead of files

If Moodle sends an error message instead of a file, Moodle-DL reports the file as failed, keeps an older version you
already have, and tries again in the next run. If Moodle refuses all files, for example during maintenance or because
your token is no longer valid, the run asks for no more files, and you get one message for all of them. The same holds
if Moodle can not reach its database for about half a minute. Other errors never stop the run. If more than five files
fail with the same error, one message stands for all of them, and the log names each file.

Older versions saved such a message under the name of the file, for example a `script.pdf` that does not open and
contains a text like `{"error":"Cannot read file ..."}`. The next run finds these files and downloads the real ones. The
message is kept as an old version, usually with the ending `_old`. If you already replaced the message with the file
yourself, your file stays. If Moodle does not have the file of an old forum post any more, it is asked for again once a week.

In a question and answer forum, Moodle shows you the answers of others only some time after your own answer, usually 30 minutes. The
next run after that downloads them. Older versions could save a text like "This post is currently hidden" instead. When the
answer arrives, this text is kept as its old version, usually with the ending `_old`.

Sometimes Moodle can not send one discussion of a forum, because something in its database is broken. Only this discussion is skipped then, and the log names
it with a warning. Later runs ask for it again: each run for 7 days, then once a day. When Moodle sends it again, the next run brings the missing posts,
also if many newer ones arrived before. If only some posts are damaged, the others are saved. If such a discussion stays away, tell the people who run your Moodle.
If you can not see the discussion for a while, for example because you are in another group, its posts arrive after you can see it again.

A file that fails for a lasting reason, for example because its content is gone from the server, is reported in every run,
also a dead link or a broken attachment in an old forum post.
