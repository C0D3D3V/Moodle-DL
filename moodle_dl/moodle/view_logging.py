"""Activities that can only be downloaded through a page that logs a view on Moodle."""

import logging
import os
from collections.abc import Collection

from moodle_dl.config_schema import view_logging_option
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.page_guard import MoodlePageGuard, MoodlePageRefusedError
from moodle_dl.types import VIEW_LOGGING_WARNING, Course, File, MoodleURL

RETRY_ADVICE = (
    'Moodle-DL does not try this again by itself, because each try can log a view. To try again, remove the activity'
    ' from the database (`moodle-dl --manage-database`, or Missing Files in the GUI).'
)


def remove_files_that_would_log_a_view(
    courses: list[Course],
    moodle_url: MoodleURL,
    opted_in_mods: Collection[str],
    are_cookies_valid: bool,
    database: StateRecorder,
) -> list[Course]:
    """
    Remove activities whose page logs a view, unless the user opted in and the page was never opened before.
    Remove links in descriptions to Moodle pages that may not be opened. Also removes courses without any file left.
    """
    opened_module_ids = database.get_ids_of_modules_with_logged_view()
    guard = MoodlePageGuard(moodle_url)
    skipped_modules: dict[str, set[str]] = {}
    modules_with_refused_links: set[str] = set()

    for course in courses:
        kept_files = []
        for file in course.files:
            mod = file.view_logging_mod
            if file.deleted or (mod is not None and _can_be_moved_locally(file)):
                kept_files.append(file)
            elif mod is None:
                refusal = _refusal_of_link(guard, file)
                if refusal is None:
                    kept_files.append(file)
                else:
                    logging.debug('Link in %r skipped: %s', file.module_name, refusal)
                    modules_with_refused_links.add(file.module_name)
            elif not file.content_fileurl:
                logging.debug('%r has no page the student can open', file.module_name)
            elif file.module_id in opened_module_ids:
                logging.debug('%r is not opened again, because that could log another view', file.module_name)
            elif mod not in opted_in_mods:
                skipped_modules.setdefault(mod, set()).add(file.module_name)
            elif are_cookies_valid:
                kept_files.append(file)
            else:
                logging.debug('%r needs a Moodle cookie', file.module_name)
        course.files = kept_files

    for mod, module_names in sorted(skipped_modules.items()):
        logging.info(
            'Skipped %s: %s. They can only be downloaded through a page that logs a view. %s.'
            ' Set %s to true to download them anyway.',
            mod,
            _join_names(module_names),
            VIEW_LOGGING_WARNING,
            view_logging_option(mod),
        )
    if modules_with_refused_links:
        logging.info(
            'Skipped links to Moodle pages in: %s. Opening them could log a view or complete the activity.',
            _join_names(modules_with_refused_links),
        )
    return [course for course in courses if course.files]


def log_activities_without_file(
    database: StateRecorder, online_course_ids: Collection[int], opted_in_mods: Collection[str]
) -> None:
    "Name the activities that count as done, but whose download failed or whose file was removed."
    names = {
        file.module_name
        for course in database.get_stored_files()
        if course.id in online_course_ids
        for file in course.files
        if file.view_logging_mod in opted_in_mods and not os.path.isfile(file.saved_to)
    }
    if names:
        logging.info('Marked as done, but without a file: %s. %s', _join_names(names), RETRY_ADVICE)


def _join_names(module_names: set[str]) -> str:
    return ', '.join(sorted(module_names))


def _can_be_moved_locally(file: File) -> bool:
    return bool(file.moved) and file.old_file is not None and os.path.isfile(file.old_file.saved_to)


def _refusal_of_link(guard: MoodlePageGuard, file: File) -> MoodlePageRefusedError | None:
    if not file.module_modname.startswith('cookie_mod-'):
        return None
    try:
        guard.check(file.content_fileurl)
    except MoodlePageRefusedError as err:
        return err
    return None
