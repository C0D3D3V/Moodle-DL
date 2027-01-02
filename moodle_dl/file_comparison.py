"""Compares the stored files of a course with those that Moodle lists now: same, moved or new."""

import re
from collections.abc import Callable, Hashable

from moodle_dl.file_naming import NAMING_IN_LISTS, FileNaming, is_longer_cut_of
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, parse_pluginfile_url
from moodle_dl.names_of_activities import find_role, has_own_folder, is_other_name
from moodle_dl.types import File
from moodle_dl.utils import PathTools as PT


class _FilesAtSamePath:
    """
    Finds each stored file of a course in the current files by its path. Several files of an activity can have the same
    path, for example pictures of the intro and of the content. Then the address on Moodle tells which one it is.
    """

    def __init__(
        self,
        stored_files: list[File],
        current_files: list[File],
        is_unread: Callable[[File], bool],
        naming: FileNaming,
    ):
        moodle_paths = {id(file): _moodle_path(file) for file in [*stored_files, *current_files]}
        candidates_of = self._find_candidates(stored_files, current_files)

        self._current_file_of: dict[int, File] = {}
        found_moodle_paths = set()
        for stored_file in stored_files:
            moodle_path = moodle_paths[id(stored_file)]
            for file in candidates_of[id(stored_file)]:
                if moodle_path is not None and moodle_paths[id(file)] == moodle_path:
                    self._current_file_of[id(stored_file)] = file
                    found_moodle_paths.add(moodle_path)
                    break

        # The address of a replaced file can be new. A file that belongs to another entry can not be the replacement.
        for stored_file in stored_files:
            if id(stored_file) in self._current_file_of:
                continue
            if moodle_paths[id(stored_file)] is not None and is_unread(stored_file):
                # Moodle did not list it, so a file with another address is not its replacement.
                continue
            for file in candidates_of[id(stored_file)]:
                moodle_path = moodle_paths[id(file)]
                if moodle_path not in found_moodle_paths:
                    self._current_file_of[id(stored_file)] = file
                    if moodle_path is not None:
                        found_moodle_paths.add(moodle_path)
                    break

        self._replaced_ids = self._drop_all_but_one_entry_with_an_old_name(stored_files, naming)

        # Moodle can list a file twice. Then both belong to the entry.
        self._stored_current_files = {
            id(file)
            for stored_file in stored_files
            if (found_file := self.current_file_of(stored_file)) is not None
            for file in candidates_of[id(stored_file)]
            if moodle_paths[id(file)] in (None, moodle_paths[id(found_file)])
        }

    def _drop_all_but_one_entry_with_an_old_name(self, stored_files: list[File], naming: FileNaming) -> set[int]:
        """
        An archive can have a file once for each name that its activity had. Only one of them goes to the present name.
        @return: The id() of the other entries with an old name, which stay where they are
        """
        entries_of_file: dict[int, list[File]] = {}
        for stored_file in stored_files:
            if (file := self.current_file_of(stored_file)) is not None:
                entries_of_file.setdefault(id(file), []).append(stored_file)

        replaced_ids = set()
        for entries in entries_of_file.values():
            if len(entries) < 2:
                continue
            file = self.current_file_of(entries[0])
            outdated = [entry for entry in entries if _has_old_name_of_activity(file, entry, naming)]
            if len(outdated) == len(entries):
                outdated.remove(max(outdated, key=lambda entry: entry.file_id or 0))
            replaced_ids.update(map(id, outdated))
        for entry_id in replaced_ids:
            del self._current_file_of[entry_id]
        return replaced_ids

    @staticmethod
    def _find_candidates(stored_files: list[File], current_files: list[File]) -> dict[int, list[File]]:
        "@return: The current files at the path of each stored file, by the id() of the stored file."
        positions_of_paths: dict[tuple, list[int]] = {}
        # Only these can have a stored name that is another one, see files_have_same_path
        positions_of_cut_names: dict[str, list[int]] = {}
        positions_of_former_paths: dict[tuple, int] = {}
        positions_of_roles: dict[tuple, int] = {}
        stored_paths = {
            (str(file.module_id), str(file.content_filepath), str(file.content_filename)) for file in stored_files
        }
        for position, file in enumerate(current_files):
            # str(), because Moodle can send values of any type
            path = (str(file.module_id), str(file.content_filepath), str(file.content_filename))
            positions_of_paths.setdefault(path, []).append(position)
            if any(PT.ELLIPSIS in name for name in path):
                positions_of_cut_names.setdefault(path[0], []).append(position)
            if path not in stored_paths:
                for name in file.former_filenames:
                    # An entry has only one successor.
                    positions_of_former_paths.setdefault((*path[:2], name), position)
            for role in _find_roles(file):
                positions_of_roles.setdefault((*path[:2], str(file.content_type), role), position)

        result = {}
        for stored_file in stored_files:
            path = (str(stored_file.module_id), str(stored_file.content_filepath), str(stored_file.content_filename))
            positions = {*positions_of_paths.get(path, []), *positions_of_cut_names.get(path[0], [])}
            if path not in positions_of_paths and path in positions_of_former_paths:
                positions.add(positions_of_former_paths[path])
            candidates = [
                current_files[position]
                for position in sorted(positions)
                if files_have_same_path(current_files[position], stored_file)
            ]
            if not candidates and positions_of_roles:
                position = positions_of_roles.get((*path[:2], str(stored_file.content_type), find_role(stored_file)))
                if position is not None and files_have_same_path(current_files[position], stored_file):
                    candidates = [current_files[position]]
            result[id(stored_file)] = candidates
        return result

    def current_file_of(self, stored_file: File) -> File | None:
        return self._current_file_of.get(id(stored_file))

    def is_replaced(self, stored_file: File) -> bool:
        "Whether another entry of the same file has the present name of the activity, or is at least newer."
        return id(stored_file) in self._replaced_ids

    def is_stored(self, current_file: File) -> bool:
        return id(current_file) in self._stored_current_files


