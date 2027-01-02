import hashlib
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from moodle_dl.error_text import describe_error
from moodle_dl.file_naming import FileNaming, clean_section_name

# Activity types (modname) that can only be downloaded through a page that logs a view, and what they contain.
VIEW_LOGGING_MODS = {
    'lti': 'videos of external tools (LTI, for example Opencast)',
    'kalvidres': 'Kaltura videos',
    'helixmedia': 'Helix Media videos',
}

# The label of every option whose downloads log a view.
VIEW_LOGGING_WARNING = 'Teachers see a view, and the activity may count as completed'

# The hint beside the option for open quiz attempts, the same in all front ends
OPEN_ATTEMPTS_WARNING = (
    'Risk: if the time of an attempt is over, Moodle can hand it in because Moodle-DL reads it.'
    ' Moodle-DL avoids this, but can not rule it out.'
)

# Section ids that are not from Moodle. An entry with SECTION_ID_WITH_INSTANCE_ID can also be from Moodle, see
# File.has_instance_id.
SECTION_ID_WITH_INSTANCE_ID = -1
SECTION_ID_OF_EVENTS = -2
SECTION_ID_OFF_COURSE_PAGE = -3
SECTION_NAME_OFF_COURSE_PAGE = '{} not on main page'

# Between the names of a section and its subsection, for people
SEPARATOR_OF_SECTIONS = ' / '


def is_section_excluded(section_id: int, excluded_section_ids: list[int]) -> bool:
    if section_id == SECTION_ID_OFF_COURSE_PAGE:
        return SECTION_ID_WITH_INSTANCE_ID in excluded_section_ids or SECTION_ID_OFF_COURSE_PAGE in excluded_section_ids
    return section_id in excluded_section_ids


def hash_text(text: str) -> str:
    return hashlib.sha1(text.encode('utf-8')).hexdigest()


# The hash of an HTML file that has everything. Otherwise ResultBuilder hashes the names of the parts it has.
HASH_OF_COMPLETE_HTML = hash_text('')


