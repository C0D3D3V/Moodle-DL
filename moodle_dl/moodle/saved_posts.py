"""Which posts of forums the archive has, and up to which time it knows a discussion."""

import re
from collections.abc import Collection, Hashable, Iterable, Mapping
from urllib.parse import parse_qs, urlsplit

from moodle_dl.types import File

# The name of a saved post begins with "[<post id>]". Restricted file names have no brackets, some only the number.
_ID_OF_SAVED_POST = re.compile(r'\[?([0-9]+)(?:[\]_]|$)')


def parse_post_id(filename: str) -> int | None:
    "@param filename: The content_filename of the text of a post"
    match = _ID_OF_SAVED_POST.match(filename)
    return int(match[1]) if match is not None else None


def is_saved_placeholder(file: File) -> bool:
    """
    Whether this entry is the text that Moodle sent instead of a deleted or hidden post. Versions before 2.3.12 saved it
    like a post.
    """
    return (
        file.module_modname == 'forum'
        and file.content_type == 'description'
        and file.content_timemodified == 0
        # The intro of the forum lies in the root.
        and file.content_filepath != '/'
        and parse_post_id(file.content_filename) is not None
    )


class SavedPosts:
    "Ids of posts and discussions are unique on a Moodle site, so a discussion that moved to another forum stays known."

    def __init__(self, saved_texts: Iterable[File] = (), noted_files: Iterable[File] = ()):
        """
        @param saved_texts: The texts of posts that were ever saved, also deleted and replaced ones
        @param noted_files: Files that will be saved later, see pending_files.py
        """
        self._post_ids = set()
        self._time_of_last_reading: dict[tuple[str, int], int] = {}
        self._time_of_discussion: dict[int, int] = {}
        # Up to version 2.3.11, and for Moodle before 3.7 also later, no address that names the discussion was stored.
        self._time_of_unknown_discussions: dict[tuple[str, int], int] = {}
        for file in saved_texts:
            self._add(file)
            _raise_time(self._time_of_last_reading, file.activity_key, _get_known_time(file))
        for file in noted_files:
            if file.module_modname == 'forum' and file.content_type == 'description':
                self._add(file)

    def _add(self, file: File) -> None:
        # Without a time it is a placeholder, or the intro of the forum.
        if file.content_timemodified == 0:
            return
        self._post_ids.add(parse_post_id(file.content_filename))
        discussion_id = _parse_discussion_id(file.content_fileurl)
        if discussion_id is None:
            _raise_time(self._time_of_unknown_discussions, file.activity_key, _get_known_time(file))
        else:
            _raise_time(self._time_of_discussion, discussion_id, _get_known_time(file))

    def has_all(self, post_ids: Collection[int]) -> bool:
        return self._post_ids.issuperset(post_ids)

    def get_time_of_last_reading(self, module_id: int, forum_id: int) -> int:
        """
        Unlike MoodleMod.get_last_timestamp(), it is never the future start of a scheduled discussion.
        @param forum_id: The instance id, which entries can have instead of the course module id
        @return: Unix seconds. A sync that saved something has read the list of discussions at about this time or later.
        """
        return _get_time_of_forum(self._time_of_last_reading, module_id, forum_id)

    def get_known_time_of_discussion(self, module_id: int, forum_id: int, discussion_id: int) -> int:
        "@return: Unix seconds. The archive has the posts of the discussion up to this time, 0 if it has none."
        return max(
            self._time_of_discussion.get(discussion_id, 0),
            _get_time_of_forum(self._time_of_unknown_discussions, module_id, forum_id),
        )


def _get_time_of_forum(times: Mapping[tuple[str, int], int], module_id: int, forum_id: int) -> int:
    return max(times.get(('module', module_id), 0), times.get(('instance', forum_id), 0))


def _raise_time(times: dict[Hashable, int], key: Hashable, time: int) -> None:
    times[key] = max(times.get(key, 0), time)


def _get_known_time(file: File) -> int:
    # The posts of a scheduled discussion have its start as their time, and teachers save them before that.
    # An entry has no time_stamp if it was saved without a download.
    return min(file.content_timemodified, file.time_stamp or file.content_timemodified)


def _parse_discussion_id(url: str | None) -> int | None:
    try:
        address = urlsplit(url or '')
    except ValueError:
        return None
    if not address.path.endswith('/mod/forum/discuss.php'):
        return None
    ids = parse_qs(address.query).get('d', [''])
    return int(ids[0]) if ids[0].isdecimal() else None
