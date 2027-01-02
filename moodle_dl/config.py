import contextlib
import json
import logging
import os
import re
import sys
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from http.cookiejar import LoadError
from pathlib import Path
from typing import Any

from moodle_dl.censoring import register_secret, register_webhook
from moodle_dl.config_file import ConfigFile, DamagedConfigError, FoundConfig, UnreadableConfigError
from moodle_dl.config_kinds import Reading, WrongValue
from moodle_dl.config_reading import (
    check_folders,
    check_settings_of_a_run,
    describe_unknown_keys,
    describe_wrong_values,
    find_unreadable_options_of_course,
    is_unreadable,
    read_options_of_course,
    read_or_raise,
)
from moodle_dl.config_schema import CONFIG, COURSE_OPTIONS, describe_former_keys, view_logging_option
from moodle_dl.file_naming import NAMING_IN_LISTS, FileNaming
from moodle_dl.language import (
    DEFAULT_LANGUAGE,
    SYSTEM_LANGUAGE,
    find_supported_language,
    language_of_environment,
)
from moodle_dl.moodle.login_guard import LoggedOutError, NoServerError, read_unencrypted_server
from moodle_dl.shown_settings import ShownSettings
from moodle_dl.switched_off import (
    KEY_OF_THE_NOTE,
    SwitchedOff,
    are_settings_different,
    forget_what_is_on_again,
    name_keys_of,
    note_from,
    note_losses,
    read_note,
    without_permissions,
)
from moodle_dl.types import VIEW_LOGGING_MODS, DownloadOptions, MoodleDlOpts, MoodleURL
from moodle_dl.utils import MoodleDLCookieJar
from moodle_dl.utils import PathTools as PT

_LIST_OF_MODE = {'whitelist': 'download_course_ids', 'blacklist': 'dont_download_course_ids'}
_ALLOWED_MODES = f'must be {CONFIG["course_filter_mode"].kind.expected}'
_REMOVED = object()
# Somebody who changes the file again and again must not keep a save from its end.
_MAX_MERGES = 10


def exclude_unticked_sections(
    excluded_ids: list[int], ticks: Mapping[int, bool], shown_ticks: Mapping[int, bool]
) -> list[int]:
    """
    @param excluded_ids: As they are saved now. A section that the user did not change, or that was not offered because
        Moodle does not list it at the moment, stays as it is there.
    @param ticks: Whether a section is wanted, by its id
    @param shown_ticks: The same before the user changed something
    @return: The new excluded_sections
    """
    changed = {section_id: is_ticked for section_id, is_ticked in ticks.items() if is_ticked != shown_ticks[section_id]}
    untouched = [section_id for section_id in excluded_ids if section_id not in changed]
    return untouched + [section_id for section_id, is_ticked in changed.items() if not is_ticked]


class UnreadableChoiceError(ValueError):
    "Nobody knows which courses the user wants, because course_filter_mode or its list is unreadable."


def default_options_of_course(fullname: str) -> dict:
    return {
        'original_name': fullname,
        **{
            key: COURSE_OPTIONS.default_of(key)
            for key in ('overwrite_name_with', 'create_directory_structure', 'excluded_sections')
        },
    }


def own_name_from(typed_name: str, fullname: str) -> str | None:
    """
    @param fullname: Course.fullname from a list of courses. Some characters of the name in Moodle are replaced there.
    @return: The new overwrite_name_with, None for the name in Moodle, also if nothing was typed
    @raise ValueError: No folder can have this name, for example "..."
    """
    name = typed_name.strip()
    name_of_folder = NAMING_IN_LISTS.to_valid_name(name, is_file=False)
    if not name or fullname in (name, name_of_folder):
        return None
    if not name_of_folder:
        raise ValueError('This name can not be used for a folder.')
    return name


def _key_of_course_list(course_filter_mode: str) -> str:
    if course_filter_mode not in _LIST_OF_MODE:
        raise ValueError(f'course_filter_mode {_ALLOWED_MODES}')
    return _LIST_OF_MODE[course_filter_mode]


def problem_of_yt_dlp_options(options: Any) -> str | None:
    if not isinstance(options, dict):
        return 'yt_dlp_options in config.json must be an object'
    if not isinstance(options.get('ffmpeg_location'), str | None):
        return 'ffmpeg_location in yt_dlp_options in config.json must be a text'
    return None


