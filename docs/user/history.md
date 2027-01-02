# Run a command after the download

Moodle-DL can start a command of yours after each run that brought something new. So you can keep a history of your files with git, back them up with restic,
or start a script of your own. By default there is no command.

Write it into `config.json`, with the full path of your script:

```json
"post_sync_command": "sh \"/home/me/Moodle/save-history.sh\""
```

- **When:** after each run that brought new, changed, moved or deleted files, in the window, on the command line and with cron, after all notifications. Not if
  nothing changed, and not with `--without-downloading-files`. [Cleaning old quizzes and lessons](full-sync.md#clean-old-quizzes-and-lessons) does not start it either.
- **Where:** in your download folder. A path that is not complete starts there too, but a name alone needs `./` before it, for example `./backup.sh`.
- **No shell** runs the command, so `&&`, `>`, `~` and `$HOME` do nothing. Write them into a script. Put quotes around a path with spaces, in `config.json` as `\"`.
- **On Windows** write each backslash twice: `"\"C:\\Tools\\my backup.bat\""`. A PowerShell script needs
  `"powershell -NoProfile -ExecutionPolicy Bypass -File \"C:\\Tools\\backup.ps1\""`.
- **Other runs wait** for the command. After one hour it is ended. If the first backup needs longer, start it once yourself. What the command
  leaves running in the background is ended with it, unless it has detached itself (for example with `setsid`).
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
   [ -f save-history.sh ] || { echo 'Run save-history.sh in the folder in which it lies.' >&2; exit 1; }
   history=moodle-history/.git
   # Your own settings of git do not count here.
   unset XDG_CONFIG_HOME GIT_CONFIG_GLOBAL
   export HOME="$PWD/$history" GIT_CONFIG_NOSYSTEM=1
   git init --quiet --template= moodle-history
   mkdir -p $history/info
   echo '* -text -filter -ident !working-tree-encoding' > $history/info/attributes
   result=0
   # Folders with a git repository of their own, files above 50 MB, and videos
   find . ! -name . -name .git -prune -print -o -type f \( -size +50000k -o -iname '*.mp4' -o -iname '*.mkv' -o -iname '*.webm' \
     -o -iname '*.mov' -o -iname '*.mp3' -o -iname '*.m4a' \) -print > $history/found || result=$?
   {
     # Only files in folders count. Those directly in the download folder belong to Moodle-DL.
     echo '/*'
     echo '!/*/'
     printf '%s\n' 'config.json*' 'Cookies.txt' 'moodle_state*' 'MoodleDL.log*' 'responses.log' 'running.lock' '.moodle-dl-*/' '*.part'
     sed -e 's/[][*?\\]/\\&/g' -e 's/^\.//' -e 's/\/\.git$/\//' $history/found
   } > $history/info/exclude
   export GIT_DIR=$history GIT_WORK_TREE=.
   git config user.name Moodle-DL
   git config user.email moodle-dl@localhost
   git config core.autocrlf false
   git config core.longpaths true
   git config core.quotepath false
   # Unlike `git add --all`, this list does not leave out what a .gitignore names.
   git ls-files -z --others --modified --exclude-from=$history/info/exclude > $history/changed
   [ ! -s $history/changed ] ||
     GIT_LITERAL_PATHSPECS=1 git add --force --ignore-errors --pathspec-from-file=$history/changed --pathspec-file-nul || result=$?
   git diff --cached --quiet || git commit --quiet -m "Moodle $(date '+%Y-%m-%d %H:%M')"
   [ $result = 0 ] || echo 'Not all files could be saved, see above.' >&2
   exit $result
   ```

2. Write the command into `config.json` as above. On Windows, [Git for Windows](https://git-scm.com/download/win) has the shell for it:
   `"\"C:\\Program Files\\Git\\bin\\sh.exe\" \"C:\\Users\\me\\Moodle\\save-history.sh\""`

The next run that brings something new saves all files that you have. To do it at once, run `sh save-history.sh` in your download folder, on Windows in Git Bash.

The history is in the new folder `moodle-history`. There you see the versions of a file, and get an old one back:

```sh
cd moodle-history
git log --follow --name-status -- "Algebra/Week 2/slides.pdf"
git checkout COMMIT -- "Algebra/Week 1/slides.pdf"
```

Below each version stands the path that the file had then, after an `R` the old and the new one. Use the last path of the version that you want for `git checkout`,
because Moodle-DL moves files when their activity is renamed. A version with `D` only deleted the file, so take the one before.
If a file was moved and changed at the same time, the list can end there. `git log --name-status` shows all files, also the old name.

The old version is then in `moodle-history`, under the path that it had. Your download folder stays as it is.

Good to know:

- A git repository that you already have in the download folder, or above it, stays as it is. Add `moodle-history/` to its `.gitignore`.
- Your own settings of git do not count for the script, and no `.gitignore` either. It needs git 2.26 or newer.
- The script saves all folders in the download folder, also your own. To leave one out, add a line such as `echo '/My notes/'` below `echo '!/*/'`.
  If it was saved before, also run `git rm -r --cached --quiet "My notes"` in `moodle-history`. What is saved already stays in the history.
- It leaves out your login, the database, cookies and logs, and also videos and files above 50 MB. A file of a course with such a name, for example
  `config.json`, is left out too. A file that was in the history before stays in it when it grows above 50 MB.
- **Do not upload the history to a public place.** The files belong to your teachers.
- The `_old` copies cost nothing in the history. If you do not need them any more, `moodle-dl --delete-old-files` deletes them.
- If a folder has a git repository of its own, new files in it are not saved. Of a symbolic link, only the link is saved.
- If a file or folder can not be read, all others are saved, and the command counts as failed.
- If git was ended in the middle and then says `index.lock: File exists`, make sure that no git runs, and delete `moodle-history/.git/index.lock`.
- In Docker, the path of the script is `/files/save-history.sh`. The image has git. The history then belongs to the user of the container. If git outside
  says "dubious ownership", enter the command that it names.
- On Windows, the script runs in our automatic tests, but nobody has tried these steps by hand yet. The same goes for macOS, for Docker and for the backup with restic.

## A backup with restic

`restic backup` works the same way: a script with `restic -r /path/of/the/backup --password-file /path/of/the/password backup .` saves the whole folder encrypted, and
`restic forget` removes old versions by rules. This backup also holds `config.json` with your login, so keep its password safe.