class File:
    def __init__(
        self,
        module_id: int,
        section_name: str,
        section_id: int,
        module_name: str,
        content_filepath: str,
        content_filename: str,
        content_fileurl: str,
        content_filesize: int,
        content_timemodified: int,
        module_modname: str,
        content_type: str,
        content_isexternalfile: bool,
        saved_to: str = '',
        time_stamp: int = 0,
        modified: int = 0,
        moved: int = 0,
        deleted: int = 0,
        notified: int = 0,
        file_hash: str = None,
        file_id: int = None,
        old_file_id: int = None,
        parent_section_name: str = '',
    ):
        self.file_id = file_id

        self.module_id = module_id
        self.section_name = section_name
        self.section_id = section_id
        # Only for a file in a subsection
        self.parent_section_name = parent_section_name
        self.module_name = module_name

        self.content_filepath = content_filepath
        self.content_filename = content_filename
        self.content_fileurl = content_fileurl
        self.content_filesize = content_filesize
        self.content_timemodified = 0
        if content_timemodified is not None:
            self.content_timemodified = int(content_timemodified)

        self.module_modname = module_modname
        self.content_type = content_type

        if isinstance(content_isexternalfile, bool):
            self.content_isexternalfile = content_isexternalfile
        else:
            if content_isexternalfile == 1:
                self.content_isexternalfile = True
            else:
                self.content_isexternalfile = False

        self.saved_to = saved_to

        self.time_stamp = time_stamp

        if modified == 1:
            self.modified = True
        else:
            self.modified = False

        if moved == 1:
            self.moved = True
        else:
            self.moved = False

        if deleted == 1:
            self.deleted = True
        else:
            self.deleted = False

        if notified == 1:
            self.notified = True
        else:
            self.notified = False

        self.hash = file_hash
        # Hash and size of the same text at the former addresses of the Moodle, for a text that Moodle lists now
        self.texts_before_a_move: list[tuple[str | None, int]] = []

        # For text label
        self.text_content = None

        # For Created HTML-Files like Quizzes
        self.html_content = None

        # When the oldest part was created that was left out of an HTML file on purpose (Unix seconds)
        self.oldest_omitted_part = None
        # Whether another time with the same text is no change
        self.ignores_time = False
        # Tells of a file of the archive whether it is the same page and shows at least as much. Then it stays, unless
        # the time differs.
        self.is_as_complete: Callable[[File], bool] | None = None
        # Under these names, the archive can hold an earlier version of the file
        self.former_filenames = ()
        # An embedded file belongs to a text that is saved only if the user wants descriptions
        self.has_optional_text = False
        # Moodle did not list the file, so it can be gone. Then this is no failure.
        self.may_be_gone = False
        # The old version is an error message of Moodle that was saved under the name of the file.
        self.replaces_error_answer = False
        # For an entry whose saved file is such a message: another entry has its own file at the same path.
        self.is_other_file_at_path = False
        # For the same entry: Moodle did not have the file lately.
        self.waits_for_moodle = False

        # The row of a file that Moodle lists only once and that did not arrive yet
        self.pending_id = None

        # The path of old_file contains a former name of the activity.
        self.has_renamed_activity = False
        # For a deleted intro: Moodle lists it at another place.
        self.is_saved_again = False
        # A copy of an entry, because Moodle did not list the file
        self.is_only_in_archive = False

        # To manage the corresponding moved or changed files
        self.old_file = None
        self.new_file = None

        self.old_file_id = old_file_id

    def getMap(self) -> {str: str}:
        return {
            'file_id': self.file_id,
            'module_id': self.module_id,
            'section_name': self.section_name,
            'section_id': self.section_id,
            'parent_section_name': self.parent_section_name,
            'module_name': self.module_name,
            'content_filepath': self.content_filepath,
            'content_filename': self.content_filename,
            'content_fileurl': self.content_fileurl,
            'content_filesize': self.content_filesize,
            'content_timemodified': self.content_timemodified,
            'module_modname': self.module_modname,
            'content_type': self.content_type,
            'content_isexternalfile': 1 if self.content_isexternalfile else 0,
            'saved_to': self.saved_to,
            'time_stamp': self.time_stamp,
            'modified': 1 if self.modified else 0,
            'moved': 1 if self.moved else 0,
            'deleted': 1 if self.deleted else 0,
            'notified': 1 if self.notified else 0,
            'hash': self.hash,
            'old_file_id': self.old_file_id,
        }

    @staticmethod
    def fromRow(row):
        return File(
            file_id=row['file_id'],
            module_id=row['module_id'],
            section_name=row['section_name'],
            section_id=row['section_id'],
            parent_section_name=row['parent_section_name'],
            module_name=row['module_name'],
            content_filepath=row['content_filepath'],
            content_filename=row['content_filename'],
            content_fileurl=row['content_fileurl'],
            content_filesize=row['content_filesize'],
            content_timemodified=row['content_timemodified'],
            module_modname=row['module_modname'],
            content_type=row['content_type'],
            content_isexternalfile=row['content_isexternalfile'],
            saved_to=row['saved_to'],
            time_stamp=row['time_stamp'],
            modified=row['modified'],
            moved=row['moved'],
            deleted=row['deleted'],
            notified=row['notified'],
            file_hash=row['hash'],
            old_file_id=row['old_file_id'],
        )

    @property
    def gets_another_place(self) -> bool:
        return bool(self.moved or self.has_renamed_activity)

    @property
    def is_move_to_new_name(self) -> bool:
        "Only the name of the activity is new, so nothing is downloaded, also if the old file is gone."
        return bool(self.moved and self.has_renamed_activity)

    @property
    def section_path(self) -> tuple[str, ...]:
        "The names of the sections the file lies in, the outer one first"
        return tuple(name for name in (self.parent_section_name, self.section_name) if name)

    @property
    def section_title(self) -> str:
        "For people. Entries of older versions have the name of a subsection as Moodle sends it."
        return SEPARATOR_OF_SECTIONS.join(clean_section_name(name) for name in self.section_path)

    @property
    def has_section_name_of_older_version(self) -> bool:
        "Whether it lies in a subsection, and its name still has the tag of Moodle"
        return clean_section_name(self.section_name) != self.section_name

    @property
    def has_instance_id(self) -> bool:
        """
        Whether module_id is no course module id, but the id among the activities of the same type. Such an entry is of
        an activity that was not on the course page, and its id can be the course module id of another activity.
        """
        return self.section_id == SECTION_ID_WITH_INSTANCE_ID and str(self.section_name).endswith(
            SECTION_NAME_OFF_COURSE_PAGE.format('')
        )

    @property
    def activity_key(self) -> tuple[str, int]:
        "Compare this instead of module_id if one of the files is an entry of the archive."
        return ('instance' if self.has_instance_id else 'module', self.module_id)

    @property
    def lacks_parts(self) -> bool:
        """
        Whether a part of this HTML file was missing or old when it was built. Files with `is_as_complete` have a hash
        with another meaning, so ask that function for them.
        """
        return self.content_type == 'html' and self.hash not in (None, HASH_OF_COMPLETE_HTML)

    @property
    def view_logging_mod(self) -> str | None:
        "The modname of an activity whose download opens a Moodle page that logs a view, None for all other files."
        return self.module_modname[len('cookie_mod-') :] if self.content_type == 'cookie_mod' else None

    @property
    def is_optional_description(self) -> bool:
        is_forum_post = self.module_modname == 'forum' and self.content_filename != 'Forum intro'
        return self.content_type == 'description' and not is_forum_post

    INSERT = """INSERT INTO files
            (course_id, course_fullname, module_id, section_name, section_id,
            parent_section_name, module_name, content_filepath, content_filename,
            content_fileurl, content_filesize, content_timemodified,
            module_modname, content_type, content_isexternalfile,
            saved_to, time_stamp, modified, moved, deleted, notified,
            hash, old_file_id)
            VALUES (:course_id, :course_fullname, :module_id,
            :section_name, :section_id, :parent_section_name, :module_name, :content_filepath,
            :content_filename, :content_fileurl, :content_filesize,
            :content_timemodified, :module_modname, :content_type,
            :content_isexternalfile, :saved_to, :time_stamp,
            :modified, :moved, :deleted, :notified,  :hash,
            :old_file_id);
            """

    def __str__(self):
        # A file does not know the rule of its config, and this text is only for the log.
        naming = FileNaming(restricted=False)
        message = 'File ('

        message += f'module_id: {self.module_id}'
        message += f', section_name: "{naming.to_valid_name(self.section_name, is_file=False)}"'
        message += f', parent_section_name: "{naming.to_valid_name(self.parent_section_name, is_file=False)}"'
        message += f', section_id: "{self.section_id}"'
        message += f', module_name: "{naming.to_valid_name(self.module_name, is_file=False)}"'
        message += f', content_filepath: {self.content_filepath}'
        valid_content_filename = naming.to_valid_name(self.content_filename, is_file=True)
        if len(valid_content_filename) > 256:
            message += (
                f', content_filename (longer then 256 chars): "{valid_content_filename[:200]}[...]'
                + f'{valid_content_filename[-50:]}"'
            )
        else:
            message += f', content_filename: "{valid_content_filename}"'
        # Moodle can send values of any type.
        address = str(self.content_fileurl)
        if len(address) > 256:
            message += f', content_fileurl (longer then 256 chars): "{address[:200]}[...]{address[-50:]}"'
        else:
            message += f', content_fileurl: "{address}"'
        message += f', content_filesize: {self.content_filesize}'
        message += f', content_timemodified: {self.content_timemodified}'
        message += f', module_modname: {self.module_modname}'
        message += f', content_type: {self.content_type}'
        message += f', content_isexternalfile: {self.content_isexternalfile}'

        message += f', saved_to: "{self.saved_to}"'
        message += f', time_stamp: {self.time_stamp}'
        message += f', modified: {self.modified}'
        message += f', moved: {self.moved}'
        message += f', deleted: {self.deleted}'
        message += f', notified: {self.notified}'
        message += f', hash: {self.hash}'
        message += f', file_id: {self.file_id}'
        message += f', old_file_id: {self.old_file_id}'

        message += ')'
        return message


