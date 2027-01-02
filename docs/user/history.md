# Run a command after the download

Moodle-DL can start a command of yours after each run that brought something new. So you can keep a history of your files with git, back them up with restic,
or start a script of your own. By default there is no command.

Write it into `config.json`, with the full path of your script:

```json
"post_sync_command": "sh \"/home/me/Moodle/save-history.sh\""
```

- **When:** after each run that brought new, changed, moved or deleted files, in the window, on the command line and with cron, after the notifications. Not if
  nothing changed, and not with `--without-downloading-files`.
- **Where:** in your download folder. A path that is not complete starts there too.
- **No shell** runs the command, so `&&`, `>`, `~` and `$HOME` do nothing. Write them into a script. Put quotes around a path with spaces, in `config.json` as `\"`.
- **On Windows** write each backslash twice: `"\"C:\\Tools\\my backup.bat\""`. A PowerShell script needs
  `"powershell -NoProfile -ExecutionPolicy Bypass -File \"C:\\Tools\\backup.ps1\""`.
- **Other runs wait** for the command. After one hour it is ended, and so is all it has started. If the first backup needs longer, start it once yourself. What
  the command leaves running in the background is ended with it.
- **It can not ask you anything,** for example for a password. It must work without an answer.

Only enter a command that you know: it may do all that you may do. So nobody else should be able to change your `config.json`, also in Docker or in a shared folder.
After [a damaged `config.json`](configuration.md#if-configjson-cannot-be-read) was replaced, the command is off, and the copy of the damaged file still has it.

## If the command fails

Your files are saved all the same, and the run counts as successful (exit code 0). The log has the last lines of the output, and with `--verbose` all of it up to
2000 lines. The window shows the reason, and a channel with [`send_error_msg`](configuration.md) gets a message without the output.

The command runs again after the next download, but the list of changes that it gets then has only what is new since. So a backup should look at the
whole folder and not only at the list. If no channel could be reached, a change can also come twice.

In the window, **Stop command** ends it. Closing the window and Ctrl+C end it too.

## The list of changes

The command gets the changes as JSON on its standard input. A command that does not need them can ignore them.

```json
{
  "version": 1,
  "folder": "/home/me/Moodle",
  "changes": [
    {"state": "new", "course": {"id": 101, "name": "Algebra"}, "path": "/home/me/Moodle/Algebra/Week 1/sheet.pdf"},
    {"state": "changed", "course": {"id": 101, "name": "Algebra"}, "path": "/home/me/Moodle/Algebra/slides.pdf",
     "old_copy": "/home/me/Moodle/Algebra/slides_old.pdf"},
    {"state": "moved", "course": {"id": 101, "name": "Algebra"}, "path": "/home/me/Moodle/Algebra/Week 2/b.pdf",
     "old_path": "/home/me/Moodle/Algebra/Week 1/b.pdf"},
    {"state": "deleted", "course": {"id": 101, "name": "Algebra"}, "path": "/home/me/Moodle/Algebra/c.pdf"}
  ]
}
```

- `deleted` means that the file is gone from Moodle. Your copy usually stays. A renamed file is `moved`.
- `old_copy` and `old_path` are missing if there is none.
- New fields can come at any time. `version` only grows if a field changes its meaning or goes.
- The names come from Moodle and can have any characters. In a shell, always put them in quotes, and never run them as code.

## A history with git

With git you can get back every version of a file. You need about twice the space, plus each new version of a file, because PDF files can hardly be compressed.
Deleted files stay in the history too.

1. Save this script as `save-history.sh` in your download folder:

   ```sh
   #!/bin/sh
   set -e
   {
     # Files that lie directly in the folder belong to Moodle-DL. Only the folders of the courses count.
     echo '/*'
     echo '!/*/'
     printf '%s\n' 'config.json*' 'Cookies.txt' 'moodle_state*' 'MoodleDL.log*' 'responses.log' 'running.lock' '.moodle-dl-*/' '*.part'
     printf '%s\n' '*.mp4' '*.mkv' '*.webm' '*.mov' '*.mp3' '*.m4a'
     # Files above 50 MB
     find . -name .git -prune -o -type f -size +50000k -print | sed -e 's/[][*?\\]/\\&/g' -e 's/^\.//'
   } > "$(git rev-parse --git-path info/exclude)"
   git add --all
   git diff --cached --quiet || git commit --quiet -m "Moodle $(date '+%Y-%m-%d %H:%M')"
   ```

2. Open a terminal in your download folder and run these commands once. The last one saves what you have:

   ```sh
   git init
   git config user.name Moodle-DL
   git config user.email moodle-dl@localhost
   git config core.autocrlf false
   sh save-history.sh
   ```

3. Write the command into `config.json` as above. On Windows, [Git for Windows](https://git-scm.com/download/win) has the shell for it:
   `"\"C:\\Program Files\\Git\\bin\\sh.exe\" \"C:\\Users\\me\\Moodle\\save-history.sh\""`

To see the versions of a file and to get an old one back:

```sh
git log -- "Algebra/slides.pdf"
git show COMMIT:"Algebra/slides.pdf" > "old slides.pdf"
```

Good to know:

- The script leaves out your login, the database, cookies and logs, and also videos and files above 50 MB. A file of a course with such a name, for example
  `config.json`, is left out too. A file that was in the history before stays in it when it grows above 50 MB.
- **Do not upload the history to a public place.** The files belong to your teachers.
- The `_old` copies cost nothing in the history. If you do not need them any more, `moodle-dl --delete-old-files` deletes them.
- If a course has a git repository of its own, its files are not saved.
- If git was ended in the middle and then says `index.lock: File exists`, make sure that no git runs, and delete `.git/index.lock`.
- In Docker, the folder belongs to another user, and git refuses it. Add `-e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/files` after
  `docker run`. Git has to be in the container, and the path of the script is `/files/save-history.sh`.

## A backup with restic

`restic backup` works the same way: a script with `restic -r /path/of/the/backup --password-file /path/of/the/password backup .` saves the whole folder encrypted, and
`restic forget` removes old versions by rules. This backup also holds `config.json` with your login, so keep its password safe.
