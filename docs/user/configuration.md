# Configuration and config.json options

The easiest way to configure Moodle-DL is [the GUI](gui.md) (`moodle-dl --gui`). On the command line almost everything can be changed with a wizard: run `moodle-dl -c` in the folder that holds the configuration file.

This page lists the options by hand. It does not yet cover every key the code reads (for example `course_filter_mode`, `dont_download_course_ids`, and the xmpp block).

- To change the mail settings use `moodle-dl -cm`
- To change the telegram settings use `moodle-dl -ct`
- To generate a new token use `moodle-dl -nt`
- To initiate the configuration use `moodle-dl -i`

## Notifications

These keys apply to all channels (Telegram, Discord, mail, ntfy and XMPP). In the GUI they are under **Settings** (language) and under
**Notifications**, **Length of messages**.

| Key | Values | Default | What it does |
|---|---|---|---|
| `language` | `"system"`, `"en"`, `"de"` | `"system"` | The language of the GUI, of the notifications and of the saved pages of calendar events. Events that are already saved keep their language. Every other language gives English |
| `system_language` | `"en"`, `"de"` | written by Moodle-DL | The language that the GUI or the wizard last used for `"system"`. Runs of cron or Docker do not know the language of your computer, so they use this one. Without it, they use the language of their environment, or else English |
| `complete_lists_in_notifications` | `true`, `false` | `false` | With `false`, a long list ends with "and 12 more" and a run sends one message about new files. With `true`, every file is named, in as many messages as it takes |
| `complete_texts_in_notifications` | `true`, `false` | `false` | With `false`, the text of a post, description or page is only sent if it is the only news, up to 1500 characters (ntfy 500). With `true`, these texts are always sent, and only cut after 300,000 characters, about 100 pages |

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
where the mistake is and leaves your file as it is. Correct the mistake, or log out and log in again.

A login and a log out replace the unreadable file, and so does a Moodle-DL that could not read it at its start. They first
copy it to `config.json.broken` (then `config.json.broken2` and so on). The copy still contains your token:
repair it and rename it back, or delete it. If Moodle-DL knew your settings from before, it writes them again, but what needs your permission is off:
servers without encryption, the options for insecure connections, submissions, lessons and all other downloads that teachers can see, and open quiz attempts.

It makes the same copy before it replaces a damaged part of a readable file, for example a list where `paused_notifications`,
`options_of_courses` or the settings of a channel must be an object. On Linux and macOS only you can read the copy. If saving fails, no copy stays. An older copy
is never overwritten.

If Moodle-DL is killed while it saves, a file like `config.json.4711.tmp` can stay. It contains your token too. You can delete it.
An empty file `config.json.lock` can stay as well. The next save removes it. On a drive without locks, or if the file belongs to another
user, that save waits for some seconds first. If it still stays, delete it while Moodle-DL is closed.

## If the choice of courses cannot be read

`course_filter_mode` must be `"whitelist"` or `"blacklist"`, in small letters. With `"whitelist"`, only the courses in `download_course_ids` are
downloaded. With `"blacklist"`, or without a mode, all courses except the ones in `dont_download_course_ids` are. The list of your mode must hold course
ids, for example `[101, 102]`. If the mode or its list is something else, a sync ends with an error before it downloads anything.

## Settings that also exist as a command line flag

The GUI saves these settings in `config.json`, and they apply to every run: GUI, command line, cron and Docker.
A flag on the command line wins over the saved value for that run. Without both, the default is used.
Saved numbers are limited to what the GUI offers: 50 API calls, 50 downloads, 32 yt-dlp downloads and a chunk
size of 10485760 bytes.

