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
- Use the full path of the program if Moodle-DL does not find it. On Windows it does not look for a name without a path
  in the folder in which you start Moodle-DL. With Python 3.11 it still does, and that folder comes first.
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
"right.example.org": "sh -c 'curl --globoff \"$1\" | tee page.html' sh %U"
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

If a part of the result can not be moved, for example because another program has it open, it stays in the temporary
folder, and a warning in the log names it. The link counts as downloaded, so this part is the only copy. Move it to
another place yourself. The name of the temporary folder starts with a dot, so file managers on Linux and macOS hide it:
press Ctrl+H on most Linux desktops, or Cmd+Shift+. in the Finder.

A link that leads to a folder outside the temporary folder, or to nothing there, is removed, and a warning in the log names it. Links to files stay.

A character in a file name that is no valid Unicode is replaced, because Moodle-DL could not remember the file.

## Errors

If the program is missing or ends with an exit status other than 0, the link is reported as failed, its unfinished
files and its shortcut are deleted, and the next run tries again. The log then contains the last lines the program has
written. With `--verbose` it contains the whole output. The program can not ask questions, because it has no terminal.

If the entry of a host in `config.json` is wrong, all links to web pages of this host fail. If the whole option has the
wrong type, all links to web pages fail. Correct the option, and the next run tries them again.

## A program that hangs

Moodle-DL never ends a program because it takes long. If a program writes no output and changes nothing in its temporary
folder for ten minutes, a warning in the log names it and the number of its process, and again every ten minutes. This
does not have to be a fault: a program with an output folder of its own can work without a sign.

The run waits until the program has ended, and later runs, for example from a timer, stop with "A downloader is already
running" until then. So check the program:

- Does its output file grow? Look into its temporary folder or its own output folder twice, a minute apart.
- Does it use the processor or the network? Look for the number from the warning in the system monitor, in the Activity
  Monitor of macOS, or on Windows in the tab "Details" of the Task Manager, column "PID".

If neither is the case, it probably hangs. End it with the number from the warning, here 1234:

- Linux and macOS: open a terminal and type `kill 1234`. If the program still runs, type `kill -9 1234`.
- Windows: open the Command Prompt and type `taskkill /PID 1234 /T /F`. Or right click the process in the tab "Details"
  of the Task Manager and choose "End process tree". "End task" alone can leave parts of the program running.

The link is then reported as failed, and the next run tries it again.

If you skip the download in the GUI or stop Moodle-DL with Ctrl+C, the program is stopped too. If Moodle-DL is ended in
another way, for example because its terminal window is closed, the program can go on, and its temporary folder
`.moodle-dl-...` stays in the folder of the link. When the program has ended, look into the folder before you delete it.
If a warning has named it, it can contain the only copy of a recording.

`max_parallel_yt_dlp` limits how many programs run at the same time.
