# Install ffmpeg

Many websites, for example YouTube, store picture and sound of a video in two files. Moodle-DL uses
[ffmpeg](https://ffmpeg.org/) to join them, and to repair some recordings. Without ffmpeg you still get videos, but often in a lower quality.

The files for Windows, Mac and Linux from the [installation guide](install.md) already contain what Moodle-DL needs, also for YouTube. This page is for pip,
and for those who want to use another ffmpeg.

Install both programs, `ffmpeg` and `ffprobe`. These packages contain both:

- **Linux:** the package `ffmpeg` of your distribution, for example `sudo apt install ffmpeg`.
- **macOS:** `brew install ffmpeg` with [Homebrew](https://brew.sh).
- **Windows:** `winget install Gyan.FFmpeg` in PowerShell. Then open a new PowerShell window, so that it knows the program.

The window says under **Courses**, **What to download** if ffmpeg is missing. `moodle-dl --verbose` writes at the start which ffmpeg it has found.

## Where Moodle-DL looks

1. The place that you name in `config.json`. It is the path of ffmpeg or of the folder with both programs:

   ```json
   "yt_dlp_options": {
       "ffmpeg_location": "C:\\Tools\\ffmpeg\\bin"
   }
   ```

   If nothing is there any more, the window offers **Forget this place**. Your other options stay.

2. The folders in the variable `PATH` of your system, where the packages above put it. The first ffmpeg wins.
   ffprobe can be in another of these folders. It is then only found if `PATH` has no relative entry, and on Linux and macOS no empty one.

Moodle-DL never takes ffmpeg from the folder in which you start it, because that is usually the folder with your downloads. If your `ffmpeg.exe` is
there on Windows, the log names it. Move it to a folder of its own and name that folder in `config.json`.

## YouTube: a JavaScript runtime

YouTube hides some formats behind a small puzzle in JavaScript. Without a program that can solve it, you still get most videos, but some formats are
missing, and [yt-dlp says](https://github.com/yt-dlp/yt-dlp/wiki/EJS) that this will stop working one day.

Install [deno](https://deno.com/), for example with `pip install deno`, `brew install deno` or `winget install DenoLand.Deno`. Moodle-DL finds it by
itself. The scripts for the puzzle come with Moodle-DL. The Docker image has ffmpeg, but no deno.

If you want to use another runtime, name it in `yt_dlp_options`. `path` can be left out if the program is in `PATH`:

```json
"js_runtimes": {"node": {"path": "/usr/bin/node"}}
```
