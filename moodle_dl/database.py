import hashlib
import json
import logging
import os
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from sqlite3 import Error
from typing import NamedTuple

from moodle_dl.config import ConfigHelper
from moodle_dl.file_comparison import (
    CourseComparison,
    files_are_different,
    has_same_text,
    ignore_deleted,
    is_intro,
    take_over_stored_versions,
)
from moodle_dl.file_naming import NAMING_IN_LISTS, FileNaming
from moodle_dl.names_of_activities import follow_new_name, has_other_name, is_path_outdated
from moodle_dl.path_identity import PathsInUse
from moodle_dl.sqlite_transaction import fits_into_database, transaction
from moodle_dl.types import Course, File, MoodleDlOpts, MovedFile
from moodle_dl.utils import PathTools as PT


def _move_to_new_name(file: File, entry: File) -> File:
    file.moved = True
    file.old_file = entry
    file.has_renamed_activity = True
    return file


class SavedFile(NamedTuple):
    saved_to: str
    content_fileurl: str
    content_type: str
    module_modname: str


class StoredMove(NamedTuple):
    move_id: int
    old_path: str
    new_path: str


class PlannedMove(NamedTuple):
    file_id: int
    old_path: str
    new_path: str


class SavedErrorAnswer(NamedTuple):
    # A run began to replace the message and did not finish.
    is_being_replaced: bool = False
    # Moodle did not have the file, so a file that is not listed is not requested yet.
    waits: bool = False


class PendingFile(NamedTuple):
    course_id: int
    file: File
    # Moodle did not have the file lately.
    waits: bool


