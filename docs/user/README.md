# User guide

Start with [Install Moodle-DL](install.md): the file for Windows, Mac or Linux, its updates and its removal, pip and Docker. Then choose your way:

- **With windows and buttons:** [Moodle-DL with the graphical interface](gui.md), a guide with pictures from the first login on.
- **On the command line:** `moodle-dl --init` asks for everything it needs, see
  [Usage](../../README.md#usage).

The pages below explain single topics and the options in `config.json`. They apply to both ways.

[Updates](updates.md) explains what Moodle-DL looks for by itself, how to get it, and how to switch that off.

## Configuration

- [Configuration and config.json options](configuration.md)
- [Change the download folder](download-folder.md)
- [Exclude file extensions](exclude-file-extensions.md)
- [Download public courses](public-courses.md)
- [Set the user id and Moodle version manually](userid-and-version.md)

## Login

- [Log in: every way in the window and on the command line, and what to do if it does not work](login.md)

## External content

- [Download (external) linked files](linked-files.md)
- [Additional yt-dlp options](yt-dlp-options.md)
- [Download password protected external links](password-protected-links.md)
- [Use external programs for external links](external-downloaders.md)
- [Use cookies when downloading](cookies.md)
- [Install ffmpeg, and deno for YouTube](ffmpeg.md)

## Running

- [Read everything again after an update: `--full-sync`](full-sync.md)
- [Run Moodle-DL periodically or via Telegram](periodic-runs.md)
- [Run a command after the download, for example for a history with git](history.md)
- [Telegram notifications](telegram.md)
- [Run with Docker](docker.md)