@dataclass(frozen=True)
class UnreadPart:
    "Files of an activity that Moodle did not list, because a call was refused or not made. They can still exist."

    module_modname: str
    # None for all activities of this type in the course
    module_id: int | None
    contains: Callable[[File], bool]
    # The part counts as unread only if the archive has such a file of the activity. None means always.
    only_if_stored: Callable[[File], bool] | None = None
    # Not asked for, because the user does not want it
    is_left_out_by_user: bool = False

    def covers(self, file: File) -> bool:
        return self._is_of_same_activity(file) and self.contains(file)

    def counts_with(self, stored_files: list[File]) -> bool:
        return self.only_if_stored is None or any(
            self._is_of_same_activity(file) and self.only_if_stored(file) for file in stored_files
        )

    def _is_of_same_activity(self, file: File) -> bool:
        if self.module_id is not None and file.activity_key != ('module', self.module_id):
            return False
        # The modname of links has a prefix, for example cookie_mod-description-assign
        return file.module_modname.endswith(self.module_modname)


class Course:
    def __init__(self, _id: int, fullname: str, files: list[File] = None, *, naming: FileNaming):
        self.id = _id
        # Also for the files of the course
        self.naming = naming
        self.fullname = naming.to_valid_name(fullname, is_file=False)
        if files is not None:
            self.files = files
        else:
            self.files = []
        self.unread_parts: list[UnreadPart] = []
        # By course module id, what Moodle lists now, also activities without a file
        self.names_of_activities: dict[int, str] = {}

        self.overwrite_name_with = None
        self.create_directory_structure = True
        self.excluded_sections = []

    def is_unread(self, stored_file: File) -> bool:
        return any(part.covers(stored_file) for part in self.unread_parts)

    def is_left_out_by_user(self, stored_file: File) -> bool:
        return any(part.is_left_out_by_user and part.covers(stored_file) for part in self.unread_parts)

    def drop_unread_parts_that_do_not_count(self, stored_files: list[File]) -> None:
        "Call it before is_unread(), see UnreadPart.only_if_stored."
        self.unread_parts = [part for part in self.unread_parts if part.counts_with(stored_files)]

    def __str__(self):
        message = 'Course ('

        message += f'id: {self.id}'
        message += f', fullname: "{self.fullname}"'
        message += f', overwrite_name_with: "{self.naming.to_valid_name(self.overwrite_name_with, is_file=False)}"'
        message += f', create_directory_structure: {self.create_directory_structure}'
        message += f', files: {len(self.files)}'
        message += ')'
        return message


