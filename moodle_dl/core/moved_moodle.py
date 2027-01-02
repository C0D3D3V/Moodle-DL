"""
A Moodle can get another address. Only the student knows whether it is still the same one, so the login asks him, see
find_former_moodle() in login.py. His "yes" is saved as a note beside the login. The next run changes the archive
before it asks the Moodle anything, because otherwise everything would arrive once more.
"""

import logging
import sqlite3
from urllib.parse import urlsplit

from moodle_dl.config import ConfigHelper
from moodle_dl.core.moved_folder import DATABASE_NAME, find_misc_files_folder
from moodle_dl.core.session import Session
from moodle_dl.failures import ArchiveNotMovedError
from moodle_dl.moodle.former_addresses import AddressChange, name_of_link
from moodle_dl.moodle.hosts import host_and_port, is_same_moodle
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moved_database import change_address, find_entry_of, load_former_addresses
from moodle_dl.types import MoodleURL


def find_noted_address(config: ConfigHelper) -> MoodleURL | None:
    "@return: Where the Moodle was, if the archive does not have its new address yet"
    note = config.get_property_or('moodle_moved_from')
    if note is None:
        return None
    try:
        return MoodleService.parse_moodle_url(note)
    except (ValueError, AttributeError):
        logging.warning('moodle_moved_from in config.json is no address of a Moodle. It is ignored.')
        return None


def find_file_of(session: Session, site: MoodleURL) -> str | None:
    """
    @return: The address of something that this Moodle has given and that the folder has
    @raise sqlite3.Error: The database can not be read.
    """
    db_file = _find_database(session)
    return None if db_file is None else find_entry_of(db_file, site)


def _find_database(session: Session) -> str | None:
    db_file = find_misc_files_folder(session) / DATABASE_NAME
    return str(db_file) if db_file.is_file() else None


def read_former_address(session: Session, address: str, site: MoodleURL) -> MoodleURL | None:
    """
    For the option --moodle-moved-from, where nobody asks whether the Moodle has moved.
    @param address: With or without http:// or https://
    @param site: Where the Moodle is now
    @return: None if the files already have the new address, because a script can have the option in each run
    @raise ValueError: The folder has nothing from there.
    """
    former = MoodleService.parse_moodle_url(address if '://' in address else f'https://{address}')
    known_address = find_file_of(session, former)
    if known_address is not None:
        # The files can have another spelling than the option.
        known_host = urlsplit(known_address).netloc
        former = MoodleURL(known_address.lower().startswith('http://'), known_host, former.path)
        if former.url_for_links != site.url_for_links:
            return former
    db_file = _find_database(session)
    left_addresses = load_former_addresses(db_file, with_undone_moves=True) if db_file is not None else []
    if any(is_same_moodle(former, left_address) for left_address in left_addresses):
        logging.info('The files in this folder are not from %s any more.', host_and_port(former))
        return None
    if former.url_for_links == site.url_for_links:
        raise ValueError(
            f'Your Moodle is at {former.url_for_links} now, so it can not have moved from there. Nothing was changed.'
        )
    raise ValueError(f'This folder has no files from {former.url_for_links}. Nothing was changed.')


def note_former_address(session: Session, address: str) -> None:
    "The next scan follows it. @raise ValueError: See read_former_address()"
    former = read_former_address(session, address, session.config.get_moodle_URL())
    if former is not None:
        session.config.set_property('moodle_moved_from', former.url_for_links)


def name_both(old: MoodleURL, new: MoodleURL) -> tuple[str, str]:
    "For the user. The folders are there only if the hosts do not tell the two apart."
    names = host_and_port(old), host_and_port(new)
    return names if names[0] != names[1] else (names[0] + old.path, names[1] + new.path)


def follow_moved_moodle(session: Session) -> bool:
    """
    The caller holds the lock of the run.
    @return: Whether the archive has the new address since this call
    @raise ArchiveNotMovedError: Nothing was changed, and the next run tries it again.
    """
    old = find_noted_address(session.config)
    if old is None:
        _forget_unusable_address(session.config)
        return False
    new = session.config.get_moodle_URL()
    change = AddressChange(old, new)
    try:
        copy = change_address(session.open_database().db_file, change)
    except (sqlite3.Error, OSError, RuntimeError) as error:
        raise ArchiveNotMovedError from error
    _finish(session, change)
    if copy is not None:
        logging.info(
            'Your Moodle has a new address now: %s. Your files are unchanged. A copy of the old database is in %s.',
            new.url_for_links,
            copy,
        )
    return copy is not None


def _forget_unusable_address(config: ConfigHelper) -> None:
    def is_noted() -> bool:
        return config.get_property_or('moodle_moved_from') is not None and find_noted_address(config) is None

    if is_noted():
        with config.in_one_write(may_replace_damaged_file=False):
            # Another program can have noted a usable one in the meantime.
            if is_noted():
                config.remove_property('moodle_moved_from')


def _finish(session: Session, change: AddressChange) -> None:
    config = session.config
    try:
        # The user can have logged in again in the meantime.
        session.load_config()
        with config.in_one_write(may_replace_damaged_file=False):
            site = config.get_moodle_URL()
            is_still_noted = find_noted_address(config) == change.old
            if not is_still_noted and not is_same_moodle(site, change.old):
                return
            skipped = config.get_always_skip_files()
            changed = [_change_skipped_link(entry, change) for entry in skipped]
            if changed != skipped:
                config.set_property('always_skip_files', changed)
            if site == change.new:
                config.remove_property('moodle_moved_from')
            else:
                # The login is for another address now, and the next run has to move the files from here.
                config.set_property('moodle_moved_from', change.new.url_for_links)
    except (OSError, ValueError, ConfigHelper.NoConfigError) as error:
        # The archive is complete. The next run finds nothing more to change there and tries this again.
        logging.warning('config.json could not be changed: %s', error)


def _change_skipped_link(entry: str, change: AddressChange) -> str:
    "@param entry: Of always_skip_key(). It ends with the name of the file, and that of a link is its address."
    place, separator, rest = entry.partition('::http')
    return f'{place}::{name_of_link(change.apply_to("http" + rest))}' if separator else entry