class _MovedFiles:
    """
    Finds the new place of stored files that are gone from their old one. Each stored file explains only one current
    file, and a current file that no stored file explains is new.
    """

    def __init__(self, gone_files: list[File], arrived_files: list[File], is_unread: Callable[[File], bool]):
        """
        Both are the files of one course that were not found at the same path in the other state.
        @param is_unread: Whether Moodle did not list the part of an activity that a stored file belongs to
        """
        self._new_place_of: dict[int, File] = {}
        self._gone = list(gone_files)
        self._arrived = list(arrived_files)

        # The address on Moodle stays when an activity moves to another section or the section gets a new name.
        self._match(lambda file: _with_address(file, file.activity_key, file.content_filepath, file.content_filename))
        self._match(_key_of_generated_page)

        # A stored file that Moodle did not list is probably not gone. So a file that is only similar is another one.
        self._gone = [file for file in self._gone if not is_unread(file)]

        self._match(_address_key_if_gone_for_sure)
        self._match(lambda file: _key(file.activity_key, file.content_filepath, file.content_filename))

        # Everything below is only a similar file, so there must be no choice.
        self._match(lambda file: _content_key(file, file.content_filepath, file.content_filename), only_if_unique=True)
        self._match(lambda file: _content_key(file, file.content_filename), only_if_unique=True)
        self._match(lambda file: _content_key(file, file.activity_key), only_if_unique=True)

        # Moodle can list a file twice.
        self._places = {self._place(file) for file in self._new_place_of.values()}

    def _match(self, key_of: Callable[[File], Hashable | None], only_if_unique: bool = False) -> None:
        if not self._gone or not self._arrived:
            return
        gone_by_key: dict[Hashable, list[File]] = {}
        for stored_file in self._gone:
            gone_by_key.setdefault(key_of(stored_file), []).append(stored_file)
        arrived_by_key: dict[Hashable, list[File]] = {}
        for current_file in self._arrived:
            arrived_by_key.setdefault(key_of(current_file), []).append(current_file)

        matched = set()
        for key, current_files in arrived_by_key.items():
            stored_files = gone_by_key.get(key, [])
            if key is None or (only_if_unique and (len(current_files) > 1 or len(stored_files) > 1)):
                continue
            for current_file in current_files:
                for stored_file in stored_files:
                    if id(stored_file) not in matched and file_was_moved(current_file, stored_file):
                        self._new_place_of[id(stored_file)] = current_file
                        matched.update((id(stored_file), id(current_file)))
                        break
        self._gone = [file for file in self._gone if id(file) not in matched]
        self._arrived = [file for file in self._arrived if id(file) not in matched]

    @staticmethod
    def _place(file: File) -> Hashable:
        return _key(
            file.section_path,
            file.module_id,
            file.content_type,
            file.content_filepath,
            file.content_filename,
            _address(file),
        )

    def new_place_of(self, stored_file: File) -> File | None:
        return self._new_place_of.get(id(stored_file))

    def has_arrived(self, current_file: File) -> bool:
        "Whether the current file is the new place of a stored file."
        return self._place(current_file) in self._places


