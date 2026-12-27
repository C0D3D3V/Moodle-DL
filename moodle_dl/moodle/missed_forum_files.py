"""
Older versions saved the text of a forum post also if its attachment failed, and did not save pictures in the text. A
sync asks only for newer posts, so each forum of an existing archive is read in full once. What is missing is noted
like a file that did not arrive, see pending_files.py.
"""

import asyncio
import logging
import re
from typing import NamedTuple

from moodle_dl.database import StateRecorder
from moodle_dl.discussion_queue import DiscussionQueue, QueuedDiscussion
from moodle_dl.moodle.answer_fields import MalformedAnswerError, get_text, select_files
from moodle_dl.moodle.error_answers import refuses_all_requests
from moodle_dl.moodle.mods import MoodleMod
from moodle_dl.moodle.mods.forum import Discussion, ForumMod, ForumPost
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, find_copied_file, find_path_of_copy, parse_pluginfile_url
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.moodle.result_builder import ResultBuilder
from moodle_dl.types import File

# The name of a saved post begins with "[<post id>]". Restricted file names have no brackets, some only the number.
_ID_OF_SAVED_POST = re.compile(r'\[?([0-9]+)(?:[\]_]|$)')


async def note_missed_forum_files(
    mods: list[MoodleMod],
    result_builder: ResultBuilder,
    database: StateRecorder,
    core_contents: dict[int, list[dict]],
    fetched_mods_files: dict[str, dict],
) -> None:
    "@param fetched_mods_files: What the mods fetched in this run, by mod name, then course id, then course module id"
    for mod in mods:
        if isinstance(mod, ForumMod) and mod.reads_discussions:
            forums = fetched_mods_files[mod.MOD_NAME]
            await MissedForumFiles(mod, result_builder, database, core_contents, forums).note_missed_files()


class MissedForumFiles:
    # A run that is stopped loses the answers of one batch at most.
    DISCUSSIONS_PER_BATCH = 50
    # Both are a little shorter than a day and a week, because a daily sync does not start at the exact second.
    # The connection or the whole site failed, so the discussion itself can be fine.
    SECONDS_AFTER_TROUBLE = 20 * 60 * 60
    # Moodle refuses this discussion or it is gone, which seldom changes.
    SECONDS_AFTER_REFUSAL = 7 * 24 * 60 * 60 - 4 * 60 * 60

    def __init__(
        self,
        forum_mod: ForumMod,
        result_builder: ResultBuilder,
        database: StateRecorder,
        core_contents: dict[int, list[dict]],
        forums: dict[int, dict[int, dict]],
    ):
        """
        @param core_contents: The sections of each course, by course id
        @param forums: What forum_mod fetched in this run, by course id, then course module id
        """
        self._forum_mod = forum_mod
        self._result_builder = result_builder
        self._database = database
        self._core_contents = core_contents
        self._forums = {
            module_id: forum
            for in_course in forums.values()
            for module_id, forum in in_course.items()
            if isinstance(module_id, int)
        }
        self._course_id_of = {
            module_id: course_id for course_id, in_course in forums.items() for module_id in in_course
        }
        self._queue = DiscussionQueue(database.db_file)
        self._archives: dict[int, _ArchivedPosts] = {}

    async def note_missed_files(self) -> None:
        """
        Takes one request per discussion, but only once. A discussion that can not be read is tried again later and
        does not stop the sync.
        """
        await self._list_forums()
        discussions = [discussion for discussion in self._queue.get_due() if discussion.module_id in self._forums]
        if not discussions:
            return

        logging.info(
            'Older versions did not save all files of forum posts. %d old discussions are read once to find them',
            len(discussions),
        )
        count_of_files = count_of_failures = 0
        for start in range(0, len(discussions), self.DISCUSSIONS_PER_BATCH):
            batch = discussions[start : start + self.DISCUSSIONS_PER_BATCH]
            result = await self._read_batch(batch)
            count_of_files += result.noted_files
            count_of_failures += result.failures
            logging.info('Read %d of %d old discussions', start + len(batch), len(discussions))
            if result.was_moodle_in_trouble:
                break

        if count_of_failures > 0:
            logging.warning('%d old discussions could not be read. They are tried again later', count_of_failures)
        if count_of_files > 0:
            logging.info('Found %d missing files of old forum posts. They are not reported as new', count_of_files)

    async def _list_forums(self) -> None:
        listed_ids = self._queue.get_ids_of_listed_forums()
        await asyncio.gather(
            *[self._list_forum(module_id) for module_id in self._forums if module_id not in listed_ids]
        )

    async def _list_forum(self, module_id: int) -> None:
        forum = self._forums[module_id]
        try:
            if self._forum_mod.get_time_of_last_saved_post(forum) == 0:
                # Then this run lists all posts, and notes them before it saves the first one.
                self._queue.add_forum(module_id)
                return
            discussions = await self._forum_mod.fetch_all_discussions(forum)
            if not discussions:
                # The archive has posts of this forum, so most likely the student can not see them now.
                logging.info('Moodle lists no discussion of the forum %r. It is asked again', forum.get('name'))
                return
            self._queue.add_forum(
                module_id,
                [QueuedDiscussion(module_id, item.discussion_id, item.subject, item.created) for item in discussions],
            )
        except Exception as err:
            # The other forums do not depend on it, and its answer can have any form.
            logging.warning('The old discussions of the forum %r could not be listed: %r', forum.get('name'), err)

    async def _read_batch(self, batch: list[QueuedDiscussion]) -> '_BatchResult':
        answers = await asyncio.gather(
            *[self._fetch_missed_files(discussion) for discussion in batch], return_exceptions=True
        )
        read, refused, troubled, noted_files = [], [], [], []
        for discussion, answer in zip(batch, answers, strict=True):
            if isinstance(answer, list):
                read.append(discussion)
                noted_files += [(self._course_id_of[discussion.module_id], file) for file in answer]
                continue
            if not isinstance(answer, Exception):
                raise answer
            # One broken discussion must not cost the others, and its answer can have any form.
            logging.info('The old discussion %r could not be read: %r', discussion.subject, answer)
            (troubled if _concerns_whole_site(answer) else refused).append(discussion)

        # In this order, a run that is killed in between reads the discussions again and finds the notes.
        if noted_files:
            self._database.store_pending_files(noted_files)
        self._queue.remove(read)
        self._queue.postpone(refused, self.SECONDS_AFTER_REFUSAL)
        self._queue.postpone(troubled, self.SECONDS_AFTER_TROUBLE)
        return _BatchResult(len(noted_files), len(refused) + len(troubled), len(troubled) == len(batch))

    async def _fetch_missed_files(self, discussion: QueuedDiscussion) -> list[File]:
        posts = await self._forum_mod.fetch_posts(
            Discussion(discussion.discussion_id, discussion.subject, discussion.created)
        )
        course_id = self._course_id_of[discussion.module_id]
        if course_id not in self._archives:
            self._archives[course_id] = _ArchivedPosts(self._database, course_id)
        archive = self._archives[course_id]
        time_of_last_saved_post = self._forum_mod.get_time_of_last_saved_post(self._forums[discussion.module_id])

        files = []
        for post in posts:
            # A sync lists newer posts anyway, and reports them.
            if post.is_placeholder or post.time > time_of_last_saved_post:
                continue
            is_saved = archive.has_post(post)
            files += [
                file
                for file in self._build_files(discussion.module_id, post)
                # A saved text stays as it is, and so do the links in it.
                if not is_saved or find_copied_file(file) is not None
            ]
        missed_files = archive.take_missing(files)
        for file in missed_files:
            file.was_missed = True
        return missed_files

    def _build_files(self, module_id: int, post: ForumPost) -> list[File]:
        forum = self._forums[module_id]
        text, *attachments = post.files
        # Nothing damaged must get into a note, because the note would fail or stop the next runs too.
        get_text(text, 'fileurl')
        listed_files = select_files({'attachments': attachments}, 'attachments')
        attachments = [
            {**file, 'type': 'forum_file'}
            for file in listed_files
            if file.get('filename') and parse_pluginfile_url(file.get('fileurl')) is not None
        ]
        if len(attachments) < len(listed_files):
            logging.warning('An attachment of %r has no name or no address of a file', text['filename'])
        return self._result_builder.get_files_of_mod_entry(
            self._core_contents.get(self._course_id_of[module_id], []),
            ForumMod.MOD_NAME,
            module_id,
            {'id': forum['id'], 'name': forum['name'], 'files': [text, *attachments]},
        )