@dataclass
class MoodleURL:
    use_http: bool
    domain: str
    path: str
    scheme: str = field(init=False)
    url_base: str = field(init=False)

    def __post_init__(self):
        if self.use_http:
            self.scheme = 'http://'
        else:
            self.scheme = 'https://'
        self.url_base = self.scheme + self.domain + self.path

    @property
    def url_for_links(self) -> str:
        "Like url_base, but without a user name and a password. Use it for each address that is shown or sent."
        return self.scheme + self.domain.rpartition('@')[2] + self.path


@dataclass
class MoodleDlOpts:
    init: bool
    config: bool
    new_token: bool
    logout: bool
    change_notification_mail: bool
    change_notification_telegram: bool
    change_notification_discord: bool
    change_notification_ntfy: bool
    change_notification_xmpp: bool
    manage_database: bool
    delete_old_files: bool
    clean_quizzes_and_lessons: bool
    log_responses: bool
    add_all_visible_courses: bool
    add_public_courses: list[str] | None
    remove_public_courses: list[int] | None
    sso: bool
    username: str
    password: str
    token: str
    # The address that the Moodle had before, for a run without a person
    moodle_moved_from: str | None
    # None only until the window has asked for a folder, see start_window_program() in main.py
    path: str | None
    max_parallel_api_calls: int
    max_parallel_downloads: int
    max_parallel_yt_dlp: int
    download_chunk_size: int
    ignore_ytdl_errors: bool
    without_downloading_files: bool
    # Read everything again that a sync normally reads only after a change
    full_sync: bool
    max_path_length_workaround: bool
    allow_insecure_ssl: bool
    use_all_ciphers: bool
    skip_cert_verify: bool
    # Only for this run, in addition to those in config.json. Of read_unencrypted_server()
    send_token_unencrypted_to: list[str]
    verbose: bool
    quiet: bool
    log_to_file: bool
    log_file_path: str
    gui: bool
    # The run options given as a flag. They win over the values saved in config.json.
    command_line_options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MovedFile:
    old_path: str
    new_path: str


