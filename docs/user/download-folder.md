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

**You want to go back to an older version of Moodle-DL?** Close Moodle-DL and install the older version: a file from the [list of all versions](https://github.com/C0D3D3V/Moodle-DL/releases), or with pip for
example `pip install "moodle-dl[gui]==2.3.13"`. It goes on with your list, also with what has arrived since the update. This works with every version since 1.7. You do not need the copy for it.

**Use the copy only if something is wrong with the list itself,** for example if the older version reports an error with the database. The copy does not know what has arrived since the update. So new files
are downloaded once more and lie beside the first ones, and changed files get one more old version.

1. Close Moodle-DL, and stop runs that start by themselves, for example with cron.
2. Open the folder with `moodle_state.db`. It is the folder of `config.json`, or the one that you chose with `misc_files_path`.
3. Make a new folder in it, for example `newer list`. Move **all** files whose names begin with `moodle_state.db` into it. Usually it is one. After a crash there can be a second one, and it must
   not stay behind.
4. Make a duplicate of the copy, and give the duplicate the name `moodle_state.db`. If there are several copies, take the one from the day of the update that you want to undo.
5. Install the older version and start it.

## Folders of sections

Each section of a course gets a folder. A subsection (Moodle 4.5 and later) gets one inside the folder of its section, for example `Week 1/Exercises`.
If you switch off **Create a folder for each section** (`create_directory_structure`) for a course, the files of all its sections are in one folder.

Older versions saved a subsection beside the sections, in a folder like `<span class="course-mod_subsection">Exercises</span>`. The next run moves its files to
the new place without downloading them again. Descriptions and pages are saved once more there, and the message of this run lists the old ones as deleted. They stay on your
disk in the old folder, and you can delete them there.

Saved forum posts stay in the old folder too, with their pictures and attachments. **They exist only there, and a deleted one does not come back.** So
keep the folders of the forums in it. New posts are saved in the new folder. In a course without folders for sections, everything stays where it is.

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
