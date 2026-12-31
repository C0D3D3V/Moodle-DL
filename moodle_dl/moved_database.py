"Gives the entries of the state database the new address of a Moodle that has moved."

import contextlib
import json
import os
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from moodle_dl.database import SavedFile
from moodle_dl.moodle.former_addresses import AddressChange, name_of_link
from moodle_dl.moodle.hosts import is_same_moodle, parse_site
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import find_copied_file
from moodle_dl.sqlite_transaction import transaction
from moodle_dl.types import MoodleURL


class _Rewriter:
    """
    Two different addresses can get the same new one, for example if a text already had a link to the new address. What
    a way back could not find out by itself is noted, so that a wrong answer of the user leaves nothing behind.
    """

    def __init__(self, change: AddressChange, notes_of_undone_move: dict[str, list[str]]):
        self.change = change
        self.notes: dict[str, tuple[str, str]] = {}
        self._way_back = AddressChange(change.new, change.old)
        self._notes_of_undone_move = notes_of_undone_move

    def rewrite(
        self, key: str, text: str, rewrite: Callable[[AddressChange, str], str] = AddressChange.apply_to
    ) -> str:
        "@param key: Tells the entry in the database"
        text_after_move, text_before_move = self._notes_of_undone_move.get(key, (None, None))
        new_text = text_before_move if text == text_after_move else rewrite(self.change, text)
        if rewrite(self._way_back, new_text) != text:
            self.notes[key] = new_text, text
        return new_text


def change_address(db_file: str, change: AddressChange) -> Path | None:
    """
    All entries or none, also if the program is killed. The caller holds the lock of the run. The hash of a text stays,
    because the text itself is not stored. FormerAddresses compares it.
    @return: The copy of the database before, None if there was nothing to change
    @raise sqlite3.Error: Nothing was changed. The same for an OSError.
    """
    if find_entry_of(db_file, change.old) is None:
        # The last run can have ended right after its change. What is left are links to somebody else.
        return None
    with transaction(db_file) as cursor:
        # Nobody else writes between the copy and the change.
        cursor.execute('BEGIN IMMEDIATE;')
        undone_move, notes_of_undone_move = _find_move_to_undo(cursor, change)
        rewriter = _Rewriter(change, notes_of_undone_move)
        files = _change_files(cursor, rewriter)
        pending_files = _change_pending_files(cursor, rewriter)
        answers = _change_answers(cursor, rewriter)
        if not (files or pending_files or answers):
            return None
        copy = _copy_database(db_file)
        try:
            cursor.executemany('UPDATE files SET content_fileurl = ?, content_filename = ? WHERE file_id = ?;', files)
            if pending_files:
                cursor.executemany('UPDATE pending_files SET content = ? WHERE pending_id = ?;', pending_files)
            if answers:
                # An answer of the new address is newer than one of the old address.
                cursor.executemany(
                    'UPDATE OR IGNORE remembered_answers SET site_url = ?, answer = ? WHERE rowid = ?;', answers
                )
                cursor.executemany(
                    'DELETE FROM remembered_answers WHERE rowid = ? AND site_url != ?;',
                    [(row_id, new_site) for new_site, _, row_id in answers],
                )
            # Created on first use, without a part in the schema version. Without notes, it is only known that the files
            # have left the address, see _find_move_to_undo().
            cursor.execute('CREATE TABLE IF NOT EXISTS former_addresses (address text PRIMARY KEY, notes text);')
            cursor.execute(
                'DELETE FROM former_addresses WHERE rowid >= ? OR (address = ? AND notes IS NULL);',
                (undone_move, change.old.url_for_links),
            )
            cursor.execute(
                'INSERT OR IGNORE INTO former_addresses VALUES (?, ?);',
                (change.old.url_for_links, json.dumps(rewriter.notes) if undone_move is None else None),
            )
            cursor.connection.commit()
        except BaseException:
            copy.unlink(missing_ok=True)
            raise
    return copy


def _find_move_to_undo(cursor: sqlite3.Cursor, change: AddressChange) -> tuple[int | None, dict[str, list[str]]]:
    """
    Nobody knows whether the user takes back a wrong answer or whether his Moodle has moved back. So the address that he
    leaves does not become a former one: links to another Moodle would lead to his own for good. After a real move back,
    texts from the time in between arrive once more.
    @return: The row of the move that has left the new address, and its notes
    """
    if _has_table(cursor, 'former_addresses'):
        is_other_moodle = not is_same_moodle(change.old, change.new)
        cursor.execute(
            'SELECT rowid, address, notes FROM former_addresses WHERE notes IS NOT NULL ORDER BY rowid DESC;'
        )
        for row_id, address, notes in cursor:
            if address == change.new.url_for_links or (
                is_other_moodle and is_same_moodle(parse_site(address), change.new)
            ):
                return row_id, json.loads(notes)
    return None, {}


