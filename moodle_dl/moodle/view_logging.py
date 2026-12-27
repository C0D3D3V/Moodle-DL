"""Activities that can only be downloaded through a page that logs a view on Moodle."""

import logging
import os
from typing import Dict, List, Set

from moodle_dl.config import view_logging_option
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.page_guard import MoodlePageGuard, MoodlePageRefusedError
from moodle_dl.types import Course, File, MoodleURL


def remove_files_that_would_log_a_view(
    courses: List[Course], moodle_url: MoodleURL, opted_in_mods: List[str], database: StateRecorder
) -> List[Course]:
    """
    Remove activities whose page logs a view, unless the user opted in and the page was never opened before.
    Remove links in descriptions to Moodle pages that may not be opened. Also removes courses without any file left.
    """
    opened_module_ids = database.get_ids_of_modules_with_logged_view()
    guard = MoodlePageGuard(moodle_url)
    skipped_modules: Dict[str, Set[str]] = {}
    modules_with_refused_links: Set[str] = set()

    for course in courses:
        kept_files = []
        for file in course.files:
            if file.deleted:
                kept_files.append(file)
            elif file.logs_view:
                if _can_be_moved_locally(file):
                    kept_files.append(file)
                elif not file.content_fileurl:
                    logging.debug('%r has no page the student can open', file.module_name)
                elif file.module_id in opened_module_ids:
                    logging.debug('%r is not opened again, because that would log another view', file.module_name)
                elif file.cookie_mod in opted_in_mods:
                    kept_files.append(file)
                else:
                    skipped_modules.setdefault(file.cookie_mod, set()).add(file.module_name)
            elif file.module_modname.startswith('cookie_mod-') and _is_refused(guard, file.content_fileurl):
                logging.debug('Link in %r skipped: %s', file.module_name, file.content_fileurl)
                modules_with_refused_links.add(file.module_name)
            else:
                kept_files.append(file)
        course.files = kept_files

    for mod, module_names in sorted(skipped_modules.items()):
        logging.info(
            'Skipped %s: %s. They can only be downloaded through a page that logs a view: teachers see it, and the'
            ' activity may count as completed. Set %s to true to download them anyway.',
            mod,
            _join_names(module_names),
            view_logging_option(mod),
        )
    if modules_with_refused_links:
        logging.info(
            'Skipped links to Moodle pages in: %s. Opening them could log a view or complete the activity.',
            _join_names(modules_with_refused_links),
        )
    return [course for course in courses if course.files]


def log_opened_but_missing_modules(database: StateRecorder) -> None:
    "Name the activities whose page was opened, but whose download failed, was interrupted or was removed."
    missing = {
        file.module_name
        for course in database.get_stored_files()
        for file in course.files
        if file.logs_view and not os.path.exists(file.saved_to)
    }
    if missing:
        logging.info(
            'Not downloaded, because opening the page again would log another view: %s.'
            ' To try again, remove them from the database (`moodle-dl --manage-database`, or Missing Files in the'
            ' GUI).',
            _join_names(missing),
        )


def _join_names(module_names: Set[str]) -> str:
    return ', '.join(sorted(module_names))


def _can_be_moved_locally(file: File) -> bool:
    return bool(file.moved) and file.old_file is not None and os.path.exists(file.old_file.saved_to)


def _is_refused(guard: MoodlePageGuard, url: str) -> bool:
    try:
        guard.check(url)
    except MoodlePageRefusedError:
        return True
    return False
