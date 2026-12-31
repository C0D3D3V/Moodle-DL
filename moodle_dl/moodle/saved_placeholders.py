"""Versions before 2.3.12 saved the text that Moodle before 4.0 sends instead of a hidden forum post."""

import logging
import os
import sqlite3

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.pending_files import are_of_same_activity
from moodle_dl.moodle.saved_posts import is_saved_placeholder, parse_post_id
from moodle_dl.types import File
from moodle_dl.utils import PathTools as PT


def replace_saved_placeholders(database: StateRecorder) -> None:
    """
    Each placeholder becomes an old version of its post, if the archive has that by now. One that came after the post
    stands for its deletion and stays.
    """
    try:
        placeholders = [file for file in database.get_current_forum_texts_without_time() if is_saved_placeholder(file)]
        if not placeholders:
            return
        texts = database.get_all_saved_texts_of_forums()
        paths = [PT.absolute_path(entry.saved_to) for entry in database.get_current_entries()]
        posts = [file for file in texts if file.content_timemodified > 0]
        for placeholder in placeholders:
            post = _find_post(placeholder, posts)
            if post is not None:
                _replace(database, placeholder, post, paths.count(PT.absolute_path(placeholder.saved_to)) > 1)
    except sqlite3.Error as err:
        logging.warning('The placeholders of forum posts are left for the next run: %s', err)


def _is_current(file: File) -> bool:
    return not (file.deleted or file.modified or file.moved)


def _find_post(placeholder: File, posts: list[File]) -> File | None:
    post_id = parse_post_id(placeholder.content_filename)
    versions = [
        post
        for post in posts
        if parse_post_id(post.content_filename) == post_id and are_of_same_activity(post, placeholder)
    ]
    if any(post.file_id < placeholder.file_id for post in versions):
        return None
    return next(filter(_is_current, versions), None)


def _replace(database: StateRecorder, placeholder: File, post: File, is_path_shared: bool) -> None:
    old_path = placeholder.saved_to
    is_renamed = os.path.isfile(old_path) and not is_path_shared
    if is_renamed:
        placeholder.saved_to = PT.get_unused_path_of_old_version(old_path)
        try:
            os.rename(old_path, placeholder.saved_to)
        except OSError as err:
            logging.warning('The placeholder %r is left for the next run: %s', old_path, err)
            return
    try:
        database.store_as_old_version(placeholder, post)
    except sqlite3.Error:
        if is_renamed:
            _give_name_back(placeholder.saved_to, old_path)
        raise


def _give_name_back(path: str, old_path: str) -> None:
    try:
        os.rename(path, old_path)
    except OSError as err:
        logging.warning('The placeholder %r keeps the name %r: %s', old_path, path, err)