def load_former_addresses(db_file: str, with_undone_moves: bool = False) -> list[MoodleURL]:
    """
    @param with_undone_moves: Also the addresses that the files have left, but that texts of the Moodle do not have
    """
    with transaction(db_file) as cursor:
        if not _has_table(cursor, 'former_addresses'):
            return []
        cursor.execute('SELECT address FROM former_addresses WHERE notes IS NOT NULL OR ?;', (with_undone_moves,))
        return [parse_site(address) for (address,) in cursor]


def find_entry_of(db_file: str, site: MoodleURL) -> str | None:
    """
    @return: The address of something that this Moodle itself has given, None if nothing is stored. A link in a text is
        no sign, because it can lead anywhere.
    """
    with transaction(db_file) as cursor:
        if _has_table(cursor, 'remembered_answers'):
            for (address,) in cursor.execute('SELECT DISTINCT site_url FROM remembered_answers;').fetchall():
                if is_same_moodle(parse_site(str(address)), site):
                    return str(address)
        if _has_table(cursor, 'files'):
            cursor.execute('SELECT saved_to, content_fileurl, content_type, module_modname FROM files;')
            for file in map(SavedFile._make, cursor):
                is_of_a_moodle = file.content_type == 'cookie_mod' or find_copied_file(file) is not None
                if is_of_a_moodle and find_path_on_moodle(file.content_fileurl, site) is not None:
                    return file.content_fileurl
    return None


def _has_table(cursor: sqlite3.Cursor, name: str) -> bool:
    cursor.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?;", (name,))
    return cursor.fetchone() is not None


def _change_files(cursor: sqlite3.Cursor, rewriter: _Rewriter) -> list[tuple]:
    cursor.execute("SELECT file_id, content_type, content_fileurl, content_filename FROM files;")
    changed = []
    for file_id, content_type, address, name in cursor:
        new_address = rewriter.rewrite(f'file {file_id}', str(address))
        if new_address != address:
            changed.append((new_address, _change_name(content_type, address, name, new_address), file_id))
    return changed


def _change_name(content_type: str, address: str, name: str, new_address: str) -> str:
    "A link in a text has its address as its name."
    is_named_after_address = content_type == 'description-url' and name == name_of_link(address)
    return name_of_link(new_address) if is_named_after_address else name


def _change_pending_files(cursor: sqlite3.Cursor, rewriter: _Rewriter) -> list[tuple]:
    if not _has_table(cursor, 'pending_files'):
        return []
    changed = []
    for pending_id, text in cursor.execute('SELECT pending_id, content FROM pending_files;'):
        try:
            content = json.loads(text)
            address, name = content['content_fileurl'], content['content_filename']
            new_address = rewriter.rewrite(f'pending file {pending_id}', address)
            new_name = _change_name(content['content_type'], address, name, new_address)
        except (ValueError, TypeError, KeyError):
            # The next run removes a damaged note.
            continue
        if new_address != address:
            content.update(content_fileurl=new_address, content_filename=new_name)
            changed.append((json.dumps(content), pending_id))
    return changed


def _change_answers(cursor: sqlite3.Cursor, rewriter: _Rewriter) -> list[tuple]:
    change = rewriter.change
    if not _has_table(cursor, 'remembered_answers'):
        return []
    changed = []
    # If the same answer is there with http and with https, the one that was used last counts.
    cursor.execute('SELECT rowid, site_url, answer FROM remembered_answers ORDER BY last_used DESC;')
    for row_id, site_url, answer in cursor:
        if site_url == change.new.url_base or not is_same_moodle(parse_site(str(site_url)), change.old):
            continue
        with contextlib.suppress(ValueError, TypeError, RecursionError):
            answer = rewriter.rewrite(f'answer {row_id}', answer, _change_answer)
        changed.append((change.new.url_base, answer, row_id))
    return changed


def _change_answer(change: AddressChange, answer: str) -> str:
    return json.dumps(change.apply_to_values(json.loads(answer)))


def _copy_database(db_file: str) -> Path:
    path = Path(db_file)
    name = f'{path.stem}.before_move_{time.strftime("%Y-%m-%d")}'
    copy, number = path.with_name(f'{name}{path.suffix}'), 1
    while copy.exists():
        number += 1
        copy = path.with_name(f'{name}_{number}{path.suffix}')
    # Under its name there is only a complete copy, also if the program is killed.
    unfinished = path.with_name(f'{path.stem}.before_move.tmp')
    try:
        unfinished.unlink(missing_ok=True)
        with (
            contextlib.closing(sqlite3.connect(db_file)) as source,
            contextlib.closing(sqlite3.connect(unfinished)) as target,
        ):
            source.backup(target)
        os.rename(unfinished, copy)
    except BaseException:
        unfinished.unlink(missing_ok=True)
        raise
    return copy
