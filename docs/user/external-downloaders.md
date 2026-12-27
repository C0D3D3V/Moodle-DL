# Use external programs for external links

You can choose a program that downloads the links to a certain host, for example recordings of BigBlueButton. Add an
entry to `config.json`:

```json
"external_file_downloaders": {
    "bbb.rub.de": "bbb-dl --add-webcam %U",
    "bbb-cluster.di.unito.it": "curl -L -O --globoff %U"
}
```

The key is the host that answers the link, after all redirects. `%U` stands for the address of the link as it is in
the course. The program must be installed. It is used only if `download_linked_files` is `true` and the link leads to
a web page. Moodle-DL downloads a linked file, such as a PDF, itself.

## The command

- The command is split at spaces. Put quotes around a path or an argument with spaces.
- No shell runs it, so pipes, `&&`, variables and `~` do not work. If you need them, write a script and use it as the
  program.
- The address is always one argument, also if it contains spaces or quotes.
- Use the full path of the program if Moodle-DL does not find it, and always if you start Moodle-DL inside a folder with
  downloaded files.
- On Windows, batch files (`.bat`, `.cmd`) and `cmd.exe` are refused, because they can run a part of an address as a
  command.
  In `config.json` write each backslash twice: `"C:\\Tools\\bbb-dl.exe %U"`.
- The program gets neither the Moodle token nor your cookies. Pages of Moodle that need one of them are not given to
  it.

### Never put `%U` into program code

The address comes from the course, so anyone who can edit the course chooses its text. If `%U` is a part of the code
after `sh -c`, `bash -c`, `python -c`, `cmd /c` or `powershell -Command`, a link can run any command on your computer.

```json
"wrong.example.org": "sh -c 'curl %U | tee page.html'",
"right.example.org": "sh -c 'curl \"$1\" | tee page.html' sh %U"
```

In the right example the address is an argument of its own, and the code uses it only as `"$1"` in quotes. The same
applies to a script of your own.

## The files

The program starts in an empty temporary folder. When it has ended, all files in that folder move to the folder of the
link in your course. A file or folder that is already there is never overwritten, the new one gets a number. If your
command names an output folder of its own, the files stay there. Moodle-DL then warns that it found no file, but the
link counts as downloaded.

Moodle-DL remembers only the largest file. If the activity moves to another section, only this file moves with it, and
if the link changes, only this file is renamed to `_old`.

The download ends with the program. What it started in the background is stopped on Linux and macOS, so a script has
to wait for the programs it starts.

A link that was downloaded is not given to the program again in the next run.

## Errors

If the program is missing or ends with an exit status other than 0, the link is reported as failed, its unfinished
files and its shortcut are deleted, and the next run tries again. The same happens to all links of a host whose entry
in `config.json` is wrong. The log then contains the last lines of its output. With `--verbose`
it contains the whole output. The program can not ask questions, because it has no terminal.

A run ends only after its programs have ended. If a program writes no output and changes nothing in its folder for ten
minutes, a warning in the log names it, and again every ten minutes.

If you skip the download in the GUI or stop Moodle-DL with Ctrl+C, the program is stopped too. If Moodle-DL is ended in
another way, for example because its terminal window is closed, the program can go on, and its temporary folder
`.moodle-dl-...` stays in the folder of the link. You can delete it when the program has ended.

`max_parallel_yt_dlp` limits how many programs run at the same time.
