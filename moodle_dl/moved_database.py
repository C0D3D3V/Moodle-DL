"Gives the entries of the state database the new address of a Moodle that has moved."

import contextlib
import json
import os
import sqlite3
import time
from pathlib import Path

from moodle_dl.answer_store import ALL_USERS
from moodle_dl.database import SavedFile
from moodle_dl.moodle.former_addresses import AddressChange, name_of_link
from moodle_dl.moodle.hosts import is_same_moodle, parse_site
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import find_copied_file
from moodle_dl.sqlite_transaction import transaction
from moodle_dl.types import MoodleURL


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
        undone_move, last_answer = _find_move_to_undo(cursor, change)
        files = _change_files(cursor, change)
        pending_files = _change_pending_files(cursor, change)
        answers, answers_to_delete = _change_answers(cursor, change, last_answer)
        if not (files or pending_files or answers or answers_to_delete):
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
                answers_to_delete += [(row_id, new_site) for new_site, _, row_id in answers]
            if answers_to_delete:
                cursor.executemany(
                    'DELETE FROM remembered_answers WHERE rowid = ? AND site_url != ?;', answers_to_delete
                )
            _note_move(cursor, change, undone_move)
            cursor.connection.commit()
        except BaseException:
            _remove_if_possible(copy)
            raise
    return copy


def _note_move(cursor: sqlite3.Cursor, change: AddressChange, undone_move: int | None) -> None:
    """
    `last_answer` is the newest remembered answer at the time of the move, so that a way back finds those that were read
    since. It is NULL for an address that the files have left on a way back. Such an address is no former one: links to
    another Moodle would lead to the own one for good if the user only takes a wrong answer back.
    """
    # Created on first use, without a part in the schema version
    cursor.execute('CREATE TABLE IF NOT EXISTS former_addresses (address text PRIMARY KEY, last_answer integer);')
    old_address = change.old.url_for_links
    last_answer = None
    if undone_move is not None:
        # The row itself can have another spelling than the new address, and then texts still have that one.
        cursor.execute('DELETE FROM former_addresses WHERE rowid > ?;', (undone_move,))
    elif _has_table(cursor, 'remembered_answers'):
        last_answer = cursor.execute('SELECT COALESCE(MAX(rowid), 0) FROM remembered_answers;').fetchone()[0]
    else:
        last_answer = 0
    # The next move away from the new address needs a new number. The old one can have a number from an earlier move.
    cursor.execute(
        'DELETE FROM former_addresses WHERE address = ? OR address = ?;', (change.new.url_for_links, old_address)
    )
    cursor.execute('INSERT INTO former_addresses VALUES (?, ?);', (old_address, last_answer))


def _find_move_to_undo(cursor: sqlite3.Cursor, change: AddressChange) -> tuple[int, int] | tuple[None, None]:
    """
    Nobody knows whether the user takes back a wrong answer or whether his Moodle has moved back, see _note_move(). If
    only the scheme or `www.` changes, it is the same Moodle for sure, and nothing is taken back.
    @return: The row of the move that has left the new address, and the last answer from before it
    """
    if _has_table(cursor, 'former_addresses') and not is_same_moodle(change.old, change.new):
        cursor.execute(
            """SELECT rowid, address, last_answer FROM former_addresses WHERE last_answer IS NOT NULL
            ORDER BY rowid DESC;"""
        )
        for row_id, address, last_answer in cursor:
            if is_same_moodle(parse_site(address), change.new):
                return row_id, last_answer
    return None, None


def load_former_addresses(db_file: str, with_undone_moves: bool = False) -> list[MoodleURL]:
    """
    @param with_undone_moves: Also the addresses that the files have left, but that texts of the Moodle do not have
    """
    with transaction(db_file) as cursor:
        if not _has_table(cursor, 'former_addresses'):
            return []
        cursor.execute('SELECT address FROM former_addresses WHERE last_answer IS NOT NULL OR ?;', (with_undone_moves,))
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