@dataclass
class _Changes:
    "What one write changes, whatever else is in the file by then."

    # The value of a key is _REMOVED if the key goes.
    values: dict[str, Any] = field(default_factory=dict, repr=False)
    # Old values that must be objects. Nobody can say what a damaged one contains, so a copy of the file is kept.
    replaced_objects: list[Any] = field(default_factory=list, repr=False)

    def apply_to(self, settings: Mapping[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in {**settings, **self.values}.items() if value is not _REMOVED}


class ConfigHelper:
    "Handles the saving, formatting and loading of the local configuration."

    class NoConfigError(ValueError):
        """An Exception which gets thrown if config could not be loaded."""

    def __init__(self, opts: MoodleDlOpts):
        self._whole_config = {}
        self._lock = threading.RLock()
        self.opts = opts
        # Without it, this program knows no settings that it could bring back into a damaged file.
        self._has_read_the_file = False
        self._replaces_whole_file = False
        self._has_taken_over_changes = False
        # The last save that did not replace a damaged file
        self._refusal: DamagedConfigError | None = None
        # Called after a save or load that changed what get_switched_off() returns, perhaps in another thread. Also
        # after each replaced file, because it does not name a lost option that had no effect.
        self.on_switched_off_changed: Callable[[], None] = lambda: None
        # Called before the save ends, perhaps in another thread: what the program took from the settings may have been
        # a permission that is withdrawn now
        self.on_damaged_file_replaced: Callable[[], None] = lambda: None
        # Not None in in_one_write()
        self._changes: _Changes | None = None
        self._reported_problems: set[str] = set()
        self._file = ConfigFile(Path(opts.path) / 'config.json')
        self.config_path = str(self._file.path)
        # In a copy, misc_files_path can still name the first folder. None is the place of the setting.
        self.folder_of_responses_log: str | None = None

    def is_present(self) -> bool:
        # Tests if a configuration file exists
        return self._file.is_present()

    def load(self) -> bool:
        "@return: Whether another program or somebody by hand has changed the options since the last call"
        with self._lock:
            try:
                found = self._file.read()
            except UnreadableConfigError as error:
                raise ConfigHelper.NoConfigError(str(error)) from error
            except FileNotFoundError as error:
                raise ConfigHelper.NoConfigError(
                    f'Configuration could not be loaded from {self.config_path}\n{error!s}'
                ) from error
            for problem in found.problems:
                self._report_once(problem)
            for note in describe_former_keys(found.settings):
                self._report_once(note, logging.WARNING)
            self._report_what_is_wrong(found.settings)
            self._register_secrets(found.settings)
            has_changed = self._has_taken_over_changes or are_settings_different(found.settings, self._whole_config)
            self._use(found.settings)
            self._has_read_the_file = True
            self._refusal = None
            self._has_taken_over_changes = False
            return has_changed

    def begin_anew(self) -> None:
        "The next write replaces the whole file. What is in it now is lost, except if nobody can read it."
        with self._lock:
            self._whole_config = {}
            self._has_read_the_file = False
            self._replaces_whole_file = True

    def load_login_from_disk(self) -> tuple[MoodleURL | None, Any, Any] | None:
        """
        Another program or thread can have changed it. The options of this object stay as they are.
        @return: The address, the token and the user id, each None if it is missing. None if the file can not be read
        """
        try:
            saved = self._file.read().settings
        except OSError:
            return None
        domain, path = saved.get('moodle_domain'), saved.get('moodle_path')
        is_address = isinstance(domain, str) and isinstance(path, str)
        site = MoodleURL(CONFIG['use_http'].read_from(saved).value, domain, path) if is_address else None
        return site, saved.get('token'), saved.get('userid')

    @contextlib.contextmanager
    def in_one_write(self, may_replace_damaged_file: bool | None = None) -> Iterator[None]:
        """
        All changes in this block are written together at its end. After an error none of them counts. The block works
        with what is in the file now, so what depends on an old value must read it here and not before. It must not
        wait for anything, because all other programs that want to save wait for it.
        @param may_replace_damaged_file: None if only a program may do it that could never read the file, or one whose
            user has seen the DamagedConfigError of an earlier write (`is_known_to_the_user`). False for whatever the
            user did not mean as a save. A copy is kept. Permissions are left out, because somebody may have withdrawn
            them in the damaged file. Counts only for the outermost block.
        @raise OSError: At the beginning, if the file can not be read any more or another program saves for too long,
            or at the end, if it can not be written
        """
        with self._lock:
            if self._changes is not None:
                yield
                return
            with self._file.reserved_for_a_save():
                before = self._whole_config
                found = self._look_at_the_file(before, may_replace_damaged_file)
                changes = self._changes = _Changes()
                self._whole_config = found.settings
                try:
                    yield
                finally:
                    self._whole_config = before
                    self._changes = None
                self._save(changes, found, may_replace_damaged_file)

    def _look_at_the_file(self, known_settings: dict[str, Any], may_replace_damaged_file: bool | None) -> FoundConfig:
        """
        @param known_settings: They count if there is no file, or if a damaged one may be replaced
        @raise UnreadableConfigError: The file is damaged and may not be replaced, or somebody keeps it open.
        """
        try:
            found = self._file.read()
        except FileNotFoundError:
            return FoundConfig(None, known_settings)
        except DamagedConfigError as error:
            if may_replace_damaged_file is False:
                raise
            if self._has_read_the_file and not may_replace_damaged_file and not self._has_user_seen(error):
                self._refusal = error
                raise
            return FoundConfig(None, without_permissions(known_settings), is_unreadable=True)
        if self._replaces_whole_file:
            return FoundConfig(found.content, {})
        self._register_secrets(found.settings)
        self._has_read_the_file = True
        self._refusal = None
        return found

    def _has_user_seen(self, error: DamagedConfigError) -> bool:
        "If somebody has changed the damaged file since then, the user has to hear of it first."
        refusal = self._refusal
        return refusal is not None and refusal.is_known_to_the_user and refusal.content_hash == error.content_hash

    def _save(self, changes: _Changes, found: FoundConfig, may_replace_damaged_file: bool | None) -> None:
        """
        The options only change if they could be written, so that the program never shows what the file does not have.
        @param found: What the file had before the changes
        """
        if found.is_unreadable and not changes.values:
            # The damaged file stays, so no permission is withdrawn.
            return
        if changes.values:
            found = self._find_latest(found, may_replace_damaged_file)
            whole_config = changes.apply_to(found.settings)
            self._register_secrets(whole_config)
            is_damaged = found.is_unreadable or any(
                value and not isinstance(value, dict) for value in changes.replaced_objects
            )
            whole_config = self._write_and_keep_what_is_damaged(whole_config, is_damaged, found.is_unreadable)
            self._has_read_the_file = True
            self._replaces_whole_file = False
        else:
            whole_config = found.settings
        if are_settings_different(found.settings, self._whole_config):
            self._has_taken_over_changes = True
        self._use(whole_config, has_replaced_file=found.is_unreadable)
        if found.is_unreadable:
            self._report_what_is_off()
            self.on_damaged_file_replaced()

    def _use(self, whole_config: dict[str, Any], has_replaced_file: bool = False) -> None:
        has_changed = read_note(whole_config) != read_note(self._whole_config)
        self._whole_config = whole_config
        if has_changed or has_replaced_file:
            self.on_switched_off_changed()

    def _report_what_is_off(self) -> None:
        switched_off = read_note(self._whole_config)
        if switched_off is not None and switched_off.names_something:
            names = '; '.join(name_keys_of(switched_off))
            logging.warning('These settings are off now, because config.json was damaged: %s', names)

    def _find_latest(self, found: FoundConfig, may_replace_damaged_file: bool | None) -> FoundConfig:
        "An editor does not wait for the end of a save."
        for _ in range(_MAX_MERGES):
            latest = self._look_at_the_file(found.settings, may_replace_damaged_file)
            if latest == found:
                break
            found = latest
        return found

    def _write_and_keep_what_is_damaged(
        self, whole_config: dict[str, Any], is_damaged: bool, replaces_unreadable_file: bool
    ) -> dict[str, Any]:
        "@return: What was written, with the current note about what is switched off"
        copy = self._file.keep_copy() if is_damaged else None
        if replaces_unreadable_file:
            whole_config = note_losses(whole_config, self._whole_config, '' if copy is None else copy.path.name)
        else:
            whole_config = forget_what_is_on_again(whole_config)
        try:
            self._file.replace(json.dumps(whole_config, indent=4).encode('utf-8'))
        except OSError:
            # Nothing was replaced, and each try would leave another one.
            if copy is not None and copy.is_new and copy.path.read_bytes() == Path(self.config_path).read_bytes():
                copy.path.unlink(missing_ok=True)
            raise
        if copy is not None and copy.is_new:
            logging.warning('The damaged configuration was kept as %s', copy.path)
        return whole_config

    def _change(self, values: dict[str, Any], *replaced_objects: Any) -> None:
        "Only in in_one_write()"
        self._changes.values.update(values)
        self._changes.replaced_objects += replaced_objects
        self._whole_config = self._changes.apply_to(self._whole_config)

    def get_property(self, key: str) -> any:
        # return a property if configured
        try:
            return self._whole_config[key]
        except KeyError:
            raise ValueError(f'The {key}-Property is not yet configured!') from None

    def get_property_or(self, key: str, default: any = None) -> any:
        # return a property if configured
        try:
            return self._whole_config[key]
        except KeyError:
            return default

    def get_option(self, key: str) -> Any:
        """
        @return: What the value in the file means. The default of the schema if the key is missing or nobody can read
            it. No run uses this default for an option that must be readable, see check_settings_of_a_run().
        """
        return self._read(key).value

    def is_unreadable(self, key: str) -> bool:
        "Whether the key has a value and nobody knows what it means"
        return is_unreadable(self._whole_config, key)

    def _read(self, key: str) -> Reading:
        return CONFIG[key].read_from(self._whole_config)

    def get_properties(self, keys: Iterable[str]) -> dict[str, Any]:
        "Without those that are missing"
        # Another thread can replace it between two looks.
        whole_config = self._whole_config
        return {key: whole_config[key] for key in keys if key in whole_config}

    def note_what_a_page_shows(self, values: dict[str, Any]) -> ShownSettings:
        "@param values: By their key in config.json, as the page would save them. For save_settings_of_a_page()"
        return ShownSettings(values, self.get_properties(values))

    def save_settings_of_a_page(
        self, values: dict[str, Any], shown: ShownSettings, keeps_wrong_values: bool = True
    ) -> None:
        """
        What the user left alone and another program has changed stays as it is in the file, so the page has to show it
        afterwards.
        @param keeps_wrong_values: False if the user has answered a question, and his answer counts also if it is what
            was shown
        """
        with self.in_one_write():
            to_write = shown.leave_out_changes_of_others(values, self.get_properties(values))
            if keeps_wrong_values:
                to_write = self.leave_out_untouched_wrong_values(to_write, shown)
            for key, value in to_write.items():
                self.set_property(key, value)

    def leave_out_untouched_wrong_values(self, values: dict[str, Any], shown: ShownSettings) -> dict[str, Any]:
        "A page shows something else for them, and nobody has said that this is right."
        return {
            key: value
            for key, value in values.items()
            if shown.is_changed_by_the_user(key, values) or not self._read(key).wrong_values
        }

    def set_property(self, key: str, value: any):
        # sets a property in the JSON object
        with self.in_one_write():
            self._change({key: value}, *([self.get_property_or(key)] if isinstance(value, dict) else []))

    @staticmethod
    def _register_secrets(whole_config: dict):
        "The address of every download contains the token, and error messages can show addresses."
        for key in ('token', 'privatetoken'):
            register_secret(str(whole_config.get(key) or ''))
        # Tokens and webhooks of the channels, also of the paused ones. Not their passwords: a password can be a normal
        # word, and replacing it everywhere would garble paths and texts. censor() finds it by the name of its field.
        paused = whole_config.get('paused_notifications')
        for settings in (*whole_config.values(), *(paused.values() if isinstance(paused, dict) else ())):
            if not isinstance(settings, dict):
                continue
            register_secret(str(settings.get('token') or ''))
            webhook_urls = settings.get('webhook_urls')
            for url in webhook_urls if isinstance(webhook_urls, list) else [webhook_urls]:
                register_webhook(str(url or ''))

    def get_switched_off(self) -> SwitchedOff | None:
        "@return: What is still off since a damaged file was replaced. None if that is not so, or the user hid it"
        switched_off = read_note(self._whole_config)
        if switched_off is None or (self._file.path.parent / switched_off.copy).is_file():
            return switched_off
        return replace(switched_off, copy='')

    def forget_switched_off(self) -> None:
        "The user does not want to be told again. What he can not know yet stays."
        known = read_note(self._whole_config)
        with self.in_one_write(may_replace_damaged_file=False):
            saved = read_note(self._whole_config)
            if saved is None or known is None or not saved.has_more_than(known):
                self.remove_property(KEY_OF_THE_NOTE)

    def note_that_a_run_told_what_is_off(self) -> None:
        with self.in_one_write(may_replace_damaged_file=False):
            switched_off = read_note(self._whole_config)
            if switched_off is not None:
                told = replace(switched_off, is_told_by_a_run=True)
                self._change({KEY_OF_THE_NOTE: note_from(told, self.get_property(KEY_OF_THE_NOTE))})

    def remove_property(self, key):
        # removes a property from the JSON object
        with self.in_one_write():
            self._change({key: _REMOVED})

    # ---------------------------- GETTERS ------------------------------------

    def get_download_submissions(self) -> bool:
        return self.get_option('download_submissions')

    def get_download_descriptions(self) -> bool:
        return self.get_option('download_descriptions')

    def get_download_links_in_descriptions(self) -> bool:
        return self.get_option('download_links_in_descriptions')

    def get_download_databases(self) -> bool:
        return self.get_option('download_databases')

    def get_download_forums(self) -> bool:
        return self.get_option('download_forums')

    def get_download_quizzes(self) -> bool:
        return self.get_option('download_quizzes')

    def get_download_open_quiz_attempts(self) -> bool:
        return self.get_option('download_open_quiz_attempts')

    def get_download_lessons(self) -> bool:
        return self.get_option('download_lessons')

    def get_download_all_lesson_pages(self) -> bool:
        # return whether pages of started lessons are read that the user has not reached yet, which logs a view of them
        return self.get_option('download_all_lesson_pages')

    def get_download_workshops(self) -> bool:
        return self.get_option('download_workshops')

    def get_download_books(self) -> bool:
        return self.get_option('download_books')

    def get_download_ims_packages(self) -> bool:
        return self.get_option('download_ims_packages')

    def get_download_calendars(self) -> bool:
        return self.get_option('download_calendars')

    def get_userid_and_version(self) -> tuple[str, int]:
        # return the userid and a version
        try:
            user_id = self.get_property('userid')
            version = int(self.get_property('version'))
            return user_id, version
        except (ValueError, TypeError):
            return None, None

    def get_userid_and_version_of(self, token: str) -> tuple[str, int] | tuple[None, None]:
        "@return: Nothing if somebody has logged in again since this token was read"
        with self._lock:
            return self.get_userid_and_version() if self.get_property_or('token') == token else (None, None)

    def get_course_filter_mode(self) -> str:
        # return the course filter mode ("whitelist" or "blacklist")
        reading = self._read('course_filter_mode')
        if not reading.is_readable:
            self._report_once(f'course_filter_mode in config.json {_ALLOWED_MODES}. "{reading.value}" is used.')
        return reading.value

    def get_download_course_ids(self) -> list[int]:
        # return a stored list of course ids hat should be downloaded
        return self._get_course_ids('download_course_ids')

    def get_download_public_course_ids(self) -> list[int]:
        # return a stored list of public course ids hat should be downloaded
        return self._get_course_ids('download_public_course_ids')

    def save_chosen_courses(self, offered_ids: list[int], chosen_ids: list[int], course_filter_mode: str) -> None:
        """
        Saves which of the offered courses are downloaded. A course that was not offered, because Moodle does not
        list it at the moment, stays chosen or left out if the mode stays the same.
        @param course_filter_mode: 'whitelist' or 'blacklist'
        @raise ValueError: An unknown mode, or a chosen course that was not offered
        """
        kept_key = _key_of_course_list(course_filter_mode)
        if not set(chosen_ids) <= set(offered_ids):
            raise ValueError('chosen_ids must only contain ids of offered_ids')

        is_whitelist = course_filter_mode == 'whitelist'
        removed_key = _LIST_OF_MODE['blacklist' if is_whitelist else 'whitelist']
        with self.in_one_write():
            not_offered = self.get_course_ids_not_offered(offered_ids, course_filter_mode)
            listed = [course_id for course_id in offered_ids if (course_id in chosen_ids) is is_whitelist]
            self.set_property('course_filter_mode', course_filter_mode)
            self.set_property(kept_key, not_offered + listed)
            self.remove_property(removed_key)

    def save_changed_choice_of_courses(
        self, ticks: dict[int, bool], shown_ticks: dict[int, bool], mode: str, shown_mode: str
    ) -> None:
        """
        For a page with a tick for each offered course. Saves what the user changed there. Of all other courses, and of
        the mode, what is in the file now stays.
        @param ticks: Whether a course is wanted, by its id
        @param shown_ticks: The same before the user changed something
        @param mode: 'whitelist' or 'blacklist'
        """
        with self.in_one_write():
            if self.is_choice_of_courses_readable():
                wanted_now = self.find_chosen_courses(ticks)
                mode = self.get_course_filter_mode() if mode == shown_mode else mode
                ticks = {
                    course_id: is_ticked if is_ticked != shown_ticks[course_id] else course_id in wanted_now
                    for course_id, is_ticked in ticks.items()
                }
            elif ticks == shown_ticks and mode == shown_mode:
                # Nobody knows what the user wants, and the ticks are older than what is in the file.
                return
            self.save_chosen_courses(
                list(ticks), [course_id for course_id, is_ticked in ticks.items() if is_ticked], mode
            )

    def find_chosen_courses(self, offered_ids: Iterable[int]) -> set[int]:
        "@return: None of them if nobody knows what the user has chosen"
        if not self.is_choice_of_courses_readable():
            return set()
        if self.get_course_filter_mode() == 'whitelist':
            return set(offered_ids) & set(self.get_download_course_ids())
        return set(offered_ids) - set(self.get_dont_download_course_ids())

    def get_course_ids_not_offered(self, offered_ids: list[int], course_filter_mode: str) -> list[int]:
        "The ids that save_chosen_courses() keeps in the list of this mode, none if the saved mode is another one."
        key = _key_of_course_list(course_filter_mode)
        if course_filter_mode != self.get_course_filter_mode():
            return []
        return [course_id for course_id in self._get_course_ids(key) if course_id not in offered_ids]

    def is_choice_of_public_courses_readable(self) -> bool:
        return self._read_course_ids('download_public_course_ids') is not None

    def add_public_course(self, course_id: int, fullname: str = '') -> None:
        """
        Writes at once. An unreadable list is replaced, and a copy of the file is kept.
        @param fullname: Course.fullname. Only with it, a course without options gets the ones of every new course.
        """
        if type(course_id) is not int or course_id < 1:
            raise ValueError('course_id must be a whole number above 0')
        with self.in_one_write():
            self._insert_public_course(course_id)
            left_out_ids = self.get_dont_download_course_ids()
            if course_id in left_out_ids:
                # It would keep the course out in the mode "blacklist", and there no box could change that.
                self.set_property('dont_download_course_ids', [id_ for id_ in left_out_ids if id_ != course_id])
            if fullname and not self.get_options_of_course(course_id):
                self.update_options_of_course(course_id, default_options_of_course(fullname))

    def restore_public_course(self, course_id: int, place: int) -> None:
        """
        Takes back remove_public_course(). Writes at once.
        @param place: What remove_public_course() returned
        """
        with self.in_one_write():
            self._insert_public_course(course_id, place)

    def _insert_public_course(self, course_id: int, place: int | None = None) -> None:
        course_ids = self.get_download_public_course_ids()
        if course_id not in course_ids:
            course_ids.insert(len(course_ids) if place is None else place, course_id)
        self._save_public_course_ids(course_ids)

    def remove_public_course(self, course_id: int) -> int:
        """
        Writes at once. The files and the options of the course stay.
        @return: Its place in the list
        @raise ValueError: The course is not in the list
        """
        known_ids = self.get_download_public_course_ids()
        with self.in_one_write():
            course_ids = self.get_download_public_course_ids()
            if course_id not in course_ids:
                # Another program can have removed it in the meantime.
                return known_ids.index(course_id)
            self._save_public_course_ids([id_ for id_ in course_ids if id_ != course_id])
            return course_ids.index(course_id)

    def _save_public_course_ids(self, course_ids: list[int]) -> None:
        key = 'download_public_course_ids'
        damaged_values = [] if self.is_choice_of_public_courses_readable() else [self.get_property_or(key)]
        self._change({key: course_ids}, *damaged_values)

    def is_choice_of_courses_readable(self) -> bool:
        "Whether the mode and its list say which courses the user has chosen"
        return self._is_saved_mode_known() and self._read_course_ids(self._key_of_saved_choice()) is not None

    def check_choice_of_courses(self) -> None:
        "@raise UnreadableChoiceError: With what the user can do"
        if self.is_choice_of_courses_readable():
            return
        if self._is_saved_mode_known():
            problem = (
                f'{self._key_of_saved_choice()} in config.json must be a list of course ids, for example [101, 102].'
            )
        else:
            problem = f'course_filter_mode in config.json {_ALLOWED_MODES}.'
        raise UnreadableChoiceError(
            f'{problem} Nothing was downloaded. Correct the setting, or choose your courses again, in the window or'
            ' with `moodle-dl --config`.'
        )

    def _is_saved_mode_known(self) -> bool:
        return not self.is_unreadable('course_filter_mode')

    def _key_of_saved_choice(self) -> str:
        return _LIST_OF_MODE[self.get_course_filter_mode()]

    def _get_course_ids(self, key: str) -> list[int]:
        course_ids = self._read_course_ids(key)
        if course_ids is None:
            self._report_once(f'{key} in config.json must be a list of course ids. It is ignored.')
        return course_ids or []

    def _read_course_ids(self, key: str) -> list[int] | None:
        "@return: None if one entry or the whole value can not be read"
        reading = self._read(key)
        return list(reading.value) if reading.is_readable else None

    def get_token(self) -> str:
        "@raise LoggedOutError: It is a ValueError too."
        token = self.get_option('token')
        if not token:
            raise LoggedOutError
        return token

    def get_privatetoken(self) -> str:
        # return a stored privatetoken
        return self.get_option('privatetoken')

    def get_private_token_of(self, token: str) -> str | None:
        "@return: None if somebody has logged in again since this token was read"
        with self._lock:
            return self.get_privatetoken() if self.get_property_or('token') == token else None

    def get_login(self) -> tuple[MoodleURL, str]:
        """
        The address with the token that belongs to it, also if another thread saves a new login at the same time.
        @raise ValueError: Nobody is logged in. A LoggedOutError if only the token is missing
        """
        with self._lock:
            return self.get_moodle_URL(), self.get_token()

    def get_moodle_URL(self) -> MoodleURL:
        moodle_domain = self.get_moodle_domain()
        moodle_path = self.get_moodle_path()
        use_http = self.get_use_http()
        return MoodleURL(use_http, moodle_domain, moodle_path)

    def get_moodle_domain(self) -> str:
        return self._get_part_of_address('moodle_domain')

    def get_moodle_path(self) -> str:
        return self._get_part_of_address('moodle_path')

    def _get_part_of_address(self, key: str) -> str:
        reading = self._read(key)
        if not reading.is_readable:
            expected = CONFIG[key].kind.expected
            raise ValueError(f'{key} in config.json must be {expected}. Correct it, or log in again.')
        if reading.value is None:
            raise ValueError('Not yet configured!')
        return reading.value

    def get_own_choice_of_open_quiz_attempts(self, course_id: int) -> bool | None:
        # return what the user chose for this course, None if it follows the choice for all courses
        options = self.get_options_of_course(course_id)
        return options['download_open_quiz_attempts'] is True if 'download_open_quiz_attempts' in options else None

    def should_download_open_quiz_attempts_of(self, course_id: int) -> bool:
        own_choice = self.get_own_choice_of_open_quiz_attempts(course_id)
        is_wanted = self.get_download_open_quiz_attempts() if own_choice is None else own_choice
        return self.get_download_quizzes() and is_wanted

    def get_options_of_courses(self) -> dict:
        # return a copy of the options of all courses as they are in the file, by the id of the course
        options_of_courses = self.get_property_or('options_of_courses')
        if not isinstance(options_of_courses, dict):
            return {}
        return {
            course_id: dict(options) if isinstance(options, dict) else options
            for course_id, options in options_of_courses.items()
        }

    def get_options_of_course(self, course_id: int) -> dict:
        # return a copy of the options of one course as they are in the file, empty if the course has none
        courses = self.get_property_or('options_of_courses')
        options = courses.get(str(course_id)) if isinstance(courses, dict) else None
        return dict(options) if isinstance(options, dict) else {}

    def get_option_of_course(self, course_id: int, key: str) -> Any:
        "@return: Like get_option(), for a key of options_of_courses. See find_unreadable_options_of_course()"
        return read_options_of_course(self._whole_config, course_id).value.get(key, COURSE_OPTIONS.default_of(key))

    def find_unreadable_options_of_course(self, course_id: int) -> tuple[WrongValue, ...]:
        "@return: If there is one, nobody knows what to leave out of this course or where its files go."
        return find_unreadable_options_of_course(self._whole_config, course_id)

    def update_options_of_course(self, course_id: int, changes: dict, removed_keys: Collection[str] = ()):
        # keeps the options of the course that are in neither of them, and the options of all other courses
        with self.in_one_write():
            all_options = self.get_options_of_courses()
            options = {**self.get_options_of_course(course_id), **changes}
            for key in removed_keys:
                options.pop(key, None)
            self._change(
                {'options_of_courses': {**all_options, str(course_id): options}},
                self.get_property_or('options_of_courses'),
                all_options.get(str(course_id)),
            )

    def get_name_of_course(self, course_id: int, fullname: str) -> str:
        # return the name the user gave the course, or else its name on Moodle
        return self.get_own_name_of_course(course_id) or fullname

    def get_saved_name_of_course(self, course_id: int) -> str:
        "@return: The own name, else the one in Moodle when its options were saved first. Empty if there is none"
        original_name = self.get_options_of_course(course_id).get('original_name')
        return self.get_own_name_of_course(course_id) or (
            original_name.strip() if isinstance(original_name, str) else ''
        )

    def get_own_name_of_course(self, course_id: int) -> str | None:
        own_name = self.get_option_of_course(course_id, 'overwrite_name_with')
        return own_name if own_name and own_name.strip() else None

    def get_excluded_sections(self, course_id: int) -> list[int]:
        # return the ids of the sections of a course that should not be downloaded
        return self.get_option_of_course(course_id, 'excluded_sections')

    def switched_off_parts_of_a_full_sync(self) -> set[str]:
        # return which of 'forums' and 'calendars' a full sync does not read again
        parts = {'forums': self.get_download_forums(), 'calendars': self.get_download_calendars()}
        return {name for name, is_on in parts.items() if not is_on}

    def get_dont_download_course_ids(self) -> list[int]:
        # return a stored list of ids that should not be downloaded
        return self._get_course_ids('dont_download_course_ids')

    def get_download_linked_files(self) -> bool:
        return self.get_option('download_linked_files')

    def get_download_domains_whitelist(self) -> list:
        # return a list of white listed domains that should be downloaded
        return self.get_option('download_domains_whitelist')

    def get_download_domains_blacklist(self) -> list:
        # return a list of black listed domains that should not be downloaded
        return self.get_option('download_domains_blacklist')

    def get_servers_allowed_without_encryption(self) -> list[str]:
        # return the servers that get the token without encryption, none if one of them is unreadable
        servers, is_damaged = self._read_unencrypted_servers()
        if not is_damaged:
            return servers
        self._report_once(
            'send_token_unencrypted_to in config.json must be a list of servers, for example ["files.uni.example"].'
            ' It is ignored.'
        )
        return []

    def is_list_of_unencrypted_servers_damaged(self) -> bool:
        return self._read_unencrypted_servers()[1]

    def get_servers_of_a_damaged_list(self) -> list[str]:
        "Not allowed now, but again after allow_servers_without_encryption()"
        servers, is_damaged = self._read_unencrypted_servers()
        return servers if is_damaged else []

    def _read_unencrypted_servers(self) -> tuple[list[str], bool]:
        "@return: The readable entries, and whether anything else is there"
        saved = self.get_property_or('send_token_unencrypted_to', [])
        is_damaged = not isinstance(saved, list)
        servers = []
        for entry in [saved] if is_damaged else saved:
            try:
                servers.append(read_unencrypted_server(entry if isinstance(entry, str) else ''))
            except NoServerError:
                is_damaged = True
        return list(dict.fromkeys(servers)), is_damaged

    def load_cookies_text(self) -> str | None:
        "Return the readable part of the cookie file, if there is one. Censors its values in all logs."
        cookies_path = PT.get_cookies_path(self.get_misc_files_path())
        if not os.path.isfile(cookies_path):
            return None
        try:
            with open(cookies_path, encoding='utf-8-sig') as cookie_file:
                cookies_text = MoodleDLCookieJar.clean_text(cookie_file.read())
        except (LoadError, UnicodeDecodeError) as err:
            logging.error('Downloads run without cookies, because %s can not be read: %s', cookies_path, err)
            return None
        for value in MoodleDLCookieJar.values_in(cookies_text):
            register_secret(value)
        return cookies_text

    def get_yt_dlp_options(self) -> Any:
        # A wrong value is reported for each video, so that none is saved without the options and counts as downloaded.
        return self.get_property_or('yt_dlp_options') or {}

    def get_valid_yt_dlp_options(self) -> dict:
        # return the options for all other purposes than a download, empty if they have to be corrected first
        options = self.get_yt_dlp_options()
        if problem := problem_of_yt_dlp_options(options):
            self._report_once(f'{problem}. Until it is corrected, no video can be downloaded with yt-dlp.')
            return {}
        return options

    def forget_ffmpeg_location(self):
        # keeps all other options of yt-dlp
        with self.in_one_write():
            options = self.get_valid_yt_dlp_options()
            self.set_property(
                'yt_dlp_options', {name: value for name, value in options.items() if name != 'ffmpeg_location'}
            )

    def get_video_passwords(self) -> dict:
        # return dict with passwords that get passed to yt-dlp
        return self.get_option('video_passwords')

    def get_external_file_downloaders(self) -> Any:
        # A wrong value is reported for each link it concerns, so that no link counts as downloaded.
        return self.get_property_or('external_file_downloaders', {})

    def get_post_sync_command(self) -> Any:
        "@return: None if there is none. A wrong value is told after the download."
        command = self.get_property_or('post_sync_command')
        return None if isinstance(command, str) and not command.strip() else command

    def get_exclude_file_extensions(self) -> list[str]:
        # return a list of lower case file extensions without a dot that should not be downloaded
        exclude_file_extensions = self.get_option('exclude_file_extensions')
        if isinstance(exclude_file_extensions, str):
            exclude_file_extensions = re.split(r'[,;\s]+', exclude_file_extensions)
        extensions = [extension.strip().lstrip('.').lower() for extension in exclude_file_extensions]
        return [extension for extension in extensions if extension]

    def get_always_skip_files(self) -> list[str]:
        # return the keys (see always_skip_key) of the files that should never be downloaded
        return self.get_option('always_skip_files')

    def get_notification_config(self, channel: str) -> dict:
        # return a copy of the settings of a notification channel, empty if the channel is not configured
        channel_config = self.get_property_or(channel) or {}
        if not isinstance(channel_config, dict):
            self._report_once(f'{channel} in config.json must be an object. It is ignored.')
            return {}
        return dict(channel_config)

    def get_saved_notification_config(self, channel: str) -> dict:
        # return the settings of a channel, also if it is paused
        return self.get_notification_config(channel) or self.get_paused_notification_config(channel)

    def update_notification_config(self, channel: str, settings: dict):
        # keeps the keys of the channel that are not in settings, and a paused channel stays paused
        with self.in_one_write():
            if paused := self.get_paused_notification_config(channel):
                self._save_channel(channel, None, {**paused, **settings})
            else:
                self.set_property(channel, {**self.get_notification_config(channel), **settings})

    def get_paused_notification_config(self, channel: str) -> dict:
        # return a copy of the settings of a paused channel, empty if it is not paused
        # A channel that is also set up is on.
        if self.get_notification_config(channel):
            return {}
        paused = self._paused_channels().get(channel)
        return dict(paused) if isinstance(paused, dict) else {}

    def pause_notifications(self, channel: str):
        # Its settings move to a place where no service looks for them, so older versions send nothing there either.
        with self.in_one_write():
            if settings := self.get_notification_config(channel):
                self._save_channel(channel, None, settings)

    def resume_notifications(self, channel: str):
        with self.in_one_write():
            if settings := self.get_paused_notification_config(channel):
                self._save_channel(channel, settings, None)

    def delete_notification_config(self, channel: str):
        # deletes the settings of a channel, also if it is paused
        with self.in_one_write():
            self._save_channel(channel, None, None)

    def _save_channel(self, channel: str, settings: dict | None, paused_settings: dict | None):
        # Both places in one write, so that the settings are never missing in the file.
        changes: dict[str, Any] = {channel: _REMOVED if settings is None else settings}
        paused = {name: value for name, value in self._paused_channels().items() if name != channel}
        if paused_settings is not None:
            paused[channel] = paused_settings
        if paused:
            changes['paused_notifications'] = paused
        elif not self.has_damaged_paused_channels():
            changes['paused_notifications'] = _REMOVED

        replaced_values = [self.get_property_or(channel), self._paused_channels().get(channel)]
        if paused:
            replaced_values.append(self.get_property_or('paused_notifications'))
        is_deleted_on_purpose = settings is None and paused_settings is None
        self._change(changes, *([] if is_deleted_on_purpose else replaced_values))

    def has_damaged_paused_channels(self) -> bool:
        paused = self.get_property_or('paused_notifications')
        return bool(paused) and not isinstance(paused, dict)

    def _paused_channels(self) -> dict:
        if self.has_damaged_paused_channels():
            self._report_once('paused_notifications in config.json must be an object. It is ignored.')
            return {}
        return self.get_property_or('paused_notifications') or {}

    def _report_once(self, problem: str, level: int = logging.ERROR):
        # Every channel asks for the same options.
        if problem not in self._reported_problems:
            self._reported_problems.add(problem)
            logging.log(level, problem)

    def _report_what_is_wrong(self, settings: Mapping[str, Any]) -> None:
        for level, text in describe_wrong_values(settings):
            self._report_once(text, level)
        for text in describe_unknown_keys(settings):
            self._report_once(text, logging.WARNING)

    def has_complete_lists_in_notifications(self) -> bool:
        # return whether a notification names every file, in as many messages as it takes
        return self.get_option('complete_lists_in_notifications')

    def has_complete_texts_in_notifications(self) -> bool:
        # return whether the texts of posts, descriptions and pages are always sent, and never cut
        return self.get_option('complete_texts_in_notifications')

    def get_language_choice(self) -> str:
        # return the language the user chose, or SYSTEM_LANGUAGE
        choice = self.get_property_or('language', SYSTEM_LANGUAGE)
        if choice == SYSTEM_LANGUAGE:
            return SYSTEM_LANGUAGE
        language = find_supported_language([str(choice)])
        if language is None:
            self._report_once(f'Moodle-DL does not speak the language {choice!r} in config.json. English is used.')
        return language or DEFAULT_LANGUAGE

    def get_language(self) -> str:
        # return the language of the texts for the user
        choice = self.get_language_choice()
        if choice != SYSTEM_LANGUAGE:
            return choice
        # The environment of cron does not name the language that the user sees on the screen.
        saved_language = find_supported_language([str(self.get_property_or('system_language', ''))])
        return saved_language or language_of_environment() or DEFAULT_LANGUAGE

    def remember_system_language(self, language: str | None):
        # saves the language of the system for runs in the background, None if it is not known
        if language is None or language == self.get_property_or('system_language'):
            return
        try:
            with self.in_one_write(may_replace_damaged_file=False):
                self.set_property('system_language', language)
        except OSError as error:
            logging.warning('The language of the system could not be saved: %s', error)

    def get_max_file_size(self) -> int:
        # return the max size in bytes of files that should not be downloaded
        return self.get_option('max_file_size')

    def get_download_also_with_cookie(self) -> bool:
        return self.get_option('download_also_with_cookie')

    def get_view_logging_mods(self) -> list[str]:
        # return the activity types the user allowed to be downloaded although that logs a view
        return [mod for mod in VIEW_LOGGING_MODS if self.get_option(view_logging_option(mod))]

    def get_write_links(self) -> dict:
        # returns what kind of shortcuts should be created
        write_links = {
            'url': self.get_option('write_url_link'),
            'webloc': self.get_option('write_webloc_link'),
            'desktop': self.get_option('write_desktop_link'),
        }
        if self.get_option('write_link'):
            link_type = (
                'webloc' if sys.platform == 'darwin' else 'desktop' if sys.platform.startswith('linux') else 'url'
            )
            write_links[link_type] = True

        return write_links

    def get_download_options(self, opts: MoodleDlOpts) -> DownloadOptions:
        # return the option dictionary for downloading files
        moodle_url, token = self.get_login()
        return DownloadOptions(
            token=token,
            moodle_url=moodle_url,
            view_logging_mods=self.get_view_logging_mods(),
            download_linked_files=self.get_download_linked_files(),
            download_domains_whitelist=self.get_download_domains_whitelist(),
            download_domains_blacklist=self.get_download_domains_blacklist(),
            cookies_text=self.load_cookies_text(),
            yt_dlp_options=self.get_yt_dlp_options(),
            video_passwords=self.get_video_passwords(),
            external_file_downloaders=self.get_external_file_downloaders(),
            write_links=self.get_write_links(),
            download_path=self.get_download_path(),
            global_opts=opts,
            max_file_size=self.get_max_file_size(),
            servers_allowed_without_encryption=frozenset(
                [*self.get_servers_allowed_without_encryption(), *opts.send_token_unencrypted_to]
            ),
        )

    def get_restricted_filenames(self) -> bool:
        return self.get_option('restricted_filenames')

    def get_file_naming(self) -> FileNaming:
        return FileNaming(self.get_restricted_filenames())

    def get_use_http(self) -> bool:
        return self.get_option('use_http')

    def get_download_path(self) -> str:
        # return path of download location
        return self._get_folder('download_path')

    def get_misc_files_path(self) -> str:
        # return path of misc files
        return self._get_folder('misc_files_path')

    def _get_folder(self, key: str) -> str:
        "@raise UnreadableSettingError: No file may go into another folder instead."
        folder = read_or_raise(self._whole_config, key)
        return self.opts.path if folder is None else folder

    def get_folders_for_a_message(self) -> tuple[str, str]:
        "@return: Those for the downloads and for the database, the one of config.json in place of an unreadable one"
        folders = [self.get_option(key) for key in ('download_path', 'misc_files_path')]
        downloads, database = (self.opts.path if folder is None else folder for folder in folders)
        return downloads, database

    def check_folders(self) -> None:
        "@raise UnreadableSettingError: Nothing may be changed in any folder."
        check_folders(self._whole_config)

    def check_settings_of_a_run(self) -> None:
        """
        @raise UnreadableChoiceError: With what the user can do
        @raise UnreadableSettingError: Nobody knows what has to be left out, or where the files go.
        """
        self.check_choice_of_courses()
        check_settings_of_a_run(self._whole_config)

    # ---------------------------- SETTERS ------------------------------------

    def set_servers_allowed_without_encryption(self, servers: list[str], shown_servers: list[str] | None = None):
        """
        @param shown_servers: What the user saw before he changed it. A server that another program has withdrawn or
            allowed since then stays so.
        @raise NoServerError: Nothing is saved.
        """
        read_servers = list(dict.fromkeys(map(read_unencrypted_server, servers)))
        with self.in_one_write():
            saved_servers, is_damaged = self._read_unencrypted_servers()
            if shown_servers is not None and not is_damaged and saved_servers != shown_servers:
                added = [server for server in read_servers if server not in shown_servers]
                kept = [server for server in saved_servers if server in read_servers or server not in shown_servers]
                read_servers = list(dict.fromkeys([*kept, *added]))
            # Without a change, the file keeps what somebody wrote by hand.
            if is_damaged or read_servers != saved_servers:
                self.set_property('send_token_unencrypted_to', read_servers)

    def allow_servers_without_encryption(self, servers: list[str]):
        "In addition to the readable ones of the saved list. @raise NoServerError: Nothing is saved."
        with self.in_one_write():
            self.set_servers_allowed_without_encryption([*self._read_unencrypted_servers()[0], *servers])

    def withdraw_servers_allowed_without_encryption(self):
        self.remove_property('send_token_unencrypted_to')

    def save_login(
        self, moodle_url: MoodleURL, moodle_token: str, moodle_privatetoken: str | None, userid: int, version: int
    ):
        # In one write, so that a token never stands beside the address or the user of another login.
        with self.in_one_write():
            if moodle_privatetoken is None and moodle_token != self.get_property_or('token'):
                self.remove_property('privatetoken')
            self.set_moodle_URL(moodle_url)
            self.set_tokens(moodle_token, moodle_privatetoken)
            self.set_property('userid', userid)
            self.set_property('version', version)

    def remove_login(self):
        "The address stays for the next login."
        with self.in_one_write():
            for key in ('token', 'privatetoken', 'userid', 'version'):
                self.remove_property(key)

    def set_moodle_URL(self, moodle_url: MoodleURL):
        self.set_property('moodle_domain', moodle_url.domain)
        self.set_property('moodle_path', moodle_url.path)
        if moodle_url.use_http is True or self.get_property_or('use_http') is not None:
            self.set_property('use_http', moodle_url.use_http)
        else:
            self.remove_property('use_http')

    def set_tokens(self, moodle_token: str, moodle_privatetoken: str):
        self.set_property('token', moodle_token)
        if moodle_privatetoken is not None:
            self.set_property('privatetoken', moodle_privatetoken)