class _BatchResult(NamedTuple):
    noted_files: int
    failures: int
    # Then the next batch would most likely fail too.
    was_moodle_in_trouble: bool


def _concerns_whole_site(error: Exception) -> bool:
    if isinstance(error, MalformedAnswerError):
        return False
    if isinstance(error, RequestRejectedError):
        # Without a code, the token has expired or the web service is switched off.
        return error.error_code == '' or refuses_all_requests(error.error_code)
    return isinstance(error, ConnectionError)


class _ArchivedPosts:
    """
    What the database knows of a course, also if it was replaced or deleted. A file that the student removed from the
    disk still has its entry, so it does not come back.
    """

    def __init__(self, database: StateRecorder, course_id: int):
        entries = database.get_all_entries_of_course(course_id)
        entries += [pending.file for pending in database.get_pending_files() if pending.course_id == course_id]
        self._paths_on_moodle = {path for entry in entries if (path := find_path_of_copy(entry))}
        self._post_ids = {
            int(match[1])
            for entry in entries
            if entry.module_modname == ForumMod.MOD_NAME
            and entry.content_type == 'description'
            # Without a time it is the placeholder of a post that was hidden.
            and entry.content_timemodified != 0
            and (match := _ID_OF_SAVED_POST.match(entry.content_filename))
        }

    def has_post(self, post: ForumPost) -> bool:
        if not isinstance(post.post_id, int):
            raise MalformedAnswerError('A post in the answer of Moodle has no id.')
        return post.post_id in self._post_ids

    def take_missing(self, files: list[File]) -> list[File]:
        "@return: The files that the archive lacks. It counts them as known from now on"
        missing_files = []
        # Before 3.7 Moodle lists the pictures of a text too. A sync also prefers the listed file.
        for file in sorted(files, key=lambda file: file.content_type == EMBEDDED_FILE_TYPE):
            path = find_path_of_copy(file)
            if path is not None:
                if path in self._paths_on_moodle:
                    continue
                self._paths_on_moodle.add(path)
            missing_files.append(file)
        return missing_files