class CourseComparison:
    def __init__(
        self,
        stored_files: list[File],
        current_files: list[File],
        is_unread: Callable[[File], bool] = lambda _file: False,
        naming: FileNaming = NAMING_IN_LISTS,
    ):
        "@param is_unread: Whether Moodle did not list the part of an activity that a stored file belongs to"
        self._at_same_path = _FilesAtSamePath(stored_files, current_files, is_unread, naming)
        self._moved = _MovedFiles(
            [
                file
                for file in stored_files
                if self._at_same_path.current_file_of(file) is None and not self._at_same_path.is_replaced(file)
            ],
            [file for file in current_files if not self._at_same_path.is_stored(file)],
            is_unread,
        )
        self._texts = {_key(file.activity_key, file.content_filename) for file in current_files if is_intro(file)}
        self._stored_urls = {
            str(file.content_fileurl)
            for file in stored_files
            if self.current_file_at_same_path(file) is not None
            or self.new_place_of(file) is not None
            or ignore_deleted(file)
            or is_unread(file)
        }

    def current_file_at_same_path(self, stored_file: File) -> File | None:
        return self._at_same_path.current_file_of(stored_file)

    def new_place_of(self, stored_file: File) -> File | None:
        new_place = self._moved.new_place_of(stored_file)
        return None if new_place is not None and _is_shown_again_in_a_new_post(new_place) else new_place

    def stays_behind(self, stored_file: File) -> bool:
        "Whether the file is at another place now, and this entry is only an old copy of it."
        return self._at_same_path.is_replaced(stored_file) or self.is_saved_again(stored_file)

    def is_saved_again(self, stored_file: File) -> bool:
        "Whether it is an intro that Moodle lists at another place. This holds for a forum too, unlike for its posts."
        return (
            is_intro(stored_file)
            and self.current_file_at_same_path(stored_file) is None
            and _key(stored_file.activity_key, stored_file.content_filename) in self._texts
        )

    def is_new(self, current_file: File) -> bool:
        # A link that several descriptions share is downloaded once, see MoodleService.filter_courses.
        is_stored_link = (
            current_file.content_type == 'description-url' and str(current_file.content_fileurl) in self._stored_urls
        )
        return not (
            is_stored_link or self._at_same_path.is_stored(current_file) or self._moved.has_arrived(current_file)
        )


def _moodle_path(file: File) -> str | None:
    # Without the site, because its address can change.
    moodle_file = parse_pluginfile_url(file.content_fileurl)
    return moodle_file.path if moodle_file is not None else None


def _key(*values) -> tuple[str, ...]:
    # str(), because Moodle can send values of any type
    return tuple(str(value) for value in values)


def _address(file: File) -> str:
    "What identifies the file on Moodle, empty if nothing does."
    if file.view_logging_mod is not None:
        # Each of these activities is one file.
        return f'activity {file.module_id}'
    return _moodle_path(file) or str(file.content_fileurl or '')


def _with_address(file: File, *values) -> tuple[str, ...] | None:
    address = _address(file)
    return _key(address, *values) if address else None


def _key_of_generated_page(file: File) -> tuple[str, ...] | None:
    if file.content_type != 'html':
        return None
    return _key(file.activity_key, file.content_filepath, find_role(file) or file.content_filename)


def is_intro(file: File) -> bool:
    # Each post of a forum lies in the folder of its discussion. All summaries of sections have the module id 0.
    return file.content_type == 'description' and file.module_id != 0 and not file.content_filepath.strip('/')


def _is_shown_again_in_a_new_post(file: File) -> bool:
    # Moodle lists only new posts, so the picture of an old post that a new one shows again has not moved. The intro
    # of a forum is always listed. It is the text that is optional.
    return (
        file.content_type == EMBEDDED_FILE_TYPE and file.module_modname.endswith('forum') and not file.has_optional_text
    )


def _has_old_name_of_activity(file: File, entry: File, naming: FileNaming) -> bool:
    # Without an own folder, only the files that are named after the activity have its name in their path.
    return (has_own_folder(file) or find_role(entry) is not None) and is_other_name(
        naming, file.module_name, entry.module_name, is_file=False
    )


def _find_roles(file: File) -> set[str]:
    "Also those of its former names, see names_of_activities.find_role()"
    return {find_role(file, name) for name in (file.content_filename, *file.former_filenames)} - {None}


def _have_same_filename(current_file: File, stored_file: File) -> bool:
    if _is_same_path_or_was_cut_longer(current_file.content_filename, stored_file.content_filename):
        return True
    # A filename also differs under another naming rule, see FileNaming.
    role = find_role(stored_file) if current_file.module_name != stored_file.module_name else None
    return role is not None and role in _find_roles(current_file)


