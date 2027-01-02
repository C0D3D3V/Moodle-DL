# Configuration and config.json options

The easiest way to configure Moodle-DL is [the GUI](gui.md) (`moodle-dl --gui`). On the command line almost everything can be changed with a wizard: run `moodle-dl -c` in the folder that holds the configuration file.

[All options](#all-options) stand at the end of this page, and [an example](#example) before them.

- To change the mail settings use `moodle-dl -cm`
- To change the telegram settings use `moodle-dl -ct`
- To generate a new token use `moodle-dl -nt`
- To initiate the configuration use `moodle-dl -i`

## Notifications

The [language and the length of the messages](#language-and-notifications) apply to all channels (Telegram, Discord, mail, ntfy and XMPP). In
the GUI they are under **Settings** (language) and under **Notifications**, **Length of messages**.

If you use Moodle-DL only on the command line and want German messages from cron, add `"language": "de"`. The log and the output on the
command line are always in English.

Each channel has the key `send_error_msg`: `true` also reports failed downloads, courses that are left out and errors that stop a run. If the key is missing, Telegram, mail
and XMPP report them, Discord and ntfy do not. The GUI and the wizard always write the key.

A paused channel stands with all its settings in `paused_notifications` and no longer under its own key, for example
`"paused_notifications": {"telegram": {"token": "...", "chat_id": "..."}}`. Nothing is sent there: no news, no error reports, also not by a
run on the command line or by an older version of Moodle-DL. If a channel stands in both places, it is on. What was new during a pause is not sent
later. The settings contain passwords and tokens, so delete the data of a channel that you do not need any more.

- In the GUI use the buttons **Pause**, **Turn on** and **Delete data...**.
- The wizard (`moodle-dl -ct`, `-cm` and so on) says that a channel is paused and offers to turn it on again with its settings. If you set it up
  anew, it is on. If you do not want the channel, the wizard asks whether to delete the settings or only pause it. At the end it says what counts now.

Courses have the name that you gave them (`overwrite_name_with`). Names of courses, files and people also stand in the subject of a mail and in
the preview on a locked phone.

## If config.json cannot be read

You can change `config.json` by hand while Moodle-DL is open. A later save in the window keeps your change, except if you change the same setting there too.

A typing mistake in `config.json` makes the whole file unreadable. If you make it while Moodle-DL is open, a save in the window fails, shows
where the mistake is and leaves your file as it is. Correct the mistake, or press the button once more: then Moodle-DL keeps the damaged file as a copy and writes
a new one. If you change the damaged file in between without repairing it, the window says it once more first.

A login and a log out replace the unreadable file at the first try, and so does a Moodle-DL that could not read it at its start. They first
copy it to `config.json.broken` (then `config.json.broken2` and so on). The copy still contains your token:
repair it and rename it back, or delete it. If Moodle-DL knew your settings from before, it writes them again, but what needs your permission is off:
servers without encryption, the options for insecure connections, submissions, lessons and all other downloads that teachers can see, open quiz attempts, and the [command after the download](history.md).

After that, the window names on each page what was on and is off now, also for single courses, until you press **Do not show again**. An option that you switch on again is
not named any more. An option that had no effect is off too but not named, for example open quiz attempts while quizzes were off. The next run on the command line or of cron says it once too, as a warning. A run with
`--quiet` says nothing about it and leaves it to the next one without. Moodle-DL remembers all this in `switched_off_after_damage` in `config.json`.
This note is no permission: whoever changes it switches nothing on.

It makes the same copy before it replaces a damaged part of a readable file, for example a list where `paused_notifications`,
`options_of_courses` or the settings of a channel must be an object. On Linux and macOS only you can read the copy. If saving fails, no copy stays. An older copy
is never overwritten.

If Moodle-DL is killed while it saves, a file like `config.json.4711.tmp` can stay. It contains your token too. You can delete it.
An empty file `config.json.lock` can stay as well. The next save removes it. On a drive without locks, or if the file belongs to another
user, that save waits for some seconds first. If it still stays, delete it while Moodle-DL is closed.

## If the choice of courses cannot be read

`course_filter_mode` must be `"whitelist"` or `"blacklist"`. With `"whitelist"`, only the courses in `download_course_ids` are
downloaded. With `"blacklist"`, or without a mode, all courses except the ones in `dont_download_course_ids` are. The list of your mode must hold course
ids, for example `[101, 102]`. If the mode or its list is something else, a sync ends with an error before it downloads anything.
If you choose your courses anew with `moodle-dl --config`, it asks before it replaces a list that is still there.

## If a value in config.json is wrong

Moodle-DL names a wrong value in the log, but never shows it there. It stays in the file until you change this setting.

- **Its meaning is clear:** it is used. `"false"`, `"no"` and `0` mean `false`, `"true"`, `"yes"` and `1` mean `true`, `"10"` means `10`, one text or several with commas mean a
  list, and `null` means that the key is missing.
- **Nobody can read it:** the default counts, for example `10` for `max_parallel_downloads`.
- **Nobody can read it, and it leaves something out or says where files go:** no default takes its place. A run ends before it downloads anything if it is `download_path`,
  `misc_files_path`, `restricted_filenames`, `exclude_file_extensions`, `max_file_size`, `always_skip_files`, `options_of_courses`, or `download_domains_whitelist` or
  `download_domains_blacklist` while `download_linked_files` is on. If it is the name, the folders or the sections of one course, only this course is left out. Its files stay.
- **What teachers can notice and what is risky** is only on with a real `true`, also for a single course. `1` and `"true"` leave it off.

A key that Moodle-DL does not know is named in the log too, because it is usually a typing mistake. It stays in the file.

## Settings that also exist as a command line flag

The GUI saves these settings in `config.json`, and they apply to every run: GUI, command line, cron and Docker.
A flag on the command line wins over the saved value for that run. Without both, the default is used.
Saved numbers are limited to what the GUI offers: 50 API calls, 50 downloads, 32 yt-dlp downloads and a chunk
size of 10485760 bytes.

The reference names these settings and their flags under [Connection and speed](#connection-and-speed).

`--send-token-unencrypted-to SERVER` is different: it can be given several times and counts for this run in addition to the servers in
`send_token_unencrypted_to`. If this list is damaged, Moodle-DL reports it and allows none of its servers. In the window, the flag counts only until another account logs in, another folder is opened or Moodle-DL restarts itself.

If a server answers that it is overloaded (HTTP status 503), a download is tried up to three times. While Moodle stays overloaded, each
further file is asked for only once. If only some files are refused, the run takes about a second longer for each of them. A linked file on your Moodle is asked for once. The next run
tries again what is missing.

## Files that are always skipped

The button "Always skip" [in the GUI](gui.md#leave-files-out) adds a file to `always_skip_files`. No run downloads these files. Each entry has the form
`<course id>::<module id>::<content type>::<folder in the module>::<file name>`, for example
`202::601::file::/::sheet01.pdf`. Older entries without the content type keep working. If a description and a
file of the same module share such an entry, it skips the file and can also skip the description. Restore the
file and skip it again to get an exact entry.

"Skip this time" is not saved in `config.json`. The next run finds the file again, also a run on the command line, which then
downloads it. This also holds for posts of forums and calendar events, which Moodle lists only once.

## Saved pages of quizzes and lessons

You can open the saved pages of `download_quizzes` and `download_lessons` without internet. They run no scripts. What your teachers put into them
from your Moodle is saved with them.

**If a teacher added a picture, a sound or a video from another server,** the page shows it from there. So it needs internet, and when you open the page, that server
sees your internet address and the time, as when you look at the page in Moodle. The same holds for your Moodle if one of its pictures could not be downloaded. Nothing
else is loaded: no scripts, styles, fonts, forms or embedded pages.

Some things look different than in Moodle:

- An embedded page, for example a YouTube video, becomes a link.
- Formulas appear as their source text, like `\(x^2\)`.
- A picture that lies behind a text, as its background, becomes a link beside the text.
- What a drawing (SVG) or a formula would load from another server becomes a link after it. So does a picture that only serves as its
  mask or pattern.
- A drawing can lose its colours if its styles can not be checked safely.

Pages that version 2.3.13 or older saved still load scripts from other servers. You can [clean them](full-sync.md#clean-old-quizzes-and-lessons).

## Example

A `config.json` can look like this. An option that is missing has its default. Write each backslash twice. With a single
one, the whole file is unreadable, or Moodle-DL uses a wrong folder without a message. Comments are not allowed, and there is no comma after the
last entry of a list or of an object. A comment or such a comma makes the whole file unreadable.

```json
{
    "moodle_domain": "moodle.example.org",
    "moodle_path": "/m/",
    "token": "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
    "privatetoken": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
    "userid": 49408,
    "version": 2021051701,
    "download_path": "C:\\Users\\me\\Documents\\Moodle",
    "course_filter_mode": "whitelist",
    "download_course_ids": [25685, 27288],
    "options_of_courses": {
        "27288": {
            "original_name": "Network Security 2 (141243)",
            "overwrite_name_with": "NetSec 2",
            "create_directory_structure": true,
            "excluded_sections": [311245]
        }
    },
    "download_descriptions": true,
    "download_forums": true,
    "download_linked_files": true,
    "download_domains_blacklist": ["youtube.com", "twitch.tv"],
    "exclude_file_extensions": ["png", "mkv"],
    "max_file_size": 1000000,
    "yt_dlp_options": {"noplaylist": true},
    "video_passwords": {
        "sciebo.example.org": ["test", "password"],
        "videos.example.org": "12345"
    },
    "external_file_downloaders": {
        "bbb.example.org": "bbb-dl --add-webcam %U"
    },
    "telegram": {
        "token": "127123404:AAGc0KoobPAABBCgUgrUY5KiRMkUbn4vdE",
        "chat_id": "910011480",
        "send_error_msg": true
    },
    "discord": {
        "webhook_urls": [
            "https://discord.com/api/webhooks/CHANNEL/YOUR_TOKEN",
            "https://discord.com/api/webhooks/ANOTHER_CHANNEL/ANOTHER_TOKEN"
        ],
        "send_error_msg": false
    },
    "mail": {
        "sender": "yourmail@example.org",
        "server_host": "smtp.example.org",
        "server_port": "587",
        "username": "yourmail@example.org",
        "password": "verysecurepassword",
        "target": "yourmail@example.org",
        "send_error_msg": true
    }
}
```

## Check the file in an editor

Some editors, for example Visual Studio Code, can explain the options of `config.json` while you type and mark wrong values. Add this line at the
beginning of the file, after the first `{`:

```
    "$schema": "https://raw.githubusercontent.com/C0D3D3V/Moodle-DL/main/docs/config.schema.json",
```

The editor then loads this list of options from GitHub. Your `config.json` stays on your computer. The editor also marks some values that
Moodle-DL still understands, for example a number above its limit.

## Options of older versions

`videopasswords` is called `video_passwords` since version 2.3.0.0, and `youtube_dl_options` is called `yt_dlp_options` since version 2.2.2.0.
`filename_character_map` does not exist any more. The old names have no effect. If one of them is in your `config.json`, the log says so at each
start. Rename it, or delete it if the new name is there too.

## All options

- A **text** stands in double quotes: `"de"`.
- A **list** stands in square brackets: `["png", "mkv"]` or `[101, 102]`.
- An **object** stands in curly brackets, each key with its value: `{"noplaylist": true}`.
- `true`, `false` and numbers stand without quotes.
- **Since** names the first version of Moodle-DL that knows the option.

<!-- The reference starts here. scripts/config_reference.py makes it, so change moodle_dl/config_schema.py. -->

### Login

Moodle-DL writes these options when you log in. A log out removes `token`, `privatetoken`, `userid` and `version`.

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `moodle_domain` | a text |  | 1.0 | The server of your Moodle, for example `"moodle.example.org"`. |
| `moodle_path` | a text |  | 1.0 | The part of the address behind the server, for example `"/m/"`. |
| `use_http` | `true`, `false` | `false` | 2.2.0.0 | With `true`, http without encryption is used instead of https. |
| `token` | a text |  | 1.0 | Proves to your Moodle that you are logged in. Secret: never show it to anybody. |
| `privatetoken` | a text |  | 2.0 | Gets the cookies of your Moodle. Secret: never show it to anybody. |
| `userid` | a whole number |  | 2.2.0.0 | Your number in Moodle. Only some Moodles need it by hand, see [user id and version](userid-and-version.md). |
| `version` | a whole number |  | 2.2.0.0 | The version of your Moodle. See `userid`. |
| `moodle_moved_from` | a text |  | 2.4.0 | The old address of your Moodle. Normally missing. Written if you say that your Moodle has moved, or if only http or `www.` changes, and removed by the next run. |

### Courses

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `course_filter_mode` | "whitelist" or "blacklist" | `"blacklist"` | 2.4.0 | Which list of courses counts, see [the choice of courses](#if-the-choice-of-courses-cannot-be-read). |
| `download_course_ids` | a list of course ids | `[]` | 1.4 | With the mode `"whitelist"`, only these courses are downloaded. |
| `dont_download_course_ids` | a list of course ids | `[]` | 1.0 | With the mode `"blacklist"`, these courses are not downloaded. |
| `download_public_course_ids` | a list of course ids | `[]` | 2.1.1.3 | Courses that you can open without being enrolled, see [public courses](public-courses.md). |
| `options_of_courses` | an object | `{}` | 1.6 | Further options for single courses. Each key is the id of a course, for example `"27288"`. |

#### Options in each entry of `options_of_courses`

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `original_name` | a text |  | 1.6 | The name of the course in Moodle when its options were saved first. It is not needed. |
| `overwrite_name_with` | a text or null | the name in Moodle | 1.6 | Your own name for the course. Its folder gets this name too. |
| `create_directory_structure` | `true`, `false` | `true` | 1.6 | With `false`, the folder of the course has no subfolders. |
| `excluded_sections` | a list of section ids | `[]` | 2.2.1.3 | These sections of the course are not downloaded. Moodle is not asked for your submissions, lessons, quiz attempts, workshops, database entries and forum posts in them, so teachers see no view of them either. For an exam with the Safe Exam Browser, Moodle can still log a refused access, because it gives the list of quizzes only for the whole course. What is already saved stays. A subsection is a section of its own and has to be excluded too. If a teacher hides an excluded section but makes an activity in it available, Moodle does not say that it belongs to the section, so it is still read. The window and the wizard show the sections with their ids. |
| `download_open_quiz_attempts` | `true`, `false` | as for all courses | 2.4.0 | For this course, it takes the place of the option with the same name for all courses. Only has an effect if `download_quizzes` is `true`. **Risk: if the time of an attempt is over, Moodle can hand it in because Moodle-DL reads it.** The option for all courses has the details. |

### What is downloaded

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `download_descriptions` | `true`, `false` | `false` | 1.7 | The texts of activities and sections as Markdown files, with the pictures and files inside. |
| `download_links_in_descriptions` | `true`, `false` | `false` | 2.0 | What the descriptions link to, also the pictures and files of Moodle inside. |
| `download_books` | `true`, `false` | `false` | 2.3.5 | The pages of books. |
| `download_ims_packages` | `true`, `false` | `true` | 2.4.0 | Website packages (IMS content packages): learning material that a teacher uploads as a small website. |
| `download_forums` | `true`, `false` | `false` | 2.1.1.0 | The posts of forums and their attachments. |
| `download_databases` | `true`, `false` | `false` | 1.9 | The entries of databases. |
| `download_workshops` | `true`, `false` | `false` | 2.2.0.8 | The submissions and assessments of workshops. |
| `download_calendars` | `true`, `false` | `false` | 2.3.5 | The dates of the course calendar. |
| `download_quizzes` | `true`, `false` | `false` | 2.2.0.2 | Your quiz attempts, with all pictures and the feedback that your teacher shows. An attempt arrives after it is finished, and only if the teacher allows you to review it. For open ones see `download_open_quiz_attempts`. |
| `download_open_quiz_attempts` | `true`, `false` | `false` | 2.4.0 | Also saves attempts that are still open. Only has an effect if `download_quizzes` is `true`. **Risk: if the time of an attempt is over, Moodle can hand it in because Moodle-DL reads it.** |

**`download_ims_packages`:** The description of a package also needs `download_descriptions`. The files that a teacher attaches to the description need `download_descriptions` or `download_links_in_descriptions`. With `false`, the description is not saved either, even if the course page shows it.

**`download_quizzes`:** If your teacher shows more later, for example after the quiz has closed, the saved page is replaced. If the teacher shows less again, the complete page stays. If the attempt itself changes meanwhile, for example through a new grade, the page with less replaces it, and the complete one is kept as an old version, usually with the ending `_old`. A page that an older version of Moodle-DL saved is replaced only after the attempt itself changes, because nothing tells what it shows. Formulas and some pictures look different than in Moodle, and pictures, sounds and videos of other websites load from there when you open the page, see [saved pages of quizzes and lessons](#saved-pages-of-quizzes-and-lessons).

**`download_open_quiz_attempts`:** Every run saves the questions and your answers so far. Each run that finds new saved answers keeps the page from before as an old version, usually with the ending `_old`. Moodle-DL avoids that an attempt is handed in, but can not rule it out: a teacher can change the time during a run. An attempt that is handed in stays handed in. Attempts with less than ten minutes left are left out, and also all open attempts of a course that has an exam with the Safe Exam Browser. The same holds for a quiz with an access rule that does not come with Moodle (a plugin of your university), and for its whole course while the quiz can not be opened. Teachers can see two more entries "access prevented" for such an exam, see [cookies](cookies.md). Can also be set for one course in `options_of_courses`.

### What teachers can notice

**Teachers see a view, and the activity may count as completed.** These downloads are only possible in a way that Moodle logs, so they are all off by default. [Cookies](cookies.md) explains what exactly is logged, and when.

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `download_submissions` | `true`, `false` | `false` | 1.2 | The files of your submissions and the feedback files. Submitted texts, feedback comments and the grade also need `download_descriptions`. Teachers see a view, and the activity may count as completed. This is logged again only after the activity changed. See [cookies](cookies.md). |
| `download_lessons` | `true`, `false` | `false` | 2.2.0.8 | Of each lesson you have started, the pages you have reached, and a page `(feedback)` with your answers in all attempts and the feedback to them. The grade also needs `download_descriptions`. Teachers see a view, and the activity may count as completed. This is logged again only after the activity changed. See [cookies](cookies.md). |
| `download_all_lesson_pages` | `true`, `false` | `false` | 2.4.0 | Also the pages of started lessons that you have not reached yet. Only has an effect if `download_lessons` is `true`. Teachers then also see views of pages you never opened, and the activity may count as completed. |
| `download_lti_and_log_view` | `true`, `false` | `false` | 2.4.0 | Videos of external tools (LTI, for example Opencast). Teachers see a view, and the activity may count as completed. The page is opened only once per activity. |
| `download_kalvidres_and_log_view` | `true`, `false` | `false` | 2.4.0 | Kaltura videos. Teachers see a view, and the activity may count as completed. The page is opened only once per activity. |
| `download_helixmedia_and_log_view` | `true`, `false` | `false` | 2.4.0 | Helix Media videos. Teachers see a view, and the activity may count as completed. The page is opened only once per activity. |

**`download_lessons`:** What the page `(feedback)` can not have stands in [your answers and the feedback](cookies.md#your-answers-and-the-feedback). Formulas and some pictures look different than in Moodle, and pictures, sounds and videos of other websites load from there when you open the page, see [saved pages of quizzes and lessons](#saved-pages-of-quizzes-and-lessons).

**`download_all_lesson_pages`:** Example: you started a lesson with 10 pages and stopped at page 4. With `false`, only the pages you have reached are saved, and the others follow as you go on. With `true`, the whole lesson is saved. Teachers then also see views of pages you never opened, and these pages can give away answers to questions you have not worked on yet. Lessons you never started are not saved either way.

### Links, videos and other websites

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `download_linked_files` | `true`, `false` | `false` | 1.9 | Files and videos on other websites that a course links to, see [linked files](linked-files.md). |
| `download_domains_whitelist` | a list of server names | `[]` | 1.9 | If it is not empty, only linked files of these websites and their subdomains are downloaded. Needs `download_linked_files`, see [linked files](linked-files.md#whitelist-and-blacklist). |
| `download_domains_blacklist` | a list of server names | `[]` | 1.9 | Linked files of these websites and their subdomains are not downloaded. Needs `download_linked_files`, see [linked files](linked-files.md#whitelist-and-blacklist). |
| `download_also_with_cookie` | `true`, `false` | `false` | 2.0.9.8 | Files behind links in descriptions that open only in a logged in browser. Links to Moodle pages are never opened. |
| `yt_dlp_options` | an object | `{}` | 2.2.2.0 | Further options for yt-dlp, which downloads the videos, see [yt-dlp options](yt-dlp-options.md). |
| `video_passwords` | an object | `{}` | 2.3.0.0 | For each website a password or a list of passwords, see [links with a password](password-protected-links.md). Secret: never show it to anybody. |
| `external_file_downloaders` | an object | `{}` | 2.2.0.2 | For each website a command that downloads the links to its web pages. `%U` stands for the address. No shell runs the command, see [external programs](external-downloaders.md). |

**`yt_dlp_options`:** With `"noplaylist": true`, a link to one video of a YouTube playlist does not download the whole playlist.

#### Options in `yt_dlp_options`

| Key | Value | Default | What it does |
| --- | --- | --- | --- |
| `ffmpeg_location` | a text or null |  | The folder or the program of ffmpeg, see [Install ffmpeg](ffmpeg.md). |

### Files that are left out

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `exclude_file_extensions` | a list of texts or a text | `[]` | 2.2.0.1 | Files with these endings are not downloaded, see [file extensions](exclude-file-extensions.md). With or without a dot, upper and lower case are the same. |
| `max_file_size` | a whole number from 0 | `0` | 2.3.2.4 | In bytes, for example `1000000` for 1 MB. Files of Moodle that are as big as this or bigger are not downloaded, and no notification names them. `0` means no limit. This does not affect files on other websites. |
| `always_skip_files` | a list of texts | `[]` | 2.4.0 | Files that no run downloads, see [files that are always skipped](#files-that-are-always-skipped). |

### Folders and names

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `download_path` | a text | the folder of `config.json` | 2.3.1.5 | The folder for the downloaded files. |
| `misc_files_path` | a text | the folder of `config.json` | 2.3.1.5 | The folder for the files that Moodle-DL needs itself, like `moodle_state.db` and `Cookies.txt`. |
| `restricted_filenames` | `true`, `false` | `false` | 2.0.9 | With `true`, names of files and folders have only simple characters (ASCII). |
| `write_link` | `true`, `false` | `true` | 2.3.1.5 | Saves each link as a shortcut file that fits your system. |
| `write_url_link` | `true`, `false` | `false` | 2.3.1.5 | Also saves shortcut files for Windows. |
| `write_webloc_link` | `true`, `false` | `false` | 2.3.1.5 | Also saves shortcut files for macOS. |
| `write_desktop_link` | `true`, `false` | `false` | 2.3.1.5 | Also saves shortcut files for Linux. |

**`restricted_filenames`:** With `false`, only characters that a file name can not have are replaced by similar ones: `/` by `⧸` (U+29F8), `\` by `⧹` (U+29F9), `...` by `…` (U+2026), `?` by `？` (U+FF1F) and `:` by `：` (U+FF1A). All other characters in the titles of courses, activities and contents stay.

### Connection and speed

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `max_parallel_api_calls` | a whole number above 0, at most 50 | `10` | 2.4.0 | How many questions Moodle gets at the same time. Flag: `--max-parallel-api-calls`. |
| `max_parallel_downloads` | a whole number above 0, at most 50 | `10` | 2.4.0 | How many files are downloaded at the same time. Flag: `--max-parallel-downloads`. |
| `max_parallel_yt_dlp` | a whole number above 0, at most 32 | `5` | 2.4.0 | How many videos are downloaded at the same time, never more than `max_parallel_downloads`. Also limits [external programs](external-downloaders.md). Flag: `--max-parallel-yt-dlp`. |
| `download_chunk_size` | a whole number above 0, at most 10485760 | `102400` | 2.4.0 | How many bytes of a file are read at once. Flag: `--download-chunk-size`. |
| `skip_cert_verify` | `true`, `false` | `false` | 2.4.0 | Does not check the certificate of a server. Dangerous: somebody in the same network can pretend to be your Moodle and get your login. Flag: `--skip-cert-verify`, `--no-skip-cert-verify`. |
| `allow_insecure_ssl` | `true`, `false` | `false` | 2.4.0 | Allows connections to servers that were not updated for a long time. They are less safe. Flag: `--allow-insecure-ssl`, `--no-allow-insecure-ssl`. |
| `use_all_ciphers` | `true`, `false` | `false` | 2.4.0 | Allows all encryption methods, also insecure ones. Only needed if the connection fails with an error about ciphers. Flag: `--use-all-ciphers`, `--no-use-all-ciphers`. |
| `verbose` | `true`, `false` | `false` | 2.4.0 | Writes more details into the log. `--quiet` wins over it. Flag: `--verbose`, `--no-verbose`. |
| `send_token_unencrypted_to` | a list of server names | `[]` | 2.4.0 | Servers without encryption that get your token, for example `["files.uni.example"]`. **Dangerous: others in the same network can read the token, and with it they can see your courses, grades and messages, and act in your name.** |

**`send_token_unencrypted_to`:** Only needed if your Moodle has https, but lists files at another server with http. Otherwise Moodle-DL refuses these files and names the server. Others in the same network could also replace the files. Only exactly these servers are allowed, with their port if it is a special one. Redirects and cookies stay refused. If another account logs in, or nobody knows whose the login before was, for example after a log out, Moodle-DL empties the list. A new login of the same account keeps it.

### Language and notifications

In the window they are under **Settings** (language) and under **Notifications**. What a paused channel is, and what `send_error_msg` reports, stands in [Notifications](#notifications).

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `language` | "system", "en" or "de" | `"system"` | 2.4.0 | The language of the window, of the notifications and of the saved pages of calendar events. Events that are already saved keep their language. Every other language gives English. |
| `system_language` | "en" or "de" | written by Moodle-DL | 2.4.0 | The language that the window or the wizard last used for `"system"`. Runs of cron or Docker do not know the language of your computer, so they use this one. Without it, they use the language of their environment, or else English. |
| `complete_lists_in_notifications` | `true`, `false` | `false` | 2.4.0 | With `false`, a long list ends with "and 12 more" and a run sends one message about new files. With `true`, every file is named, in as many messages as it takes. |
| `complete_texts_in_notifications` | `true`, `false` | `false` | 2.4.0 | With `false`, the text of a post, description or page is only sent if it is the only news, up to 1500 characters (ntfy 500). With `true`, these texts are always sent, and only cut after 300,000 characters, about 100 pages. |
| `telegram` | an object |  | 1.7 | Messages by a Telegram bot, see [Telegram](telegram.md). |
| `discord` | an object |  | 2.3.2.3 | Messages in Discord. |
| `mail` | an object |  | 1.0 | Messages by mail. |
| `ntfy` | an object |  | 2.3.12 | Messages by ntfy. |
| `xmpp` | an object |  | 2.1.1.8 | Messages by XMPP (Jabber). |
| `paused_notifications` | an object | `{}` | 2.4.0 | The settings of paused channels. Nothing is sent there. |

#### Options in `telegram`

| Key | Value | Default | What it does |
| --- | --- | --- | --- |
| `token` | a text | must be there | The token of your bot. Secret: never show it to anybody. |
| `chat_id` | a text or a whole number | must be there | The id of your chat with the bot. |
| `send_error_msg` | `true`, `false` | `true` | Also reports failed downloads, courses that are left out and errors that stop a run. |

#### Options in `discord`

| Key | Value | Default | What it does |
| --- | --- | --- | --- |
| `webhook_urls` | a list of addresses | must be there | The webhooks of your channels. Other services work too if they understand the same messages. Secret: never show it to anybody. |
| `send_error_msg` | `true`, `false` | `false` | Also reports failed downloads, courses that are left out and errors that stop a run. |

#### Options in `mail`

| Key | Value | Default | What it does |
| --- | --- | --- | --- |
| `sender` | a text | must be there | The address that sends the mails. |
| `server_host` | a text | must be there | The SMTP server of your mail provider. |
| `server_port` | a whole number | must be there | The port of this server, usually 587. |
| `username` | a text | `""` | Your user name at this server. |
| `password` | a text | `""` | Your password at this server. Secret: never show it to anybody. |
| `target` | a text | must be there | The address that gets the mails. |
| `send_error_msg` | `true`, `false` | `true` | Also reports failed downloads, courses that are left out and errors that stop a run. |

#### Options in `ntfy`

| Key | Value | Default | What it does |
| --- | --- | --- | --- |
| `topic` | a text | must be there | The name of your topic. Everybody who knows it can read the messages. Secret: never show it to anybody. |
| `server` | a text or null | `"https://ntfy.sh/"` | The address of the ntfy server. Empty for the default one. |
| `send_error_msg` | `true`, `false` | `false` | Also reports failed downloads, courses that are left out and errors that stop a run. |

#### Options in `xmpp`

| Key | Value | Default | What it does |
| --- | --- | --- | --- |
| `sender` | a text | must be there | The address (JID) that sends the messages. |
| `password` | a text | `""` | The password of the sender. Secret: never show it to anybody. |
| `target` | a text | must be there | The address (JID) that gets the messages. |
| `send_error_msg` | `true`, `false` | `true` | Also reports failed downloads, courses that are left out and errors that stop a run. |

### Other options

| Key | Value | Default | Since | What it does |
| --- | --- | --- | --- | --- |
| `post_sync_command` | a text | no command | 2.4.0 | A command that Moodle-DL runs after each run that brought something new, for example for a backup or a history with git, see [a command after the download](history.md). No shell runs it. Dangerous with a command that you do not know, because it may do all that you may do. After a [damaged file](#if-configjson-cannot-be-read) was replaced, it is off. |
| `sentry_dsn` | a text |  | 1.0 | The address (DSN) of your own Sentry project that receives error reports. It looks like `"https://PUBLIC_KEY@SENTRY_HOST/PROJECT_ID"`. |
| `switched_off_after_damage` | an object | written by Moodle-DL | 2.4.0 | A note of Moodle-DL, you never have to write it. After a [damaged file](#if-configjson-cannot-be-read) was replaced, it says what is off now. It switches nothing on. Normally it is missing. |
| `$schema` | a text |  | 2.4.0 | Lets an editor check the file, see [Check the file in an editor](#check-the-file-in-an-editor). Moodle-DL ignores it. |

**`sentry_dsn`:** A report holds the error, the log lines before it and the name of your computer. The tokens and cookies that Moodle-DL knows are censored. Arguments and output of your own programs are not in it.

<!-- The reference ends here. -->
