"""
Improvements of pages that are saved already. They need no Moodle, and each needs the consent of the user for itself,
because it changes files. The database stays as it is: it describes what Moodle has sent.
"""

import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from moodle_dl.core.archive import are_paths_settled
from moodle_dl.core.session import Session
from moodle_dl.downloader.local_links import path_for_access, replace_content
from moodle_dl.error_text import describe_error
from moodle_dl.moodle.old_pages import PageKind, clean_page, read_kind_of_page
from moodle_dl.utils import PathTools as PT


@dataclass(frozen=True)
class Improvement:
    # Kinds of activities, as in the database
    module_kinds: frozenset[str]
    read_kind: Callable[[str], PageKind]
    # Gets the page and its title. The result must be no old page any more.
    improve: Callable[[bytes, str], bytes]


QUIZZES_AND_LESSONS = Improvement(frozenset({'quiz', 'lesson'}), read_kind_of_page, clean_page)


class PathsNotSettledError(Exception):
    "The folder has moved, and the paths in the database can lead to files of another one until the next scan."


@dataclass(frozen=True)
class OldPages:
    "Absolute paths"

    old: list[str] = field(default_factory=list)
    # Somebody has changed the part that would be replaced, so they stay as they are.
    changed: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ImprovementResult:
    "Numbers of pages"

    improved: int = 0
    changed: int = 0
    # Locked, write protected or not readable
    failed: int = 0
    missing: int = 0
    # After a stop
    left_over: int = 0


def find_old_pages(session: Session, improvement: Improvement, stop: threading.Event | None = None) -> OldPages:
    """
    Changes nothing. Also finds old versions of a page and pages that were deleted on Moodle.
    @param stop: Ends the search early
    @raise PathsNotSettledError: See there
    @raise UnreadableDatabaseError, sqlite3.Error, OSError: Nobody knows which pages there are
    """
    if not are_paths_settled(session):
        raise PathsNotSettledError('The folder has moved. Scan first.')
    pages = OldPages()
    paths = session.open_database().get_paths_of_saved_pages(improvement.module_kinds)
    for path in dict.fromkeys(map(PT.absolute_path, paths)):
        if stop is not None and stop.is_set():
            break
        try:
            kind = improvement.read_kind(path_for_access(path))
        except FileNotFoundError:
            pages.missing.append(path)
        except (OSError, ValueError) as error:
            logging.warning('%r could not be read: %s', path, describe_error(error))
            pages.unreadable.append(path)
        else:
            if kind is PageKind.OLD:
                pages.old.append(path)
            elif kind is PageKind.OLD_AND_CHANGED:
                logging.info('%r stays as it is, because its beginning or its end was changed', path)
                pages.changed.append(path)
    return pages


def improve_old_pages(
    session: Session,
    improvement: Improvement,
    stop: threading.Event | None = None,
    on_progress: Callable[[int, int], None] = lambda _done, _total: None,
) -> ImprovementResult:
    """
    The caller holds the lock of the run. Each page is replaced at once, so a stop or a crash leaves no broken one.
    @param on_progress: Gets the number of finished pages and of all
    @raise PathsNotSettledError, UnreadableDatabaseError, sqlite3.Error, OSError: Like find_old_pages()
    """
    pages = find_old_pages(session, improvement, stop)
    improved = failed = missing = 0
    for done, path in enumerate(pages.old):
        if stop is not None and stop.is_set():
            break
        on_progress(done, len(pages.old))
        try:
            _improve(path, improvement)
            improved += 1
        except FileNotFoundError:
            missing += 1
        except (OSError, ValueError) as error:
            logging.warning('%r could not be changed: %s', path, describe_error(error))
            failed += 1
    return ImprovementResult(
        improved=improved,
        changed=len(pages.changed),
        failed=failed + len(pages.unreadable),
        missing=missing + len(pages.missing),
        left_over=len(pages.old) - improved - failed - missing,
    )


def _improve(path: str, improvement: Improvement) -> None:
    path_on_disk = path_for_access(path)
    with open(path_on_disk, 'rb') as file:
        page = file.read()
    # Otherwise only the folder would decide whether the file can be replaced.
    if not os.access(path_on_disk, os.W_OK):
        raise PermissionError('It is write protected')
    replace_content(path_on_disk, improvement.improve(page, Path(path).stem))