| Key | Flag | Default |
|---|---|---|
| `max_parallel_api_calls` | `--max-parallel-api-calls` | 10 |
| `max_parallel_downloads` | `--max-parallel-downloads` | 10 |
| `max_parallel_yt_dlp` | `--max-parallel-yt-dlp` | 5 (never more than `max_parallel_downloads` or 32), also limits [external programs](external-downloaders.md) |
| `download_chunk_size` (bytes) | `--download-chunk-size` | 102400 |
| `allow_insecure_ssl` | `--allow-insecure-ssl`, `--no-allow-insecure-ssl` | false |
| `use_all_ciphers` | `--use-all-ciphers`, `--no-use-all-ciphers` | false |
| `skip_cert_verify` | `--skip-cert-verify`, `--no-skip-cert-verify` | false |
| `verbose` | `--verbose`, `--no-verbose` (`--quiet` also wins over the saved value) | false |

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

## Example

A complete `config.json` can look like this:

```
{
    "token": "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
    "privatetoken": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
    "moodle_domain": "moodle.ruhr-uni-bochum.de",
    "use_http": false,
    "moodle_path": "/m/",
    "download_path": "C:\PATH\TO\DOWNLOAD\LOCATION",
    "misc_files_path": "C:\PATH\TO\FILES_LIKE_moodle_state.db_and_Cookies.txt",
    "write_url_link": false,
    "write_webloc_link": false,
    "write_desktop_link": false,
    "write_link": true,
    "userid": 49408,
    "version": 2021051701,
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
    "ntfy": {
        "topic": "my-secret-topic",
        "server": "https://ntfy.sh/",
        "send_error_msg": false
    },
    "language": "system",
    "complete_lists_in_notifications": false,
    "complete_texts_in_notifications": false,
    "sentry_dsn": "https://PUBLIC_KEY@SENTRY_HOST/PROJECT_ID",
    "mail": {
        "sender": "yourmail@provider.de",
        "server_host": "smtp.provider.de",
        "server_port": "587",
        "username": "yourmail@provider.de",
        "password": "verysecurepassword",
        "target": "yourmail@provider.de",
        "send_error_msg": false
    },
    "download_course_ids": [
        25685,
        27288,
        23569
    ],
    "download_public_course_ids": [
        123
    ],
    "options_of_courses": {
        "27288": {
            "original_name": "Netzsicherheit 2 (141243-SoSe20)",
            "overwrite_name_with": "NetzSec 2",
            "create_directory_structure": true
        },
        "23569": {
            "original_name": "Einf\u00fchrung in die Kryptographie (141022-WiSe19/20)",
            "overwrite_name_with": "EK 2",
            "create_directory_structure": true
        },
        "26528": {
            "original_name": "Deep Learning (150332-SoSe20)",
            "overwrite_name_with": "Deep Learning",
            "create_directory_structure": true
        },
        "26505": {
            "original_name": "Boolesche Funktionen mit Anwendungen in der Kryptographie (150357-SoSe20)",
            "overwrite_name_with": "BF",
            "create_directory_structure": true
        },
        "26398": {
            "original_name": "Quantenalgorithmen (150318-SoSe20)",
            "overwrite_name_with": "Quantenalgorithmen",
            "create_directory_structure": true
        },
        "25685": {
            "original_name": "Diskrete Mathematik II und Einf\u00fchrung in die theoretische Informatik (150310-SS 2020)",
            "overwrite_name_with": "Dima 2",
            "create_directory_structure": false
        }
    },
    "download_submissions": true,
    "download_descriptions": true,
    "download_links_in_descriptions": true,
    "download_linked_files": true,
    "download_also_with_cookie": true,
    "download_lti_and_log_view": false,
    "download_kalvidres_and_log_view": false,
    "download_helixmedia_and_log_view": false,
    "download_domains_whitelist": [
         "ruhr-uni-bochum.de",
         "sciebo.de",
         "rub.de"
    ],
    "download_domains_blacklist": [
         "youtube.com",
         "twitch.tv"
    ],
    "download_databases": true,
    "download_lessons": true,
    "download_all_lesson_pages": false,
    "download_forums": true,
    "download_quizzes": true,
    "download_open_quiz_attempts": false,
    "download_workshops": true,
    "download_books": true,
    "download_ims_packages": true,
    "download_calendars": true,
    "restricted_filenames": false,
    "yt_dlp_options": {
        "noplaylist": true
    },
    "exclude_file_extensions": [
        "png",
        "mkv"
    ],
    "max_file_size": 1000000,
    "video_passwords": {
        "ruhr-uni-bochum.sciebo.de": [
            "test",
            "password"
        ],
        "secret.service.fbi": "12345"
    },
    "external_file_downloaders" : {
        "bbb.rub.de" : "bbb-dl --add-webcam %U",
        "bbb-cluster.di.unito.it": "curl -L -O --globoff %U"
    }
}
```

