import logging
import sqlite3
import time
from collections.abc import Callable, Hashable, Iterable, Iterator
from contextlib import contextmanager
from sqlite3 import Error
from typing import NamedTuple

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.pluginfile import parse_pluginfile_url
from moodle_dl.types import Course, File, MoodleDlOpts, MovedFile
from moodle_dl.utils import PathTools as PT


class SavedFile(NamedTuple):
    saved_to: str
    content_fileurl: str
    content_type: str
    module_modname: str


class _FilesAtSamePath:
    """
    Finds each stored file of a course in the current files by its path. Several files of an activity can have the same
    path, for example pictures of the intro and of the content. Then the address on Moodle tells which one it is.
    """

    def __init__(self, stored_files: list[File], current_files: list[File]):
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
            for file in candidates_of[id(stored_file)]:
                moodle_path = moodle_paths[id(file)]
                if moodle_path not in found_moodle_paths:
                    self._current_file_of[id(stored_file)] = file
                    if moodle_path is not None:
                        found_moodle_paths.add(moodle_path)
                    break

        # Moodle can list a file twice. Then both belong to the entry.
        self._stored_current_files = {
            id(file)
            for stored_file in stored_files
            if (found_file := self.current_file_of(stored_file)) is not None
            for file in candidates_of[id(stored_file)]
            if moodle_paths[id(file)] in (None, moodle_paths[id(found_file)])
        }

    @staticmethod
    def _find_candidates(stored_files: list[File], current_files: list[File]) -> dict[int, list[File]]:
        "@return: The current files at the path of each stored file, by the id() of the stored file."
        positions_of_paths: dict[tuple, list[int]] = {}
        # Only these can have a stored name that is another one, see StateRecorder.files_have_same_path
        positions_of_cut_names: dict[str, list[int]] = {}
        for position, file in enumerate(current_files):
            # str(), because Moodle can send values of any type
            path = (str(file.module_id), str(file.content_filepath), str(file.content_filename))
            positions_of_paths.setdefault(path, []).append(position)
            if any(PT.ELLIPSIS in name for name in path):
                positions_of_cut_names.setdefault(path[0], []).append(position)

        result = {}
        for stored_file in stored_files:
            path = (str(stored_file.module_id), str(stored_file.content_filepath), str(stored_file.content_filename))
            positions = {*positions_of_paths.get(path, []), *positions_of_cut_names.get(path[0], [])}
            result[id(stored_file)] = [
                current_files[position]
                for position in sorted(positions)
                if StateRecorder.files_have_same_path(current_files[position], stored_file)
            ]
        return result

    def current_file_of(self, stored_file: File) -> File | None:
        return self._current_file_of.get(id(stored_file))

    def is_stored(self, current_file: File) -> bool:
        return id(current_file) in self._stored_current_files


class _MovedFiles:
    """
    Finds the new place of stored files that are gone from their old one. Each stored file explains only one current
    file, and a current file that no stored file explains is new.
    """

    def __init__(self, gone_files: list[File], arrived_files: list[File]):
        "Both are the files of one course that were not found at the same path in the other state."
        self._new_place_of: dict[int, File] = {}
        self._gone = list(gone_files)
        self._arrived = list(arrived_files)

        # The address on Moodle stays when an activity moves to another section or the section gets a new name.
        self._match(lambda file: _with_address(file, file.module_id, file.content_filepath, file.content_filename))
        self._match(_unique_address_key)
        self._match(lambda file: _key(file.module_id, file.content_filepath, file.content_filename))

        # Everything below is only a similar file, so there must be no choice.
        self._match(lambda file: _content_key(file, file.content_filepath, file.content_filename), only_if_unique=True)
        self._match(lambda file: _content_key(file, file.content_filename), only_if_unique=True)
        self._match(lambda file: _content_key(file, file.module_id), only_if_unique=True)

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
                    if id(stored_file) not in matched and StateRecorder.file_was_moved(current_file, stored_file):
                        self._new_place_of[id(stored_file)] = current_file
                        matched.update((id(stored_file), id(current_file)))
                        break
        self._gone = [file for file in self._gone if id(file) not in matched]
        self._arrived = [file for file in self._arrived if id(file) not in matched]

    @staticmethod
    def _place(file: File) -> Hashable:
        return _key(file.section_name, file.module_id, file.content_filepath, file.content_filename, _address(file))

    def new_place_of(self, stored_file: File) -> File | None:
        return self._new_place_of.get(id(stored_file))

    def has_arrived(self, current_file: File) -> bool:
        "Whether the current file is the new place of a stored file."
        return self._place(current_file) in self._places


