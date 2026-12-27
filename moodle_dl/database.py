import logging
import os
import re
import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from sqlite3 import Error
from typing import NamedTuple

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, parse_pluginfile_url
from moodle_dl.types import Course, File, MoodleDlOpts
from moodle_dl.utils import PathTools as PT


class SavedFile(NamedTuple):
    file_id: int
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


def _moodle_path(file: File) -> str | None:
    # Without the site, because its address can change.
    moodle_file = parse_pluginfile_url(file.content_fileurl)
    return moodle_file.path if moodle_file is not None else None


def _module_with_link(link: File) -> str:
    "The prefix only tells how the link is downloaded, for example `cookie_mod-description-label`."
    return re.sub(r'^(url|index_mod|cookie_mod)-description-', '', link.module_modname)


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

            c.execute(sql_create_index_table)
            c.execute(sql_create_index)
            c.execute(sql_create_index2)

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
                or _module_with_link(file1) == _module_with_link(file2)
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

        # Moodle gives neither size nor time of an embedded file, so without the address all would look the same.
        return file1.content_type == file2.content_type == EMBEDDED_FILE_TYPE and _moodle_path(file1) != _moodle_path(
            file2
        )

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
            # These activities have no size and no time, so all of one type look the same.
            and (current_file.view_logging_mod is None or current_file.module_id == stored_file.module_id)
        ):
            return True
        return False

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

    def get_deleted_moodle_files_on_disk(self) -> list[Course]:
        "Entries with the address of a file of Moodle that are not on Moodle anymore, but still on disk."
        courses: dict[int, Course] = {}
        with self._transaction() as cursor:
            cursor.row_factory = sqlite3.Row
            cursor.execute(
                """SELECT * FROM files
                WHERE deleted = 1 AND modified = 0 AND moved = 0 AND content_fileurl LIKE '%pluginfile.php%';"""
            )
            for row in cursor.fetchall():
                if os.path.isfile(row['saved_to']):
                    course = courses.setdefault(row['course_id'], Course(row['course_id'], row['course_fullname']))
                    course.files.append(File.fromRow(row))
        return list(courses.values())

    def replace_link_with_file(self, link: File, file: File):
        """
        The file that was saved for a link in a text is the file itself. It stays where it is.
        @param link: Its old_file, if there is one, becomes an old version of the file
        """
        with self._transaction() as cursor:
            cursor.execute(
                """UPDATE files SET deleted = 0, notified = 1, module_id = :module_id, section_name = :section_name,
                section_id = :section_id, module_name = :module_name, module_modname = :module_modname,
                content_filepath = :content_filepath, content_filename = :content_filename,
                content_fileurl = :content_fileurl, content_type = :content_type,
                content_isexternalfile = :content_isexternalfile
                WHERE file_id = :link_id;""",
                {**file.getMap(), 'link_id': link.file_id},
            )
            self._add_older_versions(cursor, link)

    def store_new_path(self, file: File):
        with self._transaction() as cursor:
            cursor.execute('UPDATE files SET saved_to = ? WHERE file_id = ?;', (file.saved_to, file.file_id))

    @staticmethod
    def _add_older_versions(cursor: sqlite3.Cursor, file: File):
        "One new file can replace several entries. Each one points to the next, so get_old_files() finds them all."
        last_id = file.file_id
        while file.old_file is not None:
            file = file.old_file
            # An entry can already have an older version, which must not get lost.
            while (row := cursor.execute('SELECT old_file_id FROM files WHERE file_id = ?;', (last_id,)).fetchone())[0]:
                last_id = row[0]
            cursor.execute('UPDATE files SET old_file_id = ? WHERE file_id = ?;', (file.file_id, last_id))
            cursor.execute('UPDATE files SET modified = 1, notified = 1 WHERE file_id = ?;', (file.file_id,))
            last_id = file.file_id

    def get_old_files(self) -> list[Course]:
        # get the replaced files, except those that are still the current file under a new name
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
                    WHERE file_id = ?""",
                    (updated_file['old_file_id'],),
                )

                old_file = cursor.fetchone()

                if old_file['saved_to'] not in current_paths:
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
                f"""SELECT file_id, saved_to, content_fileurl, content_type, module_modname
                FROM files WHERE {condition} ORDER BY deleted, file_id DESC;"""
            )
            return [SavedFile(*row) for row in cursor.fetchall()]

    @staticmethod
    def _compare_paths_per_course(
        stored_courses: list[Course], current_courses: list[Course]
    ) -> dict[int, _FilesAtSamePath]:
        "@return: The comparison of each current course that is stored, by the id() of the current course."
        stored_files_of = {course.id: course.files for course in stored_courses}
        return {
            id(course): _FilesAtSamePath(stored_files_of[course.id], course.files)
            for course in current_courses
            if course.id in stored_files_of
        }

    def _get_modified_files(
        self,
        stored_courses: list[Course],
        current_courses: list[Course],
        files_at_same_path: dict[int, _FilesAtSamePath],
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
            for stored_file in stored_course.files:
                matching_file = files_at_same_path[id(same_course_in_current)].current_file_of(stored_file)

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
                # check for moved files

                for current_file in same_course_in_current.files:
                    # Try to find a matching file that was moved
                    if self.file_was_moved(current_file, stored_file):
                        matching_file = current_file
                        # file does still exist
                        break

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
        files_at_same_path: dict[int, _FilesAtSamePath],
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
                if not files_at_same_path[id(current_course)].is_stored(current_file) and not any(
                    self.file_was_moved(current_file, stored_file) for stored_file in same_course_in_stored.files
                ):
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
        files_at_same_path = self._compare_paths_per_course(stored_courses, current_courses)

        changed_courses = self._get_modified_files(stored_courses, current_courses, files_at_same_path)
        # ----------------------------------------------------------

        # check for new files
        changed_courses = self._get_new_files(changed_courses, stored_courses, current_courses, files_at_same_path)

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

    def save_file(self, file: File, course_id: int, course_fullname: str):
        if file.modified:
            self.modifie_file(file, course_id, course_fullname)
        elif file.moved:
            self.move_file(file, course_id, course_fullname)
        else:
            self.new_file(file, course_id, course_fullname)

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

    def move_file(self, file: File, course_id: int, course_fullname: str):
        with self._transaction() as cursor:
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

                cursor.execute(
                    """UPDATE files
                SET notified = 0, moved = 1
                WHERE file_id = :file_id;
                """,
                    data_old,
                )
            else:
                # this should never happen, but the old file is not saved in the
                # file descriptor, so we need to inform about the new file notified = 0
                data_new.update({'modified': 0, 'deleted': 0, 'moved': 0, 'notified': 0})
                cursor.execute(File.INSERT, data_new)

    def modifie_file(self, file: File, course_id: int, course_fullname: str):
        with self._transaction() as cursor:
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
                self._add_older_versions(cursor, file.old_file)
            else:
                # this should never happen, but the old file is not saved in the
                # file descriptor, so we need to inform about the new file
                # notified = 0

                data_new.update({'modified': 0, 'deleted': 0, 'moved': 0, 'notified': 0})
                cursor.execute(File.INSERT, data_new)
