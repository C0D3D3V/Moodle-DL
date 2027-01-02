"""
Every option of config.json: its kind, its default and what it does. The defaults of the program, the reference in
docs/user/configuration.md and docs/config.schema.json come from here (scripts/config_reference.py writes both files).
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from moodle_dl.config_kinds import (
    Fields,
    Identifier,
    ListOf,
    MapOf,
    Nothing,
    OneOf,
    Option,
    Risk,
    Switch,
    Text,
    WholeNumber,
)
from moodle_dl.language import LANGUAGES, SYSTEM_LANGUAGE
from moodle_dl.types import VIEW_LOGGING_MODS, VIEW_LOGGING_WARNING

_LOGGED_ONCE_MORE_AFTER_A_CHANGE = (
    f'{VIEW_LOGGING_WARNING}. This is logged again only after the activity changed. See [cookies](cookies.md).'
)
_LIMITS_OF_SAVED_PAGES = (
    'Formulas and some pictures look different than in Moodle, and pictures, sounds and videos of other websites load'
    ' from there when you open the page, see [saved pages of quizzes and lessons](#saved-pages-of-quizzes-and-lessons).'
)
_RISK_OF_OPEN_ATTEMPTS = 'Risk: if the time of an attempt is over, Moodle can hand it in because Moodle-DL reads it.'


@dataclass(frozen=True)
class OptionGroup:
    "Options that stand together in the reference"

    title: str
    options: tuple[Option, ...]
    intro: str = ''


def view_logging_option(mod: str) -> str:
    "The key in config.json that allows downloads of this activity type to log a view."
    return f'download_{mod}_and_log_view'


_COURSE_IDS = ListOf(Identifier(), 'course ids', can_be_split=True)
_SERVERS = ListOf(Text(), 'server names', can_be_split=True)
_SEE_LISTS_OF_WEBSITES = 'see [linked files](linked-files.md#whitelist-and-blacklist)'
_NAME = Text(can_be_a_number=True)
_PASSWORDS = OneOf((_NAME, ListOf(_NAME, 'passwords')))

LOGIN = OptionGroup(
    'Login',
    intro=(
        'Moodle-DL writes these options when you log in. A log out removes `token`, `privatetoken`, `userid` and'
        ' `version`.'
    ),
    options=(
        Option('moodle_domain', Text(), 'The server of your Moodle, for example `"moodle.example.org"`.', since='1.0'),
        Option('moodle_path', Text(), 'The part of the address behind the server, for example `"/m/"`.', since='1.0'),
        Option(
            'use_http',
            Switch(),
            'With `true`, http without encryption is used instead of https.',
            False,
            since='2.2.0.0',
        ),
        Option('token', Text(), 'Proves to your Moodle that you are logged in.', is_secret=True, since='1.0'),
        Option('privatetoken', Text(), 'Gets the cookies of your Moodle.', is_secret=True, since='2.0'),
        Option(
            'userid',
            Identifier(),
            'Your number in Moodle. Only some Moodles need it by hand, see [user id and'
            ' version](userid-and-version.md).',
            since='2.2.0.0',
        ),
        Option('version', Identifier(), 'The version of your Moodle. See `userid`.', since='2.2.0.0'),
        Option(
            'moodle_moved_from',
            Text(),
            'The old address of your Moodle. Normally missing. Written if you say that your Moodle has moved, or if'
            ' only http or `www.` changes, and removed by the next run.',
            since='2.4.0',
            is_read_elsewhere=True,
        ),
    ),
)

COURSE_OPTIONS = Fields(
    (
        Option(
            'original_name',
            _NAME,
            'The name of the course in Moodle when its options were saved first. It is not needed.',
            since='1.6',
        ),
        Option(
            'overwrite_name_with',
            OneOf((_NAME, Nothing())),
            'Your own name for the course. Its folder gets this name too.',
            default_in_words='the name in Moodle',
            since='1.6',
            must_be_readable=True,
        ),
        Option(
            'create_directory_structure',
            Switch(),
            'With `false`, the folder of the course has no subfolders.',
            True,
            since='1.6',
            must_be_readable=True,
        ),
        Option(
            'excluded_sections',
            ListOf(Identifier(), 'section ids', can_be_split=True),
            'These sections of the course are not downloaded. Moodle is not asked for your submissions, lessons, quiz'
            ' attempts, workshops, database entries and forum posts in them, so teachers see no view of them either.'
            ' For an exam with the Safe Exam Browser, Moodle can still log a refused access, because it gives the list'
            ' of quizzes only for the whole course. What is already saved stays. A subsection is a section of its own'
            ' and has to be excluded too. If a teacher hides an excluded section but makes an activity in it available,'
            ' Moodle does not say that it belongs to the section, so it is still read. The window and the wizard show'
            ' the sections with their ids.',
            [],
            since='2.2.1.3',
            must_be_readable=True,
        ),
        Option(
            'download_open_quiz_attempts',
            Switch(),
            'For this course, it takes the place of the option with the same name for all courses. Only has an effect'
            ' if `download_quizzes` is `true`.'
            f' **{_RISK_OF_OPEN_ATTEMPTS}** The option for all courses has the details.',
            default_in_words='as for all courses',
            since='2.4.0',
            needs_permission=Risk.HANDED_IN,
            only_with='download_quizzes',
        ),
    )
)

COURSES = OptionGroup(
    'Courses',
    options=(
        Option(
            'course_filter_mode',
            Text(('whitelist', 'blacklist')),
            'Which list of courses counts, see [the choice of courses](#if-the-choice-of-courses-cannot-be-read).',
            'blacklist',
            since='2.4.0',
            must_be_readable=True,
        ),
        Option(
            'download_course_ids',
            _COURSE_IDS,
            'With the mode `"whitelist"`, only these courses are downloaded.',
            [],
            since='1.4',
            must_be_readable=True,
        ),
        Option(
            'dont_download_course_ids',
            _COURSE_IDS,
            'With the mode `"blacklist"`, these courses are not downloaded.',
            [],
            since='1.0',
            must_be_readable=True,
        ),
        Option(
            'download_public_course_ids',
            _COURSE_IDS,
            'Courses that you can open without being enrolled, see [public courses](public-courses.md).',
            [],
            since='2.1.1.3',
        ),
        Option(
            'options_of_courses',
            MapOf(COURSE_OPTIONS),
            'Further options for single courses. Each key is the id of a course, for example `"27288"`.',
            {},
            since='1.6',
            must_be_readable=True,
        ),
    ),
)

CONTENT = OptionGroup(
    'What is downloaded',
    options=(
        Option(
            'download_descriptions',
            Switch(),
            'The texts of activities and sections as Markdown files, with the pictures and files inside.',
            False,
            since='1.7',
        ),
        Option(
            'download_links_in_descriptions',
            Switch(),
            'What the descriptions link to, also the pictures and files of Moodle inside.',
            False,
            since='2.0',
        ),
        Option('download_books', Switch(), 'The pages of books.', False, since='2.3.5'),
        Option(
            'download_ims_packages',
            Switch(),
            'Website packages (IMS content packages): learning material that a teacher uploads as a small website.',
            True,
            more=(
                'The description of a package also needs `download_descriptions`. The files that a teacher attaches'
                ' to the description need `download_descriptions` or `download_links_in_descriptions`. With'
                ' `false`, the description is not saved either, even if the course page shows it.'
            ),
            since='2.4.0',
        ),
        Option('download_forums', Switch(), 'The posts of forums and their attachments.', False, since='2.1.1.0'),
        Option('download_databases', Switch(), 'The entries of databases.', False, since='1.9'),
        Option('download_workshops', Switch(), 'The submissions and assessments of workshops.', False, since='2.2.0.8'),
        Option('download_calendars', Switch(), 'The dates of the course calendar.', False, since='2.3.5'),
        Option(
            'download_quizzes',
            Switch(),
            'Your quiz attempts, with all pictures and the feedback that your teacher shows. An attempt arrives after'
            ' it is finished, and only if the teacher allows you to review it. For open ones see'
            ' `download_open_quiz_attempts`.',
            False,
            more=(
                'If your teacher shows more later, for example after the quiz has closed, the saved page is'
                ' replaced. If the teacher shows less again, the complete page stays. If the attempt itself changes'
                ' meanwhile, for example through a new grade, the page with less replaces it, and the complete one'
                ' is kept as an old version, usually with the ending `_old`. A page that an older version of'
                ' Moodle-DL saved is replaced only after the attempt itself changes, because nothing tells what it'
                ' shows.'
                f' {_LIMITS_OF_SAVED_PAGES}'
            ),
            since='2.2.0.2',
        ),
        Option(
            'download_open_quiz_attempts',
            Switch(),
            'Also saves attempts that are still open. Only has an effect if `download_quizzes` is `true`.'
            f' **{_RISK_OF_OPEN_ATTEMPTS}**',
            False,
            more=(
                'Every run saves the questions and your answers so far. Each run that finds new saved answers keeps'
                ' the page from before as an old version, usually with the ending `_old`. Moodle-DL avoids that an'
                ' attempt is handed in, but can not rule it out: a teacher can change the time during a run. An'
                ' attempt that is handed in stays handed in. Attempts with less than ten minutes left are left out,'
                ' and also all open attempts of a course that has an exam with the Safe Exam Browser. The same'
                ' holds for a quiz with an access rule that does not come with Moodle (a plugin of your'
                ' university), and for its whole course while the quiz can not be opened. Teachers can see two more'
                ' entries "access prevented" for such an exam, see [cookies](cookies.md). Can also be set for one'
                ' course in `options_of_courses`.'
            ),
            since='2.4.0',
            needs_permission=Risk.HANDED_IN,
            only_with='download_quizzes',
        ),
    ),
)

SEEN_BY_TEACHERS = OptionGroup(
    'What teachers can notice',
    intro=(
        f'**{VIEW_LOGGING_WARNING}.** These downloads are only possible in a way that Moodle logs, so they are all'
        ' off by default. [Cookies](cookies.md) explains what exactly is logged, and when.'
    ),
    options=(
        Option(
            'download_submissions',
            Switch(),
            'The files of your submissions and the feedback files. Submitted texts, feedback comments and the grade'
            f' also need `download_descriptions`. {_LOGGED_ONCE_MORE_AFTER_A_CHANGE}',
            False,
            since='1.2',
            needs_permission=Risk.SEEN_BY_TEACHERS,
        ),
        Option(
            'download_lessons',
            Switch(),
            'Of each lesson you have started, the pages you have reached, and a page `(feedback)` with your answers in'
            ' all attempts and the feedback to them. The grade also needs `download_descriptions`.'
            f' {_LOGGED_ONCE_MORE_AFTER_A_CHANGE}',
            False,
            more=(
                'What the page `(feedback)` can not have stands in'
                ' [your answers and the feedback](cookies.md#your-answers-and-the-feedback).'
                f' {_LIMITS_OF_SAVED_PAGES}'
            ),
            since='2.2.0.8',
            needs_permission=Risk.SEEN_BY_TEACHERS,
        ),
        Option(
            'download_all_lesson_pages',
            Switch(),
            'Also the pages of started lessons that you have not reached yet. Only has an effect if'
            ' `download_lessons` is `true`. Teachers then also see views of pages you never opened, and the'
            ' activity may count as completed.',
            False,
            more=(
                'Example: you started a lesson with 10 pages and stopped at page 4. With `false`, only the pages'
                ' you have reached are saved, and the others follow as you go on. With `true`, the whole lesson is'
                ' saved. Teachers then also see views of pages you never opened, and these pages can give away'
                ' answers to questions you have not worked on yet. Lessons you never started are not saved either'
                ' way.'
            ),
            since='2.4.0',
            needs_permission=Risk.SEEN_BY_TEACHERS,
            only_with='download_lessons',
        ),
        *(
            Option(
                view_logging_option(mod),
                Switch(),
                f'{content[0].upper()}{content[1:]}. {VIEW_LOGGING_WARNING}. The page is opened only once per'
                ' activity.',
                False,
                since='2.4.0',
                needs_permission=Risk.SEEN_BY_TEACHERS,
            )
            for mod, content in VIEW_LOGGING_MODS.items()
        ),
    ),
)

LINKS = OptionGroup(
    'Links, videos and other websites',
    options=(
        Option(
            'download_linked_files',
            Switch(),
            'Files and videos on other websites that a course links to, see [linked files](linked-files.md).',
            False,
            since='1.9',
        ),
        Option(
            'download_domains_whitelist',
            _SERVERS,
            'If it is not empty, only linked files of these websites and their subdomains are downloaded. Needs'
            f' `download_linked_files`, {_SEE_LISTS_OF_WEBSITES}.',
            [],
            since='1.9',
            must_be_readable=True,
        ),
        Option(
            'download_domains_blacklist',
            _SERVERS,
            'Linked files of these websites and their subdomains are not downloaded. Needs `download_linked_files`,'
            f' {_SEE_LISTS_OF_WEBSITES}.',
            [],
            since='1.9',
            must_be_readable=True,
        ),
        Option(
            'download_also_with_cookie',
            Switch(),
            'Files behind links in descriptions that open only in a logged in browser. Links to Moodle pages are never'
            ' opened.',
            False,
            since='2.0.9.8',
        ),
        Option(
            'yt_dlp_options',
            Fields(
                (
                    Option(
                        'ffmpeg_location',
                        OneOf((Text(), Nothing())),
                        'The folder or the program of ffmpeg, see [Install ffmpeg](ffmpeg.md).',
                    ),
                ),
                has_foreign_keys=True,
            ),
            'Further options for yt-dlp, which downloads the videos, see [yt-dlp options](yt-dlp-options.md).',
            {},
            more=(
                'With `"noplaylist": true`, a link to one video of a YouTube playlist does not download the whole'
                ' playlist.'
            ),
            since='2.2.2.0',
            is_read_elsewhere=True,
        ),
        Option(
            'video_passwords',
            MapOf(_PASSWORDS),
            'For each website a password or a list of passwords, see [links with a'
            ' password](password-protected-links.md).',
            {},
            is_secret=True,
            since='2.3.0.0',
        ),
        Option(
            'external_file_downloaders',
            MapOf(Text()),
            'For each website a command that downloads the links to its web pages. `%U` stands for the address. No'
            ' shell runs the command, see [external programs](external-downloaders.md).',
            {},
            since='2.2.0.2',
            is_read_elsewhere=True,
        ),
    ),
)

LEFT_OUT_FILES = OptionGroup(
    'Files that are left out',
    options=(
        Option(
            'exclude_file_extensions',
            OneOf((ListOf(_NAME), Text())),
            'Files with these endings are not downloaded, see [file extensions](exclude-file-extensions.md). With or'
            ' without a dot, upper and lower case are the same.',
            [],
            since='2.2.0.1',
            must_be_readable=True,
        ),
        Option(
            'max_file_size',
            WholeNumber(),
            'In bytes, for example `1000000` for 1 MB. Files of Moodle that are as big as this or bigger are not'
            ' downloaded, and no notification names them. `0` means no limit. This does not affect files on other'
            ' websites.',
            0,
            since='2.3.2.4',
            must_be_readable=True,
        ),
        Option(
            'always_skip_files',
            ListOf(Text()),
            'Files that no run downloads, see [files that are always skipped](#files-that-are-always-skipped).',
            [],
            since='2.4.0',
            must_be_readable=True,
        ),
    ),
)

PLACES = OptionGroup(
    'Folders and names',
    options=(
        Option(
            'download_path',
            Text(),
            'The folder for the downloaded files.',
            default_in_words='the folder of `config.json`',
            since='2.3.1.5',
            must_be_readable=True,
        ),
        Option(
            'misc_files_path',
            Text(),
            'The folder for the files that Moodle-DL needs itself, like `moodle_state.db` and `Cookies.txt`.',
            default_in_words='the folder of `config.json`',
            since='2.3.1.5',
            must_be_readable=True,
        ),
        Option(
            'restricted_filenames',
            Switch(),
            'With `true`, names of files and folders have only simple characters (ASCII).',
            False,
            more=(
                'With `false`, only characters that a file name can not have are replaced by similar ones:'
                ' `/` by `⧸` (U+29F8), `\\` by `⧹` (U+29F9), `...` by `…` (U+2026), `?` by `？` (U+FF1F)'
                ' and `:` by `：` (U+FF1A). All other characters in the titles of courses, activities and contents'
                ' stay.'
            ),
            since='2.0.9',
            must_be_readable=True,
        ),
        Option(
            'write_link',
            Switch(),
            'Saves each link as a shortcut file that fits your system.',
            True,
            since='2.3.1.5',
        ),
        Option('write_url_link', Switch(), 'Also saves shortcut files for Windows.', False, since='2.3.1.5'),
        Option('write_webloc_link', Switch(), 'Also saves shortcut files for macOS.', False, since='2.3.1.5'),
        Option('write_desktop_link', Switch(), 'Also saves shortcut files for Linux.', False, since='2.3.1.5'),
    ),
)

CONNECTION = OptionGroup(
    'Connection and speed',
    options=(
        Option(
            'max_parallel_api_calls',
            WholeNumber(1, 50),
            'How many questions Moodle gets at the same time.',
            10,
            has_flag=True,
            since='2.4.0',
        ),
        Option(
            'max_parallel_downloads',
            WholeNumber(1, 50),
            'How many files are downloaded at the same time.',
            10,
            has_flag=True,
            since='2.4.0',
        ),
        Option(
            'max_parallel_yt_dlp',
            WholeNumber(1, 32),
            'How many videos are downloaded at the same time, never more than `max_parallel_downloads`. Also limits'
            ' [external programs](external-downloaders.md).',
            5,
            has_flag=True,
            since='2.4.0',
        ),
        Option(
            'download_chunk_size',
            WholeNumber(1, 10 * 1024 * 1024),
            'How many bytes of a file are read at once.',
            102400,
            has_flag=True,
            since='2.4.0',
        ),
        Option(
            'skip_cert_verify',
            Switch(),
            'Does not check the certificate of a server. Dangerous: somebody in the same network can pretend to be your'
            ' Moodle and get your login.',
            False,
            has_flag=True,
            since='2.4.0',
            needs_permission=Risk.WEAKER_CHECK,
        ),
        Option(
            'allow_insecure_ssl',
            Switch(),
            'Allows connections to servers that were not updated for a long time. They are less safe.',
            False,
            has_flag=True,
            since='2.4.0',
            needs_permission=Risk.WEAKER_CHECK,
        ),
        Option(
            'use_all_ciphers',
            Switch(),
            'Allows all encryption methods, also insecure ones. Only needed if the connection fails with an error about'
            ' ciphers.',
            False,
            has_flag=True,
            since='2.4.0',
            needs_permission=Risk.WEAKER_CHECK,
        ),
        Option(
            'verbose',
            Switch(),
            'Writes more details into the log. `--quiet` wins over it.',
            False,
            has_flag=True,
            since='2.4.0',
        ),
        Option(
            'send_token_unencrypted_to',
            _SERVERS,
            'Servers without encryption that get your token, for example `["files.uni.example"]`. **Dangerous:'
            ' others in the same network can read the token, and with it they can see your courses, grades and'
            ' messages, and act in your name.**',
            [],
            more=(
                'Only needed if your Moodle has https, but lists files at another server with http. Otherwise'
                ' Moodle-DL refuses these files and names the server. Others in the same network could also replace'
                ' the files. Only exactly these servers are allowed, with their port if it is a special one.'
                ' Redirects and cookies stay refused. If another account logs in, or nobody knows whose the login'
                ' before was, for example after a log out, Moodle-DL empties the list. A new login of the same'
                ' account keeps it.'
            ),
            since='2.4.0',
            needs_permission=Risk.TOKEN_READABLE,
            is_read_elsewhere=True,
        ),
    ),
)


def _send_error_msg(default: bool) -> Option:
    return Option(
        'send_error_msg',
        Switch(),
        'Also reports failed downloads, courses that are left out and errors that stop a run.',
        default,
    )


CHANNELS: dict[str, Fields] = {
    'telegram': Fields(
        (
            Option('token', Text(), 'The token of your bot.', is_secret=True, is_required=True),
            Option('chat_id', OneOf((Text(), Identifier())), 'The id of your chat with the bot.', is_required=True),
            _send_error_msg(True),
        )
    ),
    'discord': Fields(
        (
            Option(
                'webhook_urls',
                ListOf(Text(), 'addresses'),
                'The webhooks of your channels. Other services work too if they understand the same messages.',
                is_secret=True,
                is_required=True,
            ),
            _send_error_msg(False),
        )
    ),
    'mail': Fields(
        (
            Option('sender', Text(), 'The address that sends the mails.', is_required=True),
            Option('server_host', Text(), 'The SMTP server of your mail provider.', is_required=True),
            Option('server_port', Identifier(), 'The port of this server, usually 587.', is_required=True),
            Option('username', _NAME, 'Your user name at this server.', ''),
            Option('password', _NAME, 'Your password at this server.', '', is_secret=True),
            Option('target', Text(), 'The address that gets the mails.', is_required=True),
            _send_error_msg(True),
        )
    ),
    'ntfy': Fields(
        (
            Option(
                'topic',
                _NAME,
                'The name of your topic. Everybody who knows it can read the messages.',
                is_secret=True,
                is_required=True,
            ),
            Option(
                'server',
                OneOf((Text(), Nothing())),
                'The address of the ntfy server. Empty for the default one.',
                'https://ntfy.sh/',
            ),
            _send_error_msg(False),
        )
    ),
    'xmpp': Fields(
        (
            Option('sender', Text(), 'The address (JID) that sends the messages.', is_required=True),
            Option('password', _NAME, 'The password of the sender.', '', is_secret=True),
            Option('target', Text(), 'The address (JID) that gets the messages.', is_required=True),
            _send_error_msg(True),
        )
    ),
}

_CHANNEL_OPTIONS = (
    Option('telegram', CHANNELS['telegram'], 'Messages by a Telegram bot, see [Telegram](telegram.md).', since='1.7'),
    Option('discord', CHANNELS['discord'], 'Messages in Discord.', since='2.3.2.3'),
    Option('mail', CHANNELS['mail'], 'Messages by mail.', since='1.0'),
    Option('ntfy', CHANNELS['ntfy'], 'Messages by ntfy.', since='2.3.12'),
    Option('xmpp', CHANNELS['xmpp'], 'Messages by XMPP (Jabber).', since='2.1.1.8'),
)

NOTIFICATIONS = OptionGroup(
    'Language and notifications',
    intro=(
        'In the window they are under **Settings** (language) and under **Notifications**. What a paused channel'
        ' is, and what `send_error_msg` reports, stands in [Notifications](#notifications).'
    ),
    options=(
        Option(
            'language',
            Text((SYSTEM_LANGUAGE, *LANGUAGES)),
            'The language of the window, of the notifications and of the saved pages of calendar events. Events'
            ' that are already saved keep their language. Every other language gives English.',
            SYSTEM_LANGUAGE,
            since='2.4.0',
            is_read_elsewhere=True,
        ),
        Option(
            'system_language',
            Text(tuple(LANGUAGES)),
            'The language that the window or the wizard last used for `"system"`. Runs of cron or Docker do not'
            ' know the language of your computer, so they use this one. Without it, they use the language of their'
            ' environment, or else English.',
            default_in_words='written by Moodle-DL',
            since='2.4.0',
            is_read_elsewhere=True,
        ),
        Option(
            'complete_lists_in_notifications',
            Switch(),
            'With `false`, a long list ends with "and 12 more" and a run sends one message about new files. With'
            ' `true`, every file is named, in as many messages as it takes.',
            False,
            since='2.4.0',
        ),
        Option(
            'complete_texts_in_notifications',
            Switch(),
            'With `false`, the text of a post, description or page is only sent if it is the only news, up to 1500'
            ' characters (ntfy 500). With `true`, these texts are always sent, and only cut after 300,000'
            ' characters, about 100 pages.',
            False,
            since='2.4.0',
        ),
        *_CHANNEL_OPTIONS,
        Option(
            'paused_notifications',
            Fields(_CHANNEL_OPTIONS),
            'The settings of paused channels. Nothing is sent there.',
            {},
            since='2.4.0',
        ),
    ),
)

OTHERS = OptionGroup(
    'Other options',
    options=(
        Option(
            'post_sync_command',
            Text(),
            'A command that Moodle-DL runs after each run that brought something new, for example for a backup or a'
            ' history with git, see [a command after the download](history.md). No shell runs it. Dangerous with a'
            ' command that you do not know, because it may do all that you may do. After a [damaged'
            ' file](#if-configjson-cannot-be-read) was replaced, it is off.',
            default_in_words='no command',
            needs_permission=Risk.STARTS_A_PROGRAM,
            is_read_elsewhere=True,
            since='2.4.0',
        ),
        Option(
            'sentry_dsn',
            Text(),
            'The address (DSN) of your own Sentry project that receives error reports. It looks like'
            ' `"https://PUBLIC_KEY@SENTRY_HOST/PROJECT_ID"`.',
            more=(
                'A report holds the error, the log lines before it and the name of your computer. The tokens and'
                ' cookies that Moodle-DL knows are censored. Arguments and output of your own programs are not in it.'
            ),
            since='1.0',
            is_read_elsewhere=True,
        ),
        Option(
            'switched_off_after_damage',
            # switched_off.py reads it. A newer version can write more into it.
            Fields((), has_foreign_keys=True),
            'A note of Moodle-DL, you never have to write it. After a [damaged file](#if-configjson-cannot-be-read) was'
            ' replaced, it says what is off now. It switches nothing on. Normally it is missing.',
            default_in_words='written by Moodle-DL',
            since='2.4.0',
        ),
        Option(
            '$schema',
            Text(),
            'Lets an editor check the file, see [Check the file in an editor](#check-the-file-in-an-editor). Moodle-DL'
            ' ignores it.',
            since='2.4.0',
        ),
    ),
)

GROUPS = (
    LOGIN,
    COURSES,
    CONTENT,
    SEEN_BY_TEACHERS,
    LINKS,
    LEFT_OUT_FILES,
    PLACES,
    CONNECTION,
    NOTIFICATIONS,
    OTHERS,
)

CONFIG = Fields(tuple(option for group in GROUPS for option in group.options))
RUN_OPTIONS = tuple(option for option in CONFIG.options if option.has_flag)


def keys_of_permissions(options: Fields, *risks: Risk) -> tuple[str, ...]:
    """
    @param risks: Without one, all options that need a permission
    @return: Sorted by risk, then as in the schema. The log names them in this order.
    """
    return tuple(
        option.key
        for risk in Risk
        for option in options.options
        if option.needs_permission is risk and (not risks or risk in risks)
    )


# Older versions read them. The value is the name of today, None if there is no such option any more.
FORMER_KEYS: Mapping[str, str | None] = {
    'videopasswords': 'video_passwords',
    'youtube_dl_options': 'yt_dlp_options',
    'filename_character_map': None,
}
# Only the answer to a question of an old wizard, so the user has nothing to do.
KEY_OF_AN_OLD_WIZARD = 'do_not_ask_to_save_userid_and_version'


def describe_former_keys(settings: Mapping[str, Any]) -> Iterator[str]:
    "Never with a value, because it can be a password."
    for key, name_of_today in FORMER_KEYS.items():
        if key in settings:
            advice = f' Its name is {name_of_today} now.' if name_of_today else ''
            yield f'{key} in config.json has no effect any more.{advice}'


def to_json_schema() -> dict[str, Any]:
    "For editors and for programs that change config.json. Keys that it does not list are allowed."
    return {
        '$schema': 'http://json-schema.org/draft-07/schema#',
        'title': 'config.json of Moodle-DL',
        **CONFIG.to_json_schema(),
    }