class _CourseComparison:
    def __init__(self, stored_files: list[File], current_files: list[File]):
        self._at_same_path = _FilesAtSamePath(stored_files, current_files)
        self._moved = _MovedFiles(
            [file for file in stored_files if self._at_same_path.current_file_of(file) is None],
            [file for file in current_files if not self._at_same_path.is_stored(file)],
        )
        self._stored_urls = {
            str(file.content_fileurl)
            for file in stored_files
            if self.current_file_at_same_path(file) is not None
            or self.new_place_of(file) is not None
            or StateRecorder.ignore_deleted(file)
        }

    def current_file_at_same_path(self, stored_file: File) -> File | None:
        return self._at_same_path.current_file_of(stored_file)

    def new_place_of(self, stored_file: File) -> File | None:
        return self._moved.new_place_of(stored_file)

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
    moodle_file = parse_pluginfile_url(file.content_fileurl) if isinstance(file.content_fileurl, str) else None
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


def _unique_address_key(file: File) -> tuple[str, ...] | None:
    # Moodle lists only new posts, so an old post that is not listed keeps its link when a new one has the same link.
    if StateRecorder.ignore_deleted(file) and _moodle_path(file) is None:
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
    if not has_size_and_time or _moodle_path(file) is None or StateRecorder.ignore_deleted(file):
        return None
    return _key(file.content_filesize, file.content_timemodified, *values)