class DownloadSkippedError(RuntimeError):
    def __init__(self):
        super().__init__('Download skipped by user')


class TaskState(Enum):
    INIT = 'INIT'
    STARTED = 'STARTED'
    FAILED = 'FAILED'
    FINISHED = 'FINISHED'
    NOT_AVAILABLE = 'NOT_AVAILABLE'


@dataclass
class TaskStatus:
    state: TaskState = field(init=False, default=TaskState.INIT)
    bytes_downloaded: int = field(init=False, default=0)
    external_total_size: int = field(init=False, default=0)
    error: Any = field(init=False, default=None)
    yt_dlp_failed_with_error: bool = field(init=False, default=False)
    yt_dlp_was_skipped: bool = field(init=False, default=False)
    yt_dlp_used_generic_extractor: bool = field(init=False, default=False)
    yt_dlp_current_file: str = field(init=False, default=None)
    yt_dlp_total_size_per_file: dict[str, int] = field(init=False, default_factory=dict)
    yt_dlp_bytes_downloaded_per_file: dict[str, int] = field(init=False, default_factory=dict)
    skip_requested: bool = field(init=False, default=False)
    # Seconds of time.monotonic()
    started_at: float = field(init=False, default=0)
    # Why Moodle refuses all files at the moment, so that no file has to ask again
    refusal_of_all_files: Exception | None = field(init=False, default=None)

    def get_error_text(self) -> str:
        "@return: The message for the user. Errors of the HTTP client contain the address with the token."
        return describe_error(self.error)


@dataclass
class DownloadStatus:
    bytes_downloaded: int = field(init=False, default=0)
    bytes_to_download: int = field(init=False, default=0)

    files_downloaded: int = field(init=False, default=0)
    files_failed: int = field(init=False, default=0)
    files_not_available: int = field(init=False, default=0)
    files_to_download: int = field(init=False, default=0)

    lock: threading.Lock = field(init=False, default_factory=threading.Lock)


class DlEvent(Enum):
    FINISHED = 'FINISHED'
    FAILED = 'FAILED'
    RECEIVED = 'RECEIVED'
    TOTAL_SIZE = 'TOTAL_SIZE'
    TOTAL_SIZE_UPDATE = 'TOTAL_SIZE_UPDATE'
    WILL_LOG_VIEW = 'WILL_LOG_VIEW'
    PARTLY_FINISHED = 'PARTLY_FINISHED'
    NOT_AVAILABLE = 'NOT_AVAILABLE'
    OLD_FILE_RENAMED = 'OLD_FILE_RENAMED'
    WILL_MOVE_OLD_FILE = 'WILL_MOVE_OLD_FILE'
    WILL_REPLACE_ERROR_ANSWER = 'WILL_REPLACE_ERROR_ANSWER'
    ERROR_ANSWER_STAYS = 'ERROR_ANSWER_STAYS'
    SENDS_TOKEN_UNENCRYPTED = 'SENDS_TOKEN_UNENCRYPTED'


@dataclass
class DownloadOptions:
    token: str
    moodle_url: MoodleURL
    view_logging_mods: list[str]
    download_linked_files: bool
    download_domains_whitelist: list
    download_domains_blacklist: list
    cookies_text: str
    yt_dlp_options: dict
    video_passwords: dict
    external_file_downloaders: Any
    write_links: dict
    download_path: str
    global_opts: MoodleDlOpts
    # Bytes, 0 for no limit
    max_file_size: int = 0
    # Of read_unencrypted_server()
    servers_allowed_without_encryption: frozenset[str] = frozenset()


@dataclass
class HeadInfo:
    content_type: str
    is_html: bool = field(init=False, default=False)
    content_length: int
    last_modified: str
    final_url: str
    guessed_file_name: str
    host: str

    def __post_init__(self):
        if self.content_type in ('text/html', 'text/plain'):
            self.is_html = True