class StateRecorder:
    """
    Saves the state and provides utilities to detect changes in the current
    state against the previous.
    """

    SECONDS_BETWEEN_TRIES_OF_GONE_FILES = 7 * 24 * 60 * 60

    # Created on first use, without a part in the schema version. The content is JSON.
    _CREATE_PENDING_FILES = """CREATE TABLE IF NOT EXISTS pending_files (
        pending_id INTEGER PRIMARY KEY AUTOINCREMENT,
        course_id integer NOT NULL,
        content text NOT NULL,
        next_try integer DEFAULT 0 NOT NULL
        );"""

    _CURRENT_VERSION = 6
    # What _create_or_update_tables() creates
    _NAMES_IN_DATABASE = frozenset(
        ('files', 'idx_module_id', 'idx_course_id', 'moves_with_outdated_links', 'documents_with_updated_links')
    )

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts):
        """
        Initiates the database.
        If no database exists yet, a new one is created.
        @param opts: Moodle-dl options
        """
        self.opts = opts
        self._naming = config.get_file_naming()
        self.db_file = PT.make_path(config.get_misc_files_path(), 'moodle_state.db')

        try:
            with transaction(self.db_file) as cursor:
                if not self._is_complete(cursor):
                    # A plain BEGIN fails at once if another program writes, instead of waiting for it.
                    cursor.execute('BEGIN IMMEDIATE;')
                    self._create_or_update_tables(cursor)
        except Error as error:
            raise RuntimeError(f'Could not create database! Error: {error}') from error

    @classmethod
    def _is_complete(cls, cursor: sqlite3.Cursor) -> bool:
        "Then opening it writes nothing, so it also works in a read only folder and beside a program that writes."
        names = {name for (name,) in cursor.execute('SELECT name FROM sqlite_master;').fetchall()}
        version = cursor.execute('PRAGMA user_version;').fetchone()[0]
        return names >= cls._NAMES_IN_DATABASE and version >= cls._CURRENT_VERSION

    @staticmethod
    def _create_or_update_tables(c: sqlite3.Cursor) -> None:
        "Never commit in between: the program can end at any moment, and half of an update can not be repeated."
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

        # A document can be updated before a move is forgotten, when a run is interrupted or another one fails.
        sql_create_updated_documents_table = """
        CREATE TABLE IF NOT EXISTS documents_with_updated_links (
        saved_to text PRIMARY KEY,
        move_id integer NOT NULL
        );
        """

        c.execute(sql_create_index_table)
        c.execute(sql_create_index)
        c.execute(sql_create_index2)
        c.execute(sql_create_outdated_links_table)
        c.execute(sql_create_updated_documents_table)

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

        if current_version == 1:
            # Add moved Column
            sql_create_moved_column = """ALTER TABLE files
            ADD COLUMN moved integer DEFAULT 0 NOT NULL;
            """
            c.execute(sql_create_moved_column)

            c.execute('PRAGMA user_version = 2;')
            current_version = 2

        if current_version == 2:
            # Modified gets a new meaning
            sql_remove_modified_entries = """UPDATE files
                SET modified = 0
                WHERE modified = 1;
            """
            c.execute(sql_remove_modified_entries)

            c.execute('PRAGMA user_version = 3;')
            current_version = 3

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

        if current_version == 4:
            # Add section_id Column
            sql_create_section_id_column = """ALTER TABLE files
            ADD COLUMN section_id integer DEFAULT 0 NOT NULL;
            """
            c.execute(sql_create_section_id_column)

            c.execute('PRAGMA user_version = 5;')
            current_version = 5

        if current_version == 5:
            # Add parent_section_name Column
            sql_create_parent_section_name_column = """ALTER TABLE files
            ADD COLUMN parent_section_name text DEFAULT '' NOT NULL;
            """
            c.execute(sql_create_parent_section_name_column)

            c.execute('PRAGMA user_version = 6;')
            current_version = 6

        logging.debug('Database Version: %s', str(current_version))

    def get_stored_files(self, naming: FileNaming | None = None) -> list[Course]:
        "@param naming: For the names of the courses, None for that of the config"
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
            course = Course(course_row['course_id'], course_row['course_fullname'], naming=naming or self._naming)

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

    def get_name_of_course(self, course_id: int) -> str:
        "@return: The latest one, empty if the course has no files"
        if not fits_into_database(course_id):
            return ''
        with self._transaction() as cursor:
            cursor.execute(
                'SELECT course_fullname FROM files WHERE course_id = ? ORDER BY file_id DESC LIMIT 1;', (course_id,)
            )
            row = cursor.fetchone()
        # SQLite makes a number of a name like "2024".
        return str(row[0]) if row else ''

    def get_deleted_moodle_files_on_disk(self) -> list[Course]:
        """
        Entries with the address of a file of Moodle that are not on Moodle anymore, but still on disk. If a current
        entry has the same path, the file there belongs to that one.
        """
        courses: dict[int, Course] = {}
        with self._transaction() as cursor:
            cursor.row_factory = sqlite3.Row
            cursor.execute(
                """SELECT * FROM files
                WHERE deleted = 1 AND modified = 0 AND moved = 0 AND content_fileurl LIKE '%pluginfile.php%'
                AND saved_to NOT IN (
                    SELECT saved_to FROM files WHERE deleted = 0 AND modified = 0 AND moved = 0
                );"""
            )
            for row in cursor.fetchall():
                if os.path.isfile(row['saved_to']):
                    course = courses.setdefault(
                        row['course_id'], Course(row['course_id'], row['course_fullname'], naming=self._naming)
                    )
                    course.files.append(File.fromRow(row))
        return list(courses.values())

    def get_saved_error_answers(self) -> dict[int, SavedErrorAnswer] | None:
        """
        @return: The current entries whose saved file is an error message of Moodle, by their file_id. None if the
                 archive was not searched for them yet
        """
        with self._transaction() as cursor:
            cursor.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'saved_error_answers';")
            if cursor.fetchone() is None:
                return None
            cursor.execute(
                """SELECT file_id, is_being_replaced, next_try > ? FROM saved_error_answers JOIN files USING (file_id)
                WHERE deleted = 0 AND modified = 0 AND moved = 0;""",
                (int(time.time()),),
            )
            return {
                file_id: SavedErrorAnswer(bool(is_being_replaced), bool(waits))
                for file_id, is_being_replaced, waits in cursor.fetchall()
            }

    def store_pending_files(self, files: Iterable[tuple[int, File]]):
        """
        Remember files that Moodle will not list again until they are saved, also if the run is killed.
        @param files: Pairs of a course id and a new or changed file
        """
        with self._transaction() as cursor:
            cursor.execute(self._CREATE_PENDING_FILES)
            for course_id, file in files:
                content = {
                    **file.getMap(),
                    'old_file_id': file.old_file.file_id if file.old_file is not None else None,
                    'text_content': file.text_content,
                    'html_content': file.html_content,
                    'has_optional_text': file.has_optional_text,
                }
                cursor.execute(
                    'INSERT OR REPLACE INTO pending_files (pending_id, course_id, content) VALUES (?, ?, ?);',
                    (file.pending_id, course_id, json.dumps(content)),
                )
                file.pending_id = cursor.lastrowid

    def get_pending_files(self) -> list[PendingFile]:
        with self._transaction() as cursor:
            cursor.execute(self._CREATE_PENDING_FILES)
            cursor.row_factory = sqlite3.Row
            cursor.execute('SELECT * FROM pending_files ORDER BY pending_id;')
            pending_files = []
            for row in cursor.fetchall():
                try:
                    pending_files.append(self._load_pending_file(cursor, row))
                except (ValueError, TypeError, KeyError) as err:
                    logging.warning('Removed a damaged note of a missing file in course %s: %r', row['course_id'], err)
                    cursor.execute('DELETE FROM pending_files WHERE pending_id = ?;', (row['pending_id'],))
            return pending_files

    @staticmethod
    def _load_pending_file(cursor: sqlite3.Cursor, row: sqlite3.Row) -> PendingFile:
        content = json.loads(row['content'])
        if not isinstance(content['module_modname'], str) or not isinstance(content['old_file_id'], int | None):
            raise TypeError('A field has the wrong type')
        # Notes of older versions do not have it.
        content.setdefault('parent_section_name', '')
        file = File.fromRow(content)
        file.pending_id = row['pending_id']
        file.text_content = content['text_content']
        file.html_content = content['html_content']
        file.has_optional_text = content['has_optional_text']
        old_row = cursor.execute('SELECT * FROM files WHERE file_id = ?;', (content['old_file_id'],)).fetchone()
        while old_row is not None and old_row['moved']:
            # A later entry has a larger id, so a damaged database can not lead in a circle.
            old_row = cursor.execute(
                'SELECT * FROM files WHERE old_file_id = :id AND file_id > :id;', {'id': old_row['file_id']}
            ).fetchone()
        if old_row is not None and (old_row['modified'] or old_row['deleted']):
            old_row = None
        if old_row is None:
            file.modified = file.moved = False
        else:
            file.old_file = File.fromRow(old_row)
        return PendingFile(row['course_id'], file, row['next_try'] > time.time())

    def postpone_pending_file(self, file: File):
        with self._transaction() as cursor:
            cursor.execute(
                'UPDATE pending_files SET next_try = ? WHERE pending_id = ?;',
                (int(time.time()) + self.SECONDS_BETWEEN_TRIES_OF_GONE_FILES, file.pending_id),
            )

    def forget_pending_file(self, file: File):
        with self._transaction() as cursor:
            self._forget_pending_file(cursor, file)

    @staticmethod
    def _forget_pending_file(cursor: sqlite3.Cursor, file: File):
        "In the transaction that saves the file, so that a killed run leaves exactly one of both."
        if file.pending_id is not None:
            cursor.execute('DELETE FROM pending_files WHERE pending_id = ?;', (file.pending_id,))

    def store_saved_error_answers(self, file_ids: Iterable[int]):
        with self._transaction() as cursor:
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS saved_error_answers (
                file_id INTEGER PRIMARY KEY,
                is_being_replaced integer DEFAULT 0 NOT NULL,
                next_try integer DEFAULT 0 NOT NULL
                );"""
            )
            cursor.executemany(
                'INSERT OR IGNORE INTO saved_error_answers (file_id) VALUES (?);', [(file_id,) for file_id in file_ids]
            )

    def set_error_answer_being_replaced(self, file: File, is_being_replaced: bool):
        "Until the new file is stored, a run that is killed leaves an unfinished file at the path of the message."
        with self._transaction() as cursor:
            while file is not None:
                cursor.execute(
                    'UPDATE saved_error_answers SET is_being_replaced = ? WHERE file_id = ?;',
                    (is_being_replaced, file.file_id),
                )
                file = file.old_file

    def postpone_error_answer(self, file: File):
        "Moodle does not have the file now, but a hidden activity can come back."
        next_try = int(time.time()) + self.SECONDS_BETWEEN_TRIES_OF_GONE_FILES
        with self._transaction() as cursor:
            cursor.execute('UPDATE saved_error_answers SET next_try = ? WHERE file_id = ?;', (next_try, file.file_id))

    def replace_link_with_file(self, link: File, file: File):
        """
        The file that was saved for a link in a text is the file itself. It stays where it is.
        @param link: Its old_file, if there is one, becomes an old version of the file
        """
        with self._transaction() as cursor:
            cursor.execute(
                """UPDATE files SET deleted = 0, notified = 1, module_id = :module_id, section_name = :section_name,
                section_id = :section_id, parent_section_name = :parent_section_name,
                module_name = :module_name, module_modname = :module_modname,
                content_filepath = :content_filepath, content_filename = :content_filename,
                content_fileurl = :content_fileurl, content_type = :content_type,
                content_isexternalfile = :content_isexternalfile
                WHERE file_id = :link_id;""",
                {**file.getMap(), 'link_id': link.file_id},
            )
            self._add_older_versions(cursor, link)

    def store_sections(self, files: Iterable[File]):
        with self._transaction() as cursor:
            cursor.executemany(
                """UPDATE files SET section_id = :section_id, section_name = :section_name,
                parent_section_name = :parent_section_name WHERE file_id = :file_id;""",
                [file.getMap() for file in files],
            )

    def store_new_path(self, file: File):
        with self._transaction() as cursor:
            cursor.execute('UPDATE files SET saved_to = ? WHERE file_id = ?;', (file.saved_to, file.file_id))

    def store_as_old_version(self, old_file: File, file: File):
        "old_file is an entry of its own, and its path can be new. It becomes the oldest version of file."
        with self._transaction() as cursor:
            cursor.execute(
                """UPDATE OR REPLACE documents_with_updated_links SET saved_to = :new_path
                WHERE saved_to = (SELECT saved_to FROM files WHERE file_id = :file_id);""",
                {'new_path': old_file.saved_to, 'file_id': old_file.file_id},
            )
            cursor.execute('UPDATE files SET saved_to = ? WHERE file_id = ?;', (old_file.saved_to, old_file.file_id))
            file.old_file = old_file
            self._add_older_versions(cursor, file)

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
        # get the replaced files. A moved file has only one copy, and at its old path can be a file of the student.
        # Entries deleted on Moodle are in use too, because their files stay on disk.
        paths_in_use = PathsInUse(entry.saved_to for entry in self.get_current_entries())
        conn = sqlite3.connect(self.db_file)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        stored_courses = []

        cursor.execute(
            """SELECT DISTINCT course_id, course_fullname
            FROM files WHERE old_file_id IS NOT NULL"""
        )

        course_rows = cursor.fetchall()
        for course_row in course_rows:
            course = Course(course_row['course_id'], course_row['course_fullname'], naming=NAMING_IN_LISTS)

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

                if old_file is not None and not paths_in_use.contain(old_file['saved_to']):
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
            """saved_to != '' AND moved = 0 AND (
                content_type IN ('description', 'html')
                OR (content_type = 'file' AND module_modname LIKE '%book' AND content_filename = 'index.html')
            )"""
        )

    def get_current_files(self) -> list[SavedFile]:
        "All files except replaced versions. Files that still exist on Moodle come first, then newer ones."
        return self._get_saved_files("saved_to != '' AND modified = 0 AND moved = 0")

    def get_current_entries(self) -> list[File]:
        "The entries that name the path of a file on disk, also of files deleted on Moodle."
        with self._transaction() as cursor:
            cursor.row_factory = sqlite3.Row
            cursor.execute("SELECT * FROM files WHERE saved_to != '' AND modified = 0 AND moved = 0;")
            return [File.fromRow(row) for row in cursor.fetchall()]

    def get_state_of_current_files(self) -> str:
        "@return: Another value after each change of a file that Moodle lists. Outdated copies do not count."
        with self._transaction() as cursor:
            rows = cursor.execute(
                """SELECT file_id, time_stamp, saved_to, content_fileurl FROM files
                WHERE deleted = 0 AND modified = 0 AND moved = 0 ORDER BY file_id;"""
            )
            return hashlib.sha256('\n'.join(map(repr, rows)).encode()).hexdigest()

    def _get_saved_files(self, condition: str) -> list[SavedFile]:
        with self._transaction() as cursor:
            cursor.execute(
                f"""SELECT saved_to, content_fileurl, content_type, module_modname
                FROM files WHERE {condition} ORDER BY deleted, file_id DESC;"""
            )
            return [SavedFile(*row) for row in cursor.fetchall()]

    @staticmethod
    def _compare_courses(stored_courses: list[Course], current_courses: list[Course]) -> dict[int, CourseComparison]:
        "@return: The comparison of each current course that is stored, by the id() of the current course."
        stored_files_of = {course.id: course.files for course in stored_courses}
        return {
            id(course): CourseComparison(stored_files_of[course.id], course.files, course.is_unread, course.naming)
            for course in current_courses
            if course.id in stored_files_of
        }

    def _get_modified_files(
        self,
        stored_courses: list[Course],
        current_courses: list[Course],
        comparisons: dict[int, CourseComparison],
        names_of_kept_activities: set[str],
    ) -> list[Course]:
        """
        @param names_of_kept_activities: Gets the names of activities with missing files that Moodle did not list
        @return: Courses with modified and deleted files
        """
        changed_courses = []

        for stored_course in stored_courses:
            same_course_in_current = None

            for current_course in current_courses:
                if current_course.id == stored_course.id:
                    same_course_in_current = current_course
                    break

            if same_course_in_current is None:
                # stroed_course does not exist anymore!
                for stored_file in stored_course.files:
                    stored_file.deleted = True
                    stored_file.notified = False
                changed_courses.append(stored_course)
                # skip the next checks!
                continue

            # there is the same course in the current set
            # so try to find removed files, that are still exist in storage
            # also find modified files
            changed_course = Course(stored_course.id, stored_course.fullname, naming=stored_course.naming)
            comparison = comparisons[id(same_course_in_current)]
            for stored_file in stored_course.files:
                matching_file = comparison.current_file_at_same_path(stored_file)

                if matching_file is not None:
                    # An matching file was found
                    # Test for modification
                    has_other_path = is_path_outdated(same_course_in_current, matching_file, stored_file)
                    # Moodle counts a new name of the activity as a change of its texts.
                    is_same_text = (has_other_path or is_intro(stored_file)) and has_same_text(
                        matching_file, stored_file
                    )
                    if files_are_different(matching_file, stored_file) and not is_same_text:
                        # file is modified
                        matching_file.modified = True
                        matching_file.old_file = stored_file
                        matching_file.has_renamed_activity = has_other_path
                        changed_course.files.append(matching_file)
                    elif has_other_path:
                        changed_course.files.append(_move_to_new_name(matching_file, stored_file))

                    continue

                # No matching file was found --> file was deleted or moved
                matching_file = comparison.new_place_of(stored_file)

                if matching_file is None:
                    is_unread = same_course_in_current.is_unread(stored_file)
                    if is_unread or (ignore_deleted(stored_file) and not comparison.is_saved_again(stored_file)):
                        renamed_file = follow_new_name(same_course_in_current, stored_file)
                        if renamed_file is not None and not comparison.stays_behind(stored_file):
                            changed_course.files.append(_move_to_new_name(renamed_file, stored_file))
                        elif is_unread:
                            names_of_kept_activities.add(stored_file.module_name)
                        continue

                    # No matching file was found --> file was deleted
                    stored_file.deleted = True
                    stored_file.notified = False
                    stored_file.is_saved_again = comparison.is_saved_again(stored_file)
                    changed_course.files.append(stored_file)

                else:
                    matching_file.moved = True
                    matching_file.old_file = stored_file
                    matching_file.has_renamed_activity = has_other_name(
                        same_course_in_current, matching_file, stored_file
                    )
                    changed_course.files.append(matching_file)

            if len(changed_course.files) > 0:
                changed_courses.append(changed_course)

        return changed_courses

    def _get_new_files(
        self,
        changed_courses: list[Course],
        stored_courses: list[Course],
        current_courses: list[Course],
        comparisons: dict[int, CourseComparison],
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

            changed_course = Course(current_course.id, current_course.fullname, naming=current_course.naming)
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

        # we need to check if there are files stored that
        # are no longer exists on Moodle => deleted
        # And if there are files that are already existing
        # check if they are modified => modified

        # later check for new files

        # first get all stored files (that are not yet deleted)
        stored_courses = self.get_stored_files()
        names_of_kept_activities = set()
        for stored_course in stored_courses:
            for current_course in current_courses:
                if current_course.id == stored_course.id:
                    names_of_kept_activities |= take_over_stored_versions(stored_course.files, current_course.files)
                    current_course.drop_unread_parts_that_do_not_count(stored_course.files)
        comparisons = self._compare_courses(stored_courses, current_courses)

        changed_courses = self._get_modified_files(
            stored_courses, current_courses, comparisons, names_of_kept_activities
        )
        if names_of_kept_activities:
            logging.info(
                'Not everything of these activities was read, so their files stay as they are: %s',
                ', '.join(sorted(names_of_kept_activities)),
            )
        # ----------------------------------------------------------

        # check for new files
        changed_courses = self._get_new_files(changed_courses, stored_courses, current_courses, comparisons)

        return changed_courses

    def get_all_saved_texts_of_forums(self) -> list[File]:
        "@return: Also the entries that were deleted, replaced or moved"
        with self._transaction() as cursor:
            cursor.row_factory = sqlite3.Row
            cursor.execute("SELECT * FROM files WHERE module_modname = 'forum' AND content_type = 'description';")
            return [File.fromRow(row) for row in cursor.fetchall()]

    def get_current_forum_texts_without_time(self) -> list[File]:
        with self._transaction() as cursor:
            cursor.row_factory = sqlite3.Row
            cursor.execute(
                """SELECT * FROM files WHERE module_modname = 'forum' AND content_type = 'description'
                AND content_timemodified = 0 AND deleted = 0 AND modified = 0 AND moved = 0;"""
            )
            return [File.fromRow(row) for row in cursor.fetchall()]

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
            course = Course(course_row['course_id'], course_row['course_fullname'], naming=self._naming)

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

    def _transaction(self) -> AbstractContextManager[sqlite3.Cursor]:
        return transaction(self.db_file)

    def save_file(self, file: File, course_id: int, course_fullname: str, moved_file: MovedFile | None = None):
        "@param moved_file: Set if saved documents can have links to the old path of the file"
        if file.modified:
            self.modifie_file(file, course_id, course_fullname, moved_file)
        elif file.moved:
            self.move_file(file, course_id, course_fullname, moved_file)
        else:
            self.new_file(file, course_id, course_fullname)

    def correct_paths(self, new_paths: Mapping[str, str], relocate: Callable[[str], str]):
        """
        For files that lie somewhere else now, all or none. Everything else about them stays.
        @param relocate: Gives the new path for one of a file that has moved since, or the same path
        """
        with self._transaction() as cursor:
            cursor.execute('BEGIN IMMEDIATE;')
            cursor.execute("SELECT saved_to, file_id FROM files WHERE saved_to != '';")
            cursor.executemany(
                'UPDATE files SET saved_to = ? WHERE file_id = ?;',
                [(new_paths[old_path], file_id) for old_path, file_id in cursor.fetchall() if old_path in new_paths],
            )
            cursor.execute('SELECT old_path, new_path, move_id FROM moves_with_outdated_links;')
            cursor.executemany(
                'UPDATE moves_with_outdated_links SET old_path = ?, new_path = ? WHERE move_id = ?;',
                [
                    (relocate(old_path), relocate(new_path), move_id)
                    for old_path, new_path, move_id in cursor.fetchall()
                ],
            )
            cursor.execute('SELECT saved_to FROM documents_with_updated_links;')
            cursor.executemany(
                'UPDATE OR REPLACE documents_with_updated_links SET saved_to = ? WHERE saved_to = ?;',
                [(new_paths[old_path], old_path) for (old_path,) in cursor.fetchall() if old_path in new_paths],
            )

    @staticmethod
    def _remember_outdated_links(cursor: sqlite3.Cursor, moved_file: MovedFile | None):
        if moved_file is not None:
            cursor.execute(
                'INSERT INTO moves_with_outdated_links (old_path, new_path) VALUES (?, ?);',
                (moved_file.old_path, moved_file.new_path),
            )
            # A document that was there before is gone, because a file only takes a free path.
            cursor.execute('DELETE FROM documents_with_updated_links WHERE saved_to = ?;', (moved_file.new_path,))
            cursor.execute(
                'UPDATE documents_with_updated_links SET saved_to = ? WHERE saved_to = ?;',
                (moved_file.new_path, moved_file.old_path),
            )

    def note_planned_move(self, entry: File, new_path: str):
        """
        Before the file moves, so that the next run knows where a killed one left it. The note is a move with the
        negative id of the entry, because correct_paths() has to know its paths too.
        """
        with self._transaction() as cursor:
            cursor.execute(
                'INSERT OR REPLACE INTO moves_with_outdated_links (move_id, old_path, new_path) VALUES (?, ?, ?);',
                (-entry.file_id, entry.saved_to, new_path),
            )

    def get_planned_moves(self) -> list[PlannedMove]:
        "The moves that no run has finished"
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT file_id, old_path, new_path FROM moves_with_outdated_links
                JOIN files ON file_id = -move_id AND saved_to = old_path WHERE move_id < 0;"""
            )
            return [PlannedMove(*row) for row in cursor.fetchall()]

    def complete_planned_move(self, move: PlannedMove):
        "The note stays until the entry gets the new name too, because the message about it needs the old path."
        with self._transaction() as cursor:
            cursor.execute(
                'UPDATE files SET saved_to = ? WHERE file_id = ? AND saved_to = ?;',
                (move.new_path, move.file_id, move.old_path),
            )
            self._remember_outdated_links(cursor, MovedFile(move.old_path, move.new_path))

    def forget_planned_move(self, move: PlannedMove):
        with self._transaction() as cursor:
            self._forget_planned_move(cursor, move.file_id)

    @staticmethod
    def _forget_planned_move(cursor: sqlite3.Cursor, file_id: int):
        cursor.execute('DELETE FROM moves_with_outdated_links WHERE move_id = ?;', (-file_id,))

    def _take_old_path_of_planned_move(self, cursor: sqlite3.Cursor, file: File) -> str | None:
        file_id = file.old_file.file_id
        row = cursor.execute(
            'SELECT old_path FROM moves_with_outdated_links WHERE move_id = ? AND new_path = ?;',
            (-file_id, file.saved_to),
        ).fetchone()
        self._forget_planned_move(cursor, file_id)
        return None if row is None else row[0]

    def get_moves_with_outdated_links(self) -> list[StoredMove]:
        "The moves that the links of at least one saved document do not know yet, oldest first."
        with self._transaction() as cursor:
            cursor.execute(
                'SELECT move_id, old_path, new_path FROM moves_with_outdated_links WHERE move_id > 0 ORDER BY move_id;'
            )
            return [StoredMove(*row) for row in cursor.fetchall()]

    def get_last_moves_known_to_documents(self) -> dict[str, int]:
        "The move_id up to which the links of a document are current, by its path. The others know no move."
        with self._transaction() as cursor:
            cursor.execute('SELECT saved_to, move_id FROM documents_with_updated_links;')
            return dict(cursor.fetchall())

    def store_updated_links(self, saved_to_paths: Iterable[str], last_move_id: int):
        "The links of these documents are current up to the move."
        with self._transaction() as cursor:
            self._store_updated_links(cursor, saved_to_paths, last_move_id)

    @contextmanager
    def updating_links(self, saved_to: str, last_move_id: int) -> Iterator[None]:
        "Change the document inside. A locked database fails before, and an error inside stores nothing."
        with self._transaction() as cursor:
            # Otherwise another program that only reads the database can block the commit.
            cursor.execute('BEGIN EXCLUSIVE;')
            self._store_updated_links(cursor, [saved_to], last_move_id)
            yield

    @staticmethod
    def _store_updated_links(cursor: sqlite3.Cursor, saved_to_paths: Iterable[str], last_move_id: int):
        cursor.executemany(
            'INSERT OR REPLACE INTO documents_with_updated_links (saved_to, move_id) VALUES (?, ?);',
            [(saved_to, last_move_id) for saved_to in saved_to_paths],
        )

    def forget_moves_with_outdated_links(self):
        "Only if the links of all documents are current"
        with self._transaction() as cursor:
            cursor.execute('DELETE FROM moves_with_outdated_links WHERE move_id > 0;')
            cursor.execute('DELETE FROM documents_with_updated_links;')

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
            self._forget_pending_file(cursor, file)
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
                # The older versions behind the file have to stay reachable, see get_old_files().
                cursor.execute(
                    """UPDATE files
                    SET old_file_id = (SELECT old_file_id FROM files WHERE file_id = :file_id)
                    WHERE old_file_id = :file_id
                    """,
                    {'file_id': file.file_id},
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
            self._forget_pending_file(cursor, file)
            self._remember_outdated_links(cursor, moved_file)
            data_new = {'course_id': course_id, 'course_fullname': course_fullname}
            data_new.update(file.getMap())

            if file.old_file is not None:
                old_path = self._take_old_path_of_planned_move(cursor, file) or file.old_file.saved_to
                # insert a new file, but it is already notified because the same file already exists as moved
                data_new.update(
                    {'old_file_id': file.old_file.file_id, 'modified': 0, 'moved': 0, 'deleted': 0, 'notified': 1}
                )
                cursor.execute(File.INSERT, data_new)

                data_old = {'course_id': course_id, 'course_fullname': course_fullname}
                data_old.update(file.old_file.getMap())
                # Without a new path, nothing changed for the user.
                data_old['notified'] = 1 if file.saved_to == old_path else 0
                data_old['saved_to'] = old_path

                cursor.execute(
                    """UPDATE files
                SET notified = :notified, moved = 1, saved_to = :saved_to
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
            self._forget_pending_file(cursor, file)
            known_move = None
            if file.old_file is not None:
                cursor.execute(
                    """SELECT move_id FROM documents_with_updated_links
                    WHERE saved_to = (SELECT saved_to FROM files WHERE file_id = ?);""",
                    (file.old_file.file_id,),
                )
                known_move = cursor.fetchone()
            self._remember_outdated_links(cursor, moved_file)
            # The old version keeps its links, also if it could not be renamed and the new one has another path.
            if known_move is not None:
                self._store_updated_links(cursor, [file.old_file.saved_to], known_move[0])
            elif file.old_file is not None:
                # The state of a document that was at this path before
                cursor.execute(
                    'DELETE FROM documents_with_updated_links WHERE saved_to = ?;', (file.old_file.saved_to,)
                )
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
                self._forget_planned_move(cursor, file.old_file.file_id)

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