class StateRecorder:
    """
    Saves the state and provides utilities to detect changes in the current
    state against the previous.
    """

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts):
        """
        Initiates the database.
        If no database exists yet, a new one is created.
        @param opts: Moodle-dl options
        """
        self.opts = opts
        self.db_file = PT.make_path(config.get_misc_files_path(), 'moodle_state.db')

        try:
            conn = sqlite3.connect(self.db_file)

            c = conn.cursor()

            sql_create_index_table = """ CREATE TABLE IF NOT EXISTS files (
            course_id integer NOT NULL,
            course_fullname integer NOT NULL,
            module_id integer NOT NULL,
            section_name text NOT NULL,
            module_name text NOT NULL,
            content_filepath text NOT NULL,
            content_filename text NOT NULL,
            content_fileurl text NOT NULL,
            content_filesize integer NOT NULL,
            content_timemodified integer NOT NULL,
            module_modname text NOT NULL,
            content_type text NOT NULL,
            content_isexternalfile text NOT NULL,
            saved_to text NOT NULL,
            time_stamp integer NOT NULL,
            modified integer DEFAULT 0 NOT NULL,
            deleted integer DEFAULT 0 NOT NULL,
            notified integer DEFAULT 0 NOT NULL
            );
            """

            # Create two indices for a faster search.
            sql_create_index = """
            CREATE INDEX IF NOT EXISTS idx_module_id
            ON files (module_id);
            """

            sql_create_index2 = """
            CREATE INDEX IF NOT EXISTS idx_course_id
            ON files (course_id);
            """

            # Relative addresses in saved documents lead to the old path until LocalLinks has updated them.
            sql_create_outdated_links_table = """
            CREATE TABLE IF NOT EXISTS moves_with_outdated_links (
            move_id INTEGER PRIMARY KEY AUTOINCREMENT,
            old_path text NOT NULL,
            new_path text NOT NULL
            );
            """

            c.execute(sql_create_index_table)
            c.execute(sql_create_index)
            c.execute(sql_create_index2)
            c.execute(sql_create_outdated_links_table)

            conn.commit()

            current_version = c.execute('pragma user_version').fetchone()[0]

            # Update Table
            if current_version == 0:
                # Add Hash Column
                sql_create_hash_column = """ALTER TABLE files
                ADD COLUMN hash text NULL;
                """
                c.execute(sql_create_hash_column)
                c.execute("PRAGMA user_version = 1;")
                current_version = 1
                conn.commit()

            if current_version == 1:
                # Add moved Column
                sql_create_moved_column = """ALTER TABLE files
                ADD COLUMN moved integer DEFAULT 0 NOT NULL;
                """
                c.execute(sql_create_moved_column)

                c.execute('PRAGMA user_version = 2;')
                current_version = 2
                conn.commit()

            if current_version == 2:
                # Modified gets a new meaning
                sql_remove_modified_entries = """UPDATE files
                    SET modified = 0
                    WHERE modified = 1;
                """
                c.execute(sql_remove_modified_entries)

                c.execute('PRAGMA user_version = 3;')
                current_version = 3

                conn.commit()

            if current_version == 3:
                # Add file_id Column
                sql_create_new_files_table_1 = """
                ALTER TABLE files
                RENAME TO old_files;
                """

                sql_create_new_files_table_2 = """
                CREATE TABLE IF NOT EXISTS files (
                file_id INTEGER PRIMARY KEY AUTOINCREMENT,
                course_id integer NOT NULL,
                course_fullname integer NOT NULL,
                module_id integer NOT NULL,
                section_name text NOT NULL,
                module_name text NOT NULL,
                content_filepath text NOT NULL,
                content_filename text NOT NULL,
                content_fileurl text NOT NULL,
                content_filesize integer NOT NULL,
                content_timemodified integer NOT NULL,
                module_modname text NOT NULL,
                content_type text NOT NULL,
                content_isexternalfile text NOT NULL,
                saved_to text NOT NULL,
                hash text NULL,
                time_stamp integer NOT NULL,
                old_file_id integer NULL,
                modified integer DEFAULT 0 NOT NULL,
                moved integer DEFAULT 0 NOT NULL,
                deleted integer DEFAULT 0 NOT NULL,
                notified integer DEFAULT 0 NOT NULL
                );"""

                sql_create_new_files_table_3 = """
                INSERT INTO files
                (course_id, course_fullname, module_id, section_name,
                 module_name, content_filepath, content_filename,
                 content_fileurl, content_filesize, content_timemodified,
                 module_modname, content_type, content_isexternalfile,
                 saved_to, time_stamp, modified, deleted, notified, hash,
                 moved)
                SELECT * FROM old_files
                """

                sql_create_new_files_table_4 = """
                DROP TABLE old_files;
                """
                c.execute(sql_create_new_files_table_1)
                c.execute(sql_create_new_files_table_2)
                c.execute(sql_create_new_files_table_3)
                c.execute(sql_create_new_files_table_4)

                c.execute('PRAGMA user_version = 4;')
                current_version = 4

                conn.commit()

            if current_version == 4:
                # Add section_id Column
                sql_create_section_id_column = """ALTER TABLE files
                ADD COLUMN section_id integer DEFAULT 0 NOT NULL;
                """
                c.execute(sql_create_section_id_column)

                c.execute('PRAGMA user_version = 5;')
                current_version = 5
                conn.commit()

            conn.commit()
            logging.debug('Database Version: %s', str(current_version))

            conn.close()

        except Error as error:
            raise RuntimeError(f'Could not create database! Error: {error}') from error

    @staticmethod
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
            )
        ):
            # stop redownloading old description urls. Sorry the  module_modname structure has changed
            return True

        return False

    @staticmethod
    def _is_same_path_or_was_cut_longer(current_path: str, stored_path: str) -> bool:
        if current_path == stored_path:
            return True
        # Only a name that is cut today can differ. This skips the costly check for all other files of a module.
        if not isinstance(current_path, str) or PT.ELLIPSIS not in current_path:
            return False
        current_names, stored_names = current_path.split('/'), stored_path.split('/')
        return len(current_names) == len(stored_names) and all(
            current == stored or PT.is_longer_cut_of(stored, current)
            for current, stored in zip(current_names, stored_names, strict=True)
        )

    @classmethod
    def files_have_same_path(cls, current_file: File, stored_file: File) -> bool:
        # Returns True if the files have the same path attributes

        if (
            current_file.module_id == stored_file.module_id
            and current_file.section_name == stored_file.section_name
            and cls._is_same_path_or_was_cut_longer(current_file.content_filepath, stored_file.content_filepath)
            and cls._is_same_path_or_was_cut_longer(current_file.content_filename, stored_file.content_filename)
            and cls.files_have_same_type(current_file, stored_file)
            and (current_file.content_type != 'description' or current_file.module_name == stored_file.module_name)
        ):
            return True
        return False

    @staticmethod
    def files_are_diffrent(file1: File, file2: File) -> bool:
        # Returns True if these files differ from each other

        # Not sure if this would be a good idea
        #  or file1.module_name != file2.module_name)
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
            # One consideration: or file1.section_name != file2.section_name)
            # But useless if description-links in the course must be unique anyway
        ):
            return True
        return False

    @staticmethod
    def files_are_moveable(file1: File, file2: File) -> bool:
        # Descriptions are not not movable at all
        if file1.content_type == 'description' or file2.content_type == 'description':
            return False
        # HTMLs with no hash are not moveable
        if (file1.content_type == 'html' and file1.hash is None) or (
            file2.content_type == 'html' and file2.hash is None
        ):
            return False
        return True

    @classmethod
    def file_was_moved(cls, current_file: File, stored_file: File) -> bool:
        # Returns True if the file was moved to an other path

        if (
            not cls.files_are_diffrent(current_file, stored_file)
            and cls.files_have_same_type(current_file, stored_file)
            and not cls.files_have_same_path(current_file, stored_file)
            and cls.files_are_moveable(current_file, stored_file)
            and cls._have_same_source(current_file, stored_file)
        ):
            return True
        return False

    @staticmethod
    def _have_same_source(current_file: File, stored_file: File) -> bool:
        if current_file.view_logging_mod is not None:
            # These activities have no size and no time, so all of one type look the same.
            return current_file.module_id == stored_file.module_id
        # The address is all that tells links apart. A file on Moodle can get another address when it is moved.
        return current_file.content_fileurl == stored_file.content_fileurl or (
            _moodle_path(current_file) is not None and _moodle_path(stored_file) is not None
        )

    @staticmethod
    def ignore_deleted(file: File):
        # Returns true if the deleted file should be ignored.
        if file.module_modname.endswith(('forum', 'calendar')):
            return True

        return False

    def get_stored_files(self) -> list[Course]:
        # get all stored files (that are not yet deleted)
        conn = sqlite3.connect(self.db_file)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        stored_courses = []

        cursor.execute(
            """SELECT course_id, course_fullname
            FROM files WHERE deleted = 0 AND modified = 0 AND moved = 0
            GROUP BY course_id;"""
        )

        curse_rows = cursor.fetchall()

        for course_row in curse_rows:
            course = Course(course_row['course_id'], course_row['course_fullname'])

            cursor.execute(
                """SELECT *
                FROM files
                WHERE deleted = 0
                AND modified = 0
                AND moved = 0
                AND course_id = ?;""",
                (course.id,),
            )

            file_rows = cursor.fetchall()

            course.files = []

            for file_row in file_rows:
                notify_file = File.fromRow(file_row)
                course.files.append(notify_file)

            stored_courses.append(course)

        conn.close()
        return stored_courses

    def get_old_files(self) -> list[Course]:
        # get the replaced files. A moved file has only one copy, and at its old path can be a file of the student.
        conn = sqlite3.connect(self.db_file)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        stored_courses = []

        # Entries deleted on Moodle count too, because their files stay on disk.
        cursor.execute('SELECT saved_to FROM files WHERE moved = 0 AND modified = 0;')
        current_paths = {row['saved_to'] for row in cursor.fetchall()}

        cursor.execute(
            """SELECT DISTINCT course_id, course_fullname
            FROM files WHERE old_file_id IS NOT NULL"""
        )

        course_rows = cursor.fetchall()
        for course_row in course_rows:
            course = Course(course_row['course_id'], course_row['course_fullname'])

            cursor.execute(
                """SELECT *
                FROM files
                WHERE course_id = ?
                AND old_file_id IS NOT NULL""",
                (course.id,),
            )

            updated_files = cursor.fetchall()

            course.files = []

            for updated_file in updated_files:
                cursor.execute(
                    """SELECT *
                    FROM files
                    WHERE file_id = ? AND moved = 0""",
                    (updated_file['old_file_id'],),
                )

                old_file = cursor.fetchone()

                if old_file is not None and old_file['saved_to'] not in current_paths:
                    course.files.append(File.fromRow(old_file))

            if course.files:
                stored_courses.append(course)

        conn.close()
        return stored_courses

    def get_saved_documents(self) -> list[SavedFile]:
        """
        Texts from Moodle that were saved as HTML or Markdown, also old versions and those deleted on Moodle.
        Pages of books have the content type "file". Some of them can be HTML files that a teacher uploaded.
        """
        return self._get_saved_files(
            """saved_to != '' AND (
                content_type IN ('description', 'html')
                OR (content_type = 'file' AND module_modname LIKE '%book' AND content_filename = 'index.html')
            )"""
        )

    def get_current_files(self) -> list[SavedFile]:
        "All files except replaced versions. Files that still exist on Moodle come first, then newer ones."
        return self._get_saved_files("saved_to != '' AND modified = 0 AND moved = 0")

    def _get_saved_files(self, condition: str) -> list[SavedFile]:
        with self._transaction() as cursor:
            cursor.execute(
                f"""SELECT saved_to, content_fileurl, content_type, module_modname
                FROM files WHERE {condition} ORDER BY deleted, file_id DESC;"""
            )
            return [SavedFile(*row) for row in cursor.fetchall()]

    @staticmethod
    def _compare_courses(stored_courses: list[Course], current_courses: list[Course]) -> dict[int, _CourseComparison]:
        "@return: The comparison of each current course that is stored, by the id() of the current course."
        stored_files_of = {course.id: course.files for course in stored_courses}
        return {
            id(course): _CourseComparison(stored_files_of[course.id], course.files)
            for course in current_courses
            if course.id in stored_files_of
        }

    def _get_modified_files(
        self,
        stored_courses: list[Course],
        current_courses: list[Course],
        comparisons: dict[int, _CourseComparison],
    ) -> list[Course]:
        # returns courses with modified and deleted files
        changed_courses = []

        for stored_course in stored_courses:
            same_course_in_current = None

            for current_course in current_courses:
                if current_course.id == stored_course.id:
                    same_course_in_current = current_course
                    break

            if same_course_in_current is None:
                # stroed_course does not exist anymore!

                # maybe it would be better
                # to not notify about this changes?
                for stored_file in stored_course.files:
                    stored_file.deleted = True
                    stored_file.notified = False
                changed_courses.append(stored_course)
                # skip the next checks!
                continue

            # there is the same course in the current set
            # so try to find removed files, that are still exist in storage
            # also find modified files
            changed_course = Course(stored_course.id, stored_course.fullname)
            comparison = comparisons[id(same_course_in_current)]
            for stored_file in stored_course.files:
                matching_file = comparison.current_file_at_same_path(stored_file)

                if matching_file is not None:
                    # An matching file was found
                    # Test for modification
                    if self.files_are_diffrent(matching_file, stored_file):
                        # file is modified
                        matching_file.modified = True
                        matching_file.old_file = stored_file
                        changed_course.files.append(matching_file)

                    continue

                # No matching file was found --> file was deleted or moved
                matching_file = comparison.new_place_of(stored_file)

                if matching_file is None and not self.ignore_deleted(stored_file):
                    # No matching file was found --> file was deleted
                    stored_file.deleted = True
                    stored_file.notified = False
                    changed_course.files.append(stored_file)

                elif matching_file is not None:
                    matching_file.moved = True
                    matching_file.old_file = stored_file
                    changed_course.files.append(matching_file)

            if len(changed_course.files) > 0:
                changed_courses.append(changed_course)

        return changed_courses

    def _get_new_files(
        self,
        changed_courses: list[Course],
        stored_courses: list[Course],
        current_courses: list[Course],
        comparisons: dict[int, _CourseComparison],
    ) -> list[Course]:
        # check for new files
        for current_course in current_courses:
            # check if that file does not exist in stored

            same_course_in_stored = None

            for stored_course in stored_courses:
                if stored_course.id == current_course.id:
                    same_course_in_stored = stored_course
                    break

            if same_course_in_stored is None:
                # current_course is not saved yet

                changed_courses.append(current_course)
                # skip the next checks!
                continue

            changed_course = Course(current_course.id, current_course.fullname)
            for current_file in current_course.files:
                if comparisons[id(current_course)].is_new(current_file):
                    changed_course.files.append(current_file)

            if len(changed_course.files) > 0:
                matched_changed_course = None
                for ch_course in changed_courses:
                    if ch_course.id == changed_course.id:
                        matched_changed_course = ch_course
                        break
                if matched_changed_course is None:
                    changed_courses.append(changed_course)
                else:
                    matched_changed_course.files += changed_course.files
        return changed_courses

    def changes_of_new_version(self, current_courses: list[Course]) -> list[Course]:
        # all changes are stored inside changed_courses,
        # as a list of changed courses
        changed_courses = []

        # this is kind of bad code ... maybe someone can fix it

        # we need to check if there are files stored that
        # are no longer exists on Moodle => deleted
        # And if there are files that are already existing
        # check if they are modified => modified

        # later check for new files

        # first get all stored files (that are not yet deleted)
        stored_courses = self.get_stored_files()
        comparisons = self._compare_courses(stored_courses, current_courses)

        changed_courses = self._get_modified_files(stored_courses, current_courses, comparisons)
        # ----------------------------------------------------------

        # check for new files
        changed_courses = self._get_new_files(changed_courses, stored_courses, current_courses, comparisons)

        return changed_courses

    def get_last_timestamp_per_mod_module(self) -> dict[str, dict[int, int]]:
        """
        Returns a dict per mod of timestamps per course module id
        Like:
        {
            "forum": {
                345: 12345623466,
                346: 12345623531,
            }
        }
        """

        conn = sqlite3.connect(self.db_file)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        mod_forum_dict = {}
        mod_calendar_dict = {}

        cursor.execute(
            """SELECT module_id, max(content_timemodified) as content_timemodified
            FROM files WHERE module_modname = 'forum' AND content_type = 'description'
            GROUP BY module_id;"""
        )

        curse_rows = cursor.fetchall()

        for course_row in curse_rows:
            mod_forum_dict[course_row['module_id']] = course_row['content_timemodified']

        cursor.execute(
            """SELECT module_id, max(content_timemodified) as content_timemodified
            FROM files WHERE module_modname = 'calendar' AND content_type = 'html'
            GROUP BY module_id;"""
        )

        course_row = cursor.fetchone()
        if course_row is not None:
            mod_calendar_dict[course_row['module_id']] = course_row['content_timemodified']

        conn.close()

        return {'forum': mod_forum_dict, 'calendar': mod_calendar_dict}

    def changes_to_notify(self) -> list[Course]:
        changed_courses = []

        conn = sqlite3.connect(self.db_file)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        cursor.execute(
            """SELECT course_id, course_fullname
            FROM files WHERE notified = 0 GROUP BY course_id;"""
        )

        curse_rows = cursor.fetchall()

        for course_row in curse_rows:
            course = Course(course_row['course_id'], course_row['course_fullname'])

            cursor.execute(
                """SELECT *
                FROM files WHERE notified = 0 AND course_id = ?;""",
                (course.id,),
            )

            file_rows = cursor.fetchall()

            course.files = []

            for file_row in file_rows:
                notify_file = File.fromRow(file_row)
                if notify_file.modified or notify_file.moved:
                    # add reference to new file

                    cursor.execute(
                        """SELECT *
                        FROM files
                        WHERE old_file_id = ?;""",
                        (notify_file.file_id,),
                    )

                    file_row = cursor.fetchone()
                    if file_row is not None:
                        notify_file.new_file = File.fromRow(file_row)

                course.files.append(notify_file)

            changed_courses.append(course)

        conn.close()
        return changed_courses

    def notified(self, courses: list[Course]):
        # saves that a notification with the changes where send

        with self._transaction() as cursor:
            for course in courses:
                course_id = course.id

                for file in course.files:
                    data = {'course_id': course_id}
                    data.update(file.getMap())

                    cursor.execute(
                        """UPDATE files
                        SET notified = 1
                        WHERE file_id = :file_id;
                        """,
                        data,
                    )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Cursor]:
        "Commit on success. On an error, roll back and close, because an open transaction locks the database."
        conn = sqlite3.connect(self.db_file)
        try:
            with conn:
                yield conn.cursor()
        finally:
            conn.close()

    def save_file(self, file: File, course_id: int, course_fullname: str, moved_file: MovedFile | None = None):
        "@param moved_file: Set if saved documents can have links to the old path of the file"
        if file.modified:
            self.modifie_file(file, course_id, course_fullname, moved_file)
        elif file.moved:
            self.move_file(file, course_id, course_fullname, moved_file)
        else:
            self.new_file(file, course_id, course_fullname)

    @staticmethod
    def _remember_outdated_links(cursor: sqlite3.Cursor, moved_file: MovedFile | None):
        if moved_file is not None:
            cursor.execute(
                'INSERT INTO moves_with_outdated_links (old_path, new_path) VALUES (?, ?);',
                (moved_file.old_path, moved_file.new_path),
            )

    def get_moves_with_outdated_links(self) -> list[MovedFile]:
        "The moves since the links in the saved documents were updated, oldest first."
        with self._transaction() as cursor:
            cursor.execute('SELECT old_path, new_path FROM moves_with_outdated_links ORDER BY move_id;')
            return [MovedFile(*row) for row in cursor.fetchall()]

    def forget_moves_with_outdated_links(self):
        with self._transaction() as cursor:
            cursor.execute('DELETE FROM moves_with_outdated_links;')

    def get_ids_of_modules_with_logged_view(self) -> set[int]:
        "The course module ids whose page was opened, also if the download failed."
        with self._transaction() as cursor:
            # The entry that replaced a moved or modified one counts instead, so removing it allows another try.
            cursor.execute(
                """SELECT DISTINCT module_id FROM files
                WHERE content_type = 'cookie_mod' AND moved = 0 AND modified = 0;"""
            )
            return {row[0] for row in cursor.fetchall()}

    def restore_reappeared_activities(self, online_module_ids: Iterable[int]):
        """
        An activity whose page was opened and that a teacher hid and shows again counts as stored again. Otherwise it
        would be a new activity, and its page would be opened once more.
        """
        with self._transaction() as cursor:
            # Older versions downloaded such an activity again, so it can have several deleted entries and a stored one.
            cursor.executemany(
                """UPDATE files SET deleted = 0, notified = 1
                WHERE file_id = (
                    SELECT MAX(file_id) FROM files
                    WHERE content_type = 'cookie_mod' AND moved = 0 AND modified = 0 AND module_id = :module_id
                    GROUP BY module_id HAVING MIN(deleted) = 1
                );""",
                [{'module_id': module_id} for module_id in online_module_ids],
            )

    def start_logged_view(self, file: File, course_id: int, course_fullname: str):
        """
        Store the file before its page is opened, so that no later run opens the page again, whatever happens next.
        It counts as notified, because there is nothing to report until finish_logged_view().
        """
        with self._transaction() as cursor:
            data = {'course_id': course_id, 'course_fullname': course_fullname, **file.getMap()}
            data.update({'modified': 0, 'deleted': 0, 'moved': 0, 'notified': 1, 'time_stamp': int(time.time())})
            cursor.execute(File.INSERT, data)
            file.file_id = cursor.lastrowid

    def finish_logged_view(self, file: File):
        "The download that began with start_logged_view() has a result that can be reported."
        with self._transaction() as cursor:
            cursor.execute(
                'UPDATE files SET saved_to = ?, time_stamp = ?, notified = 0 WHERE file_id = ?;',
                (file.saved_to, int(time.time()), file.file_id),
            )
            if cursor.rowcount != 1:
                raise ValueError(f'{file.module_name!r} has no entry from start_logged_view()')

    def new_file(self, file: File, course_id: int, course_fullname: str):
        # saves a file to index

        with self._transaction() as cursor:
            data = {'course_id': course_id, 'course_fullname': course_fullname}
            data.update(file.getMap())

            data.update({'modified': 0, 'deleted': 0, 'moved': 0, 'notified': 0})

            cursor.execute(File.INSERT, data)

    def batch_delete_files(self, courses: list[Course]):
        with self._transaction() as cursor:
            for course in courses:
                for file in course.files:
                    if file.deleted:
                        data = {'course_id': course.id, 'course_fullname': course.fullname}
                        data.update(file.getMap())
                        # A download that never succeeded is no deleted file worth a message.
                        is_known_to_user = file.view_logging_mod is None or file.saved_to != ''
                        data['notified'] = 0 if is_known_to_user else 1

                        cursor.execute(
                            """UPDATE files
                            SET notified = :notified, deleted = 1, time_stamp = :time_stamp
                            WHERE file_id = :file_id;
                            """,
                            data,
                        )

    def batch_delete_files_from_db(self, files: list[File]):
        with self._transaction() as cursor:
            for file in files:
                cursor.execute(
                    """UPDATE files
                    SET old_file_id = NULL
                    WHERE old_file_id = ?
                    """,
                    (file.file_id,),
                )

                data = {}
                data.update(file.getMap())

                cursor.execute(
                    """DELETE FROM files
                    WHERE file_id = :file_id
                    """,
                    data,
                )

    def move_file(self, file: File, course_id: int, course_fullname: str, moved_file: MovedFile | None = None):
        with self._transaction() as cursor:
            self._remember_outdated_links(cursor, moved_file)
            data_new = {'course_id': course_id, 'course_fullname': course_fullname}
            data_new.update(file.getMap())

            if file.old_file is not None:
                # insert a new file, but it is already notified because the same file already exists as moved
                data_new.update(
                    {'old_file_id': file.old_file.file_id, 'modified': 0, 'moved': 0, 'deleted': 0, 'notified': 1}
                )
                cursor.execute(File.INSERT, data_new)

                data_old = {'course_id': course_id, 'course_fullname': course_fullname}
                data_old.update(file.old_file.getMap())
                # Without a new path, nothing changed for the user.
                data_old['notified'] = 1 if file.saved_to == file.old_file.saved_to else 0

                cursor.execute(
                    """UPDATE files
                SET notified = :notified, moved = 1
                WHERE file_id = :file_id;
                """,
                    data_old,
                )
            else:
                # this should never happen, but the old file is not saved in the
                # file descriptor, so we need to inform about the new file notified = 0
                data_new.update({'modified': 0, 'deleted': 0, 'moved': 0, 'notified': 0})
                cursor.execute(File.INSERT, data_new)

    def modifie_file(self, file: File, course_id: int, course_fullname: str, moved_file: MovedFile | None = None):
        with self._transaction() as cursor:
            self._remember_outdated_links(cursor, moved_file)
            data_new = {'course_id': course_id, 'course_fullname': course_fullname}
            data_new.update(file.getMap())

            if file.old_file is not None:
                # insert a new file,
                # but it is already notified because the same file already exists
                # as modified
                data_new.update(
                    {'old_file_id': file.old_file.file_id, 'modified': 0, 'moved': 0, 'deleted': 0, 'notified': 1}
                )
                cursor.execute(File.INSERT, data_new)

                data_old = {'course_id': course_id, 'course_fullname': course_fullname}
                data_old.update(file.old_file.getMap())

                cursor.execute(
                    """UPDATE files
                SET notified = 0, modified = 1,
                saved_to = :saved_to
                WHERE file_id = :file_id;
                """,
                    data_old,
                )
            else:
                # this should never happen, but the old file is not saved in the
                # file descriptor, so we need to inform about the new file
                # notified = 0

                data_new.update({'modified': 0, 'deleted': 0, 'moved': 0, 'notified': 0})
                cursor.execute(File.INSERT, data_new)