# Options documentation
The following snippet provides the above config file with comments for each option. Please note, that this commented snippet will **not** work, as JSON does not allow comments. If you need an example config to begin with, use the example config in the section above. 

```
{
    "token": "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB", # authentication token
    "privatetoken": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", # authentication token
    "moodle_domain": "moodle.ruhr-uni-bochum.de", # the domain / url of your moodle server
    "moodle_moved_from": "https://moodle.old.example/", # normally missing. Written if you say that your Moodle has moved or if only http or www. changes, and removed by the next run
    "use_http": false, # can be true or false. Specifies whether http or https is used
    "moodle_path": "/m/", # specifies the path / subdirectory of the url. 
    "download_path": "C:\PATH\TO\DOWNLOAD\LOCATION", # specifies the download path of the files on moodle itself
    "misc_files_path": "C:\PATH\TO\FILES_LIKE_moodle_state.db_and_Cookies.txt", # specifies the path for files of the moodle-downloader
    "write_url_link": false, # Windows Shortcut File
    "write_webloc_link": false, # MacOS Shortcut File
    "write_desktop_link": false, # Unix Shortcut File
    "write_link": true, # Write a shortcut file that matches your OS
    "userid": 49408, # on some moodle instances it is necessery to set the moodle version and user id manually, see userid-and-version.md
    "version": 2021051701, # see userid
    "telegram": { # information needed to connect a telegram bot
        "token": "127123404:AAGc0KoobPAABBCgUgrUY5KiRMkUbn4vdE",
        "chat_id": "910011480",
        "send_error_msg": true # can be true or false, default true. Determines whether to send error messages via telegram
    },
    "discord": { # Webhook URLs for Discord (you could use other services if they use the same embeds data structure)
        "webhook_urls": [
            "https://discord.com/api/webhooks/CHANNEL/YOUR_TOKEN",
            "https://discord.com/api/webhooks/ANOTHER_CHANNEL/ANOTHER_TOKEN"
        ],
        "send_error_msg": false # can be true or false, default false. Determines whether to send error messages via Discord
    },
    "ntfy": {
        "topic": "my-secret-topic", # everybody who knows the topic can read the messages
        "server": "https://ntfy.sh/", # empty for the default server
        "send_error_msg": false # can be true or false, default false. Determines whether to send error messages via ntfy
    },
    "language": "system", # "system", "en" or "de", see Notifications above
    "complete_lists_in_notifications": false, # can be true or false, default false, see Notifications above
    "complete_texts_in_notifications": false, # can be true or false, default false, see Notifications above
    "sentry_dsn": "https://PUBLIC_KEY@SENTRY_HOST/PROJECT_ID", # optional, your own Sentry project that receives error reports. A report holds the error, the log lines before it and the name of your computer; the tokens and cookies that Moodle-DL knows are censored
    "mail": { # information needed to send emails
        "sender": "yourmail@provider.de",
        "server_host": "smtp.provider.de",
        "server_port": "587",
        "username": "yourmail@provider.de",
        "password": "verysecurepassword",
        "target": "yourmail@provider.de",
        "send_error_msg": false # can be true or false, default true. Determines whether to send error messages via email
    },
    "download_course_ids": [ # course ids to be downloaded
        25685,
        27288,
        23569
    ],
    "download_public_course_ids": [ # courses that you can open without being enrolled, see public-courses.md
        123
    ],
    "options_of_courses": { # further options for the courses that are downloaded. 
        "27288": {
            "original_name": "Netzsicherheit 2 (141243-SoSe20)", # original name of the course. This is optional
            "overwrite_name_with": "NetzSec 2", # folder name of the downloaded course
            "create_directory_structure": true, # can be true or false. Determines whether to create subfolders within the folder of a course.
            "download_open_quiz_attempts": false # can be true or false. For this course, it takes the place of the option with the same name below. Without it, the course follows that option.
        },
        "23569": {
            "original_name": "Einf\u00fchrung in die Kryptographie (141022-WiSe19/20)",
            "overwrite_name_with": "EK 2",
            "create_directory_structure": true
        },
        "26528": {
            "original_name": "Deep Learning (150332-SoSe20)",
            "overwrite_name_with": "Deep Learning",
            "create_directory_structure": true
        },
        "26505": {
            "original_name": "Boolesche Funktionen mit Anwendungen in der Kryptographie (150357-SoSe20)",
            "overwrite_name_with": "BF",
            "create_directory_structure": true
        },
        "26398": {
            "original_name": "Quantenalgorithmen (150318-SoSe20)",
            "overwrite_name_with": "Quantenalgorithmen",
            "create_directory_structure": true
        },
        "25685": {
            "original_name": "Diskrete Mathematik II und Einf\u00fchrung in die theoretische Informatik (150310-SS 2020)",
            "overwrite_name_with": "Dima 2",
            "create_directory_structure": false
        }
    },
    "download_submissions": true, # can be true or false. Determines whether the files of your submissions and feedback files are being downloaded. Submitted texts, feedback comments and the grade also need "download_descriptions". Teachers see a view, and the activity may count as completed. This is logged again only after the activity changed. See cookies.md
    "download_descriptions": true, # can be true or false. Determines whether descriptions of moodle sections are being downloaded, with the pictures and files inside.
    "download_links_in_descriptions": true, # can be true or false. Determines whether links in the descriptions of moodle sections are being downloaded, also the pictures and files of Moodle inside.
    "download_linked_files": true, # can be true or false. If there is a link to an external file, this option determines whether this file is downloaded.
    "download_also_with_cookie": true, # can be true of false. Whether to download files that require a browser cookie from links in descriptions. Links to Moodle pages are never opened.
    "download_lti_and_log_view": false, # can be true or false, default false. Downloads videos of external tools (LTI, for example Opencast). Teachers see a view, and the activity may count as completed. See cookies.md
    "download_kalvidres_and_log_view": false, # the same for Kaltura videos. Teachers see a view, and the activity may count as completed.
    "download_helixmedia_and_log_view": false, # the same for Helix Media videos. Teachers see a view, and the activity may count as completed.
    "download_domains_whitelist": [ # if "download_linked_files" is _true_, this options allows for specifying which domains to whitelist 
         "ruhr-uni-bochum.de",
         "sciebo.de",
         "rub.de"
    ],
    "download_domains_blacklist": [ # if "download_linked_files" is 'true', this options allows for specifying which domains to blacklist
         "youtube.com",
         "twitch.tv"
    ],
    "download_databases": true,  # can be true or false. Determines whether databases are being downloaded. 
    "download_lessons": true, # can be true or false, default false. Determines whether lessons are being downloaded: of each lesson you have started, the pages you have reached, and a page "(feedback)" with your answers in all attempts and the feedback to them. The grade also needs "download_descriptions". Teachers see a view, and the activity may count as completed. This is logged again only after the activity changed. See cookies.md
    "download_all_lesson_pages": false, # can be true or false, default false. Only has an effect if "download_lessons" is true. Example: you started a lesson with 10 pages and stopped at page 4. With false, only the pages you have reached are saved, and the others follow as you go on. With true, the whole lesson is saved. Teachers then also see views of pages you never opened, the activity may count as completed, and these pages can give away answers to questions you have not worked on yet. Lessons you never started are not saved either way. See cookies.md
    "download_forums": true,
    "download_quizzes": true, # can be true or false, default false. Determines whether your quiz attempts are being downloaded. An attempt arrives after it is finished (for open ones see download_open_quiz_attempts), and only if the teacher allows you to review it. It has all pictures and the feedback that your teacher shows. If your teacher shows more later, for example after the quiz has closed, the saved page is replaced, and if the teacher shows less again, the complete page stays. If the attempt itself changes meanwhile, for example through a new grade, the page with less replaces it, and the complete one is kept as an old version, usually with the ending `_old`. Limits: a page that an older version of Moodle-DL saved is replaced only after the attempt itself changes, for example through a new grade, because nothing tells what it shows. Formulas appear as their source text, like `\(x^2\)`, because a saved page runs no scripts. A picture that lies behind a text, as its background, becomes a link beside the text. What a drawing (SVG) or a formula would load from another server becomes a link after it, and so does a picture that only serves as its mask or pattern. A drawing can lose its colours if its styles can not be checked safely. The same holds for lessons.
    "download_open_quiz_attempts": false, # can be true or false, default false. Only has an effect if "download_quizzes" is true. Also saves attempts that are still open, with the questions and your answers so far, in every run. Each run that finds new saved answers keeps the page from before as an old version, usually with the ending `_old`. Risk: if the time of an attempt is over, Moodle can hand it in because Moodle-DL reads it. Moodle-DL avoids this, but can not rule it out: a teacher can change the time during a run. An attempt that is handed in stays handed in. Attempts with less than ten minutes left are left out, and also all open attempts of a course that has an exam with the Safe Exam Browser. The same holds for a quiz with an access rule that does not come with Moodle (a plugin of your university), and for its whole course while the quiz can not be opened. Teachers can see two more entries "access prevented" for such an exam, see cookies.md. Can also be set for one course in "options_of_courses".
    "download_workshops": true,
    "download_books": true,
    "download_ims_packages": true, # can be true or false, default true. Determines whether website packages (IMS content packages) are being downloaded: learning material that a teacher uploads as a small website. The description of a package also needs "download_descriptions". The files that a teacher attaches to the description need "download_descriptions" or "download_links_in_descriptions". With false, the description is not saved either, even if the course page shows it.
    "download_calendars": true,
    "send_token_unencrypted_to": [], # default empty. Servers without encryption that get your token, for example ["files.uni.example"]. Only needed if your Moodle has https, but lists files at another server with http. Otherwise Moodle-DL refuses these files and names the server. Dangerous: others in the same network can read the token, and with it they can see your courses, grades and messages, and act in your name. They could also replace the files. Only exactly these servers are allowed, with their port if it is a special one. Redirects and cookies stay refused. If another account logs in, or nobody knows whose the login before was, for example after a log out, Moodle-DL empties the list. A new login of the same account keeps it.
    "restricted_filenames": false, # can be true or false. Restricts characters in filenames to the ASCII charset. If false, Unicode characters U+29F8 "⧸" (BIG SOLIDUS), U+29F9 "⧹" (BIG REVERSE SOLIDUS), U+2026 "…" (HORIZONTAL ELLIPSIS), U+FF1F "？" (FULLWIDTH QUESTION MARK) and U+FF1A "：" (FULLWIDTH COLON) will be used in place of "/", "\" (or "\\"), "...", "?" and ":" in file paths, and other Unicode within course/module/content titles will not be replaced. 
    "yt_dlp_options": { # further options for the YouTube downloader. 
        "noplaylist": true # can be true or false. If a link points to a YouTube playlist, this option determines whether to download the whole playlist. 
    },
    "exclude_file_extensions": [ # specifies which files to be not downloaded by the moodle downloader, with or without a leading dot, upper and lower case are the same
        "png",
        "mkv"
    ],
    "max_file_size": 1000000, # max size in bytes of a internal moodle file, that should be downloaded and notified about. Files that are bigger than that, are ignored. (example is 1mb) This does not affect external files.
    "video_passwords": { # ?
        "ruhr-uni-bochum.sciebo.de": [
            "test",
            "password"
        ],
        "secret.service.fbi": "12345"
    },
    "external_file_downloaders" : { # for a given domain, you can specify a command here that downloads the links to web pages of this domain. %U is a placeholder for the url. No shell runs the command. See external-downloaders.md
        "bbb.rub.de" : "bbb-dl --add-webcam %U",
        "bbb-cluster.di.unito.it": "curl -L -O --globoff %U"
    }
}
```