def _address_key_if_gone_for_sure(file: File) -> tuple[str, ...] | None:
    # Moodle lists only new posts, so an old post that is not listed keeps its link when a new one has the same link.
    if ignore_deleted(file) and _moodle_path(file) is None:
        return None
    return _with_address(file)


def _content_key(file: File, *values) -> tuple[str, ...] | None:
    """
    Together with the name or the activity, size and time tell that two files have the same content. That is not enough
    for files without a size or time, and not for kinds that Moodle does not list completely in each sync.
    """
    has_size_and_time = all(
        isinstance(value, int) and value > 0 for value in (file.content_filesize, file.content_timemodified)
    )
    if not has_size_and_time or _moodle_path(file) is None or ignore_deleted(file):
        return None
    return _key(file.content_filesize, file.content_timemodified, *values)


def _module_with_link(link: File) -> str:
    "The prefix only tells how the link is downloaded, for example `cookie_mod-description-label`."
    return re.sub(r'^(url|index_mod|cookie_mod)-description-', '', link.module_modname)


def files_have_same_type(file1: File, file2: File) -> bool:
    # Returns True if the files have the same type attributes

    if file1.content_type == file2.content_type and file1.module_modname == file2.module_modname:
        return True

    elif (
        file1.content_type == 'description-url'
        and file1.content_type == file2.content_type
        and (
            file1.module_modname.startswith(file2.module_modname)
            or file2.module_modname.startswith(file1.module_modname)
            or _module_with_link(file1) == _module_with_link(file2)
        )
    ):
        # Archives of older versions have links with other forms of module_modname, which must not count as new.
        return True

    return False


def _is_same_path_or_was_cut_longer(current_path: str, stored_path: str) -> bool:
    if current_path == stored_path:
        return True
    # Only a name that is cut today can differ. This skips the costly check for all other files of a module.
    if not isinstance(current_path, str) or PT.ELLIPSIS not in current_path:
        return False
    current_names, stored_names = current_path.split('/'), stored_path.split('/')
    return len(current_names) == len(stored_names) and all(
        current == stored or is_longer_cut_of(stored, current)
        for current, stored in zip(current_names, stored_names, strict=True)
    )


def files_have_same_path(current_file: File, stored_file: File) -> bool:
    # Returns True if the files have the same path attributes. The name of the activity does not count, see
    # names_of_activities.is_path_outdated()

    if (
        current_file.activity_key == stored_file.activity_key
        and current_file.section_path == stored_file.section_path
        and _is_same_path_or_was_cut_longer(current_file.content_filepath, stored_file.content_filepath)
        and (
            _have_same_filename(current_file, stored_file)
            or stored_file.content_filename in current_file.former_filenames
        )
        and files_have_same_type(current_file, stored_file)
    ):
        return True
    return False


def files_are_different(file1: File, file2: File) -> bool:
    # Returns True if these files differ from each other

    if file1.content_filesize != file2.content_filesize or (
        file1.content_fileurl != file2.content_fileurl and file1.content_timemodified != file2.content_timemodified
    ):
        return True
    if (
        file1.content_type in ('description', 'html')
        and file1.content_type == file2.content_type
        and (file1.hash != file2.hash or file1.content_timemodified != file2.content_timemodified)
    ):
        return True

    if (
        file1.content_type == 'description-url'
        and file1.content_type == file2.content_type
        and file1.content_fileurl != file2.content_fileurl
    ):
        return True

    # Moodle gives neither size nor time of an embedded file, so without the address all would look the same.
    return file1.content_type == file2.content_type == EMBEDDED_FILE_TYPE and _moodle_path(file1) != _moodle_path(file2)


def has_same_text(file1: File, file2: File) -> bool:
    "False for a page, because its hash does not tell its content."
    return (
        file1.content_type == file2.content_type == 'description'
        and file1.hash is not None
        and (file1.hash, file1.content_filesize) == (file2.hash, file2.content_filesize)
    )


def files_are_moveable(file1: File, file2: File) -> bool:
    # Descriptions are not not movable at all
    if file1.content_type == 'description' or file2.content_type == 'description':
        return False
    # HTMLs with no hash are not moveable
    if (file1.content_type == 'html' and file1.hash is None) or (file2.content_type == 'html' and file2.hash is None):
        return False
    return True


