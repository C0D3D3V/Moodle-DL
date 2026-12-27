# Change the download folder

Unless otherwise configured, `moodle-dl` downloads all course files to the current working directory. This working directory can be changed with the command `cd path/in/which/you/want to change`.

The `--path PATH` option defines the storage location for the configuration, logs and downloaded files. This option can be appended to all `moodle-dl` commands.

There are also two settings which can be specified in the config.json `download_path` and `misc_files_path`.
    
- `download_path`: specifies the download path of the files on moodle itself
- `misc_files_path`:  specifies the path for metadata files of moodle-dl 

```
    "download_path": "C:\PATH\TO\DOWNLOAD\LOCATION",
    "misc_files_path": "C:\PATH\TO\FILES_LIKE_moodle_state.db_and_Cookies.txt",
```

So you could use the `--path` option to specify in which folder the `config.json` is located and then specify within the `config.json` in which folder the files should be downloaded (`download_path`) and where the local database and other metadata should be stored (`misc_files_path`).

## Pages and pictures without internet

Saved pages and descriptions show the pictures and files that Moodle-DL downloaded, also without internet. Keep the
folder structure when you copy or move them, because a page finds its files relative to its own place. Pages from
older versions are changed with the next download, on the command line with the next run. A file that was not
downloaded keeps its address on the Moodle site.

Pictures and files inside a section summary or a description are saved next to it if `download_descriptions` or
`download_links_in_descriptions` is `true`. Those inside pages and forum posts are always saved with them. A file that
several texts of a course show is saved once. If an older version saved only a link or an error message under this
name, it is kept as an old version, usually with the ending `_old`. You can delete these files with `moodle-dl --delete-old-files`.

## Files of old forum posts

Versions up to 2.3.13 did not download pictures inside forum posts, and never tried again when an attachment failed. If
`download_forums` is on, the first run after the update reads every old discussion once and downloads what is missing.
This takes one request per discussion, so it can take some minutes for forums with thousands of them. If you
stop the run, the next one continues where it was. In the GUI this happens during the scan, and only closing the window
stops it. These files are not reported as new. Files you deleted yourself do not
come back, and saved texts stay as they are.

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

A file that fails for a lasting reason, for example because its content is gone from the server, is reported in every run,
also a dead link or a broken attachment in an old forum post.