def _change_files(cursor: sqlite3.Cursor, change: AddressChange) -> list[tuple]:
    cursor.execute("SELECT file_id, content_type, content_fileurl, content_filename FROM files;")
    changed = []
    for file_id, content_type, address, name in cursor:
        new_address = change.apply_to(str(address))
        if new_address != address:
            changed.append((new_address, _change_name(content_type, address, name, new_address), file_id))
    return changed


def _change_name(content_type: str, address: str, name: str, new_address: str) -> str:
    "A link in a text has its address as its name."
    is_named_after_address = content_type == 'description-url' and name == name_of_link(address)
    return name_of_link(new_address) if is_named_after_address else name


def _change_pending_files(cursor: sqlite3.Cursor, change: AddressChange) -> list[tuple]:
    if not _has_table(cursor, 'pending_files'):
        return []
    changed = []
    for pending_id, text in cursor.execute('SELECT pending_id, content FROM pending_files;'):
        try:
            content = json.loads(text)
            address, name = content['content_fileurl'], content['content_filename']
            new_address = change.apply_to(address)
            new_name = _change_name(content['content_type'], address, name, new_address)
        except (ValueError, TypeError, KeyError):
            # The next run removes a damaged note.
            continue
        if new_address != address:
            content.update(content_fileurl=new_address, content_filename=new_name)
            changed.append((json.dumps(content), pending_id))
    return changed


def _change_answers(
    cursor: sqlite3.Cursor, change: AddressChange, last_answer: int | None
) -> tuple[list[tuple], list[tuple]]:
    """
    @param last_answer: On a way back, the last one from before the move. The later ones can be of another Moodle with
        the same ids, and would hide own submissions for good. They are read again. What is stored for all users stays,
        because it says what the saved files lack, and is joined if there is more than one note.
    @return: The answers to change, and those to delete with an empty text
    """
    changed, to_delete = [], []
    if not _has_table(cursor, 'remembered_answers'):
        return changed, to_delete
    notes_of_archive: dict[tuple[int, str], list[tuple[str, int, str]]] = {}
    # If the same answer is there with http and with https, the one that was used last counts.
    cursor.execute(
        'SELECT rowid, site_url, user_id, module_id, request, answer FROM remembered_answers ORDER BY last_used DESC;'
    )
    for row_id, site_url, user_id, module_id, request, answer in cursor:
        is_at_the_new_address = site_url == change.new.url_base
        if not is_at_the_new_address and not is_same_moodle(parse_site(str(site_url)), change.old):
            continue
        if user_id == ALL_USERS:
            notes_of_archive.setdefault((module_id, request), []).append((site_url, row_id, answer))
        elif is_at_the_new_address:
            continue
        elif last_answer is not None and row_id > last_answer:
            to_delete.append((row_id, ''))
        else:
            with contextlib.suppress(ValueError, TypeError, RecursionError):
                answer = json.dumps(change.apply_to_values(json.loads(answer)))
            changed.append((change.new.url_base, answer, row_id))
    for notes in notes_of_archive.values():
        # What was noted at the new address counts more.
        notes.sort(key=lambda note: note[0] != change.new.url_base)
        (_, first_row_id, _), *others = notes
        if others or notes[0][0] != change.new.url_base:
            changed.append((change.new.url_base, _join_notes([answer for *_, answer in notes]), first_row_id))
            to_delete += [(row_id, '') for _, row_id, _ in others]
    return changed, to_delete


def _join_notes(texts: list[str]) -> str:
    "@return: All entries. Of two with the same key, the one of the first text. A damaged text counts only if all are."
    joined = {}
    is_readable = False
    for text in texts:
        with contextlib.suppress(ValueError, TypeError, RecursionError):
            joined = {**json.loads(text), **joined}
            is_readable = True
    return json.dumps(joined) if is_readable else texts[0]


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
        _remove_if_possible(unfinished)
        raise
    return copy


def _remove_if_possible(file: Path) -> None:
    "After an error that is more important. On Windows another program can have the file open."
    with contextlib.suppress(OSError):
        file.unlink(missing_ok=True)