def take_over_stored_versions(stored_files: list[File], current_files: list[File]) -> set[str]:
    """
    Give current files the time and hash of the stored one if they bring nothing the student should get: a page that
    would replace a complete one with a shorter or not newer one, and a text that only has another time.
    Call it before CourseComparison, which then finds these files unchanged.
    @return: The names of the activities whose complete page stays
    """
    names_of_kept_activities = set()
    stored_files_of: dict[tuple, list[File]] = {}
    for stored_file in stored_files:
        stored_files_of.setdefault(_key(stored_file.activity_key, stored_file.content_type), []).append(stored_file)

    for current_file in current_files:
        stored_files_of_type = stored_files_of.get(_key(current_file.activity_key, current_file.content_type), [])
        if current_file.is_as_complete is not None:
            _keep_page_that_shows_as_much(stored_files_of_type, current_file)
        elif current_file.lacks_parts or current_file.ignores_time:
            names_of_kept_activities |= _keep_better_or_equal_text(stored_files_of_type, current_file)
    return names_of_kept_activities


def _keep_page_that_shows_as_much(stored_files: list[File], current_file: File) -> None:
    "Otherwise the page shows more now, for example new feedback, and replaces the stored one."
    for stored_file in stored_files:
        has_same_time = current_file.content_timemodified == stored_file.content_timemodified
        if has_same_time and current_file.is_as_complete(stored_file):
            current_file.hash = stored_file.hash
            return


def _keep_better_or_equal_text(stored_files: list[File], current_file: File) -> set[str]:
    "@return: The name of the activity if its stored page is the better one"
    for stored_file in stored_files:
        if not (
            files_have_same_type(current_file, stored_file)
            and _is_same_path_or_was_cut_longer(current_file.content_filepath, stored_file.content_filepath)
            and _have_same_filename(current_file, stored_file)
        ):
            continue
        is_worse = _is_worse(current_file, stored_file)
        if is_worse or (current_file.ignores_time and current_file.hash == stored_file.hash):
            current_file.hash = stored_file.hash
            current_file.content_timemodified = stored_file.content_timemodified
            return {stored_file.module_name} if is_worse else set()
    return set()


def take_over_texts_before_a_move(stored_files: list[File], current_files: list[File]) -> None:
    """
    Give a text that differs from a stored one only by the address of the Moodle its hash and size, because the stored
    text itself is not known. Call it before all other comparisons.
    """
    stored_texts: dict[tuple, dict[str | None, set[int]]] = {}
    for file in stored_files:
        texts = stored_texts.setdefault(_key(file.content_type, file.content_filename), {})
        texts.setdefault(file.hash, set()).add(file.content_filesize)
    for file in current_files:
        sizes_of_hash = stored_texts.get(_key(file.content_type, file.content_filename), {})
        if file.content_filesize in sizes_of_hash.get(file.hash, ()):
            continue
        for old_hash, old_size in file.texts_before_a_move:
            sizes = sizes_of_hash.get(old_hash, set())
            if old_size in sizes or (sizes and old_hash != file.hash):
                file.hash = old_hash
                file.content_filesize = old_size if old_size in sizes else min(sizes)
                break


def _is_worse(current_file: File, stored_file: File) -> bool:
    if not current_file.lacks_parts or stored_file.lacks_parts:
        return False
    omitted_part = current_file.oldest_omitted_part
    # The stored file can not have a part that was created later.
    has_omitted_part = omitted_part is not None and omitted_part <= stored_file.content_timemodified
    return has_omitted_part or current_file.content_timemodified <= stored_file.content_timemodified


def file_was_moved(current_file: File, stored_file: File) -> bool:
    # Returns True if the file was moved to an other path

    if (
        not files_are_different(current_file, stored_file)
        and files_have_same_type(current_file, stored_file)
        and not files_have_same_path(current_file, stored_file)
        and files_are_moveable(current_file, stored_file)
        and _have_same_source(current_file, stored_file)
        and (current_file.content_type != 'html' or _have_same_filename(current_file, stored_file))
    ):
        return True
    return False


def _have_same_source(current_file: File, stored_file: File) -> bool:
    if current_file.view_logging_mod is not None:
        # These activities have no size and no time, so all of one type look the same.
        return current_file.module_id == stored_file.module_id
    # The address is all that tells links apart. A file on Moodle can get another address when it is moved.
    return current_file.content_fileurl == stored_file.content_fileurl or (
        _moodle_path(current_file) is not None and _moodle_path(stored_file) is not None
    )


def can_be_listed_only_once(file: File) -> bool:
    """
    Moodle is asked only for newer posts and later events. The intro of a forum is listed in each sync, but nothing
    tells its embedded files from those of a post.
    """
    return file.module_modname.endswith(('forum', 'calendar'))


def ignore_deleted(file: File) -> bool:
    """
    Whether a file that Moodle does not list can still exist there. It can if the entry has the instance id, because
    Moodle lists it with the course module id now.
    """
    return file.has_instance_id or can_be_listed_only_once(file)
