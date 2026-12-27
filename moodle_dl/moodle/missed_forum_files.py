"""
Older versions saved the text of a forum post also if its attachment failed, and did not save pictures in the text. A
sync asks only for newer posts, so each forum of an existing archive is read in full once. What is missing is noted
like a file that did not arrive, see pending_files.py.
"""

import asyncio
import logging
import re

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.mods.forum import Discussion, ForumMod, ForumPost
from moodle_dl.moodle.pluginfile import find_copied_file
from moodle_dl.moodle.result_builder import ResultBuilder
from moodle_dl.types import File
from moodle_dl.unread_discussions import UnreadDiscussion, UnreadDiscussions

# The name of a saved post begins with "[<post id>]", or with "<post id>_" if file names are restricted.
_ID_OF_SAVED_POST = re.compile(r'\[?(\d+)[\]_]')


class MissedForumFiles:
    # A run that is stopped loses the answers of one batch at most.
    DISCUSSIONS_PER_BATCH = 50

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
        self._forums = {module_id: forum for in_course in forums.values() for module_id, forum in in_course.items()}
        self._course_id_of = {
            module_id: course_id for course_id, in_course in forums.items() for module_id in in_course
        }
        self._unread = UnreadDiscussions(database.db_file)
        self._archives: dict[int, _ArchivedPosts] = {}

    async def note_missed_files(self) -> None:
        """
        Takes one request per discussion, but only once. A discussion that can not be read is tried again on another
        day and does not stop the sync.
        """
        if not self._forum_mod.reads_discussions:
            return
        await self._list_forums()
        discussions = [discussion for discussion in self._unread.get_due() if discussion.module_id in self._forums]
        if not discussions:
            return

        logging.info(
            'Older versions did not save all files of forum posts. %d old discussions are read once to find them',
            len(discussions),
        )
        count_of_files = count_of_failures = 0
        for start in range(0, len(discussions), self.DISCUSSIONS_PER_BATCH):
            batch = discussions[start : start + self.DISCUSSIONS_PER_BATCH]
            noted_files, failures = await self._read_batch(batch)
            count_of_files += noted_files
            count_of_failures += failures
            logging.info('Read %d of %d old discussions', start + len(batch), len(discussions))
            if failures == len(batch):
                # Most likely Moodle is in trouble, so the others wait for the next run.
                break

        if count_of_failures > 0:
            logging.warning('%d old discussions could not be read. They are tried again in a day', count_of_failures)
        if count_of_files > 0:
            logging.info('Found %d missing files of old forum posts. They are not reported as new', count_of_files)

    async def _list_forums(self) -> None:
        listed_ids = self._unread.get_ids_of_listed_forums()
        await asyncio.gather(
            *[self._list_forum(module_id) for module_id in self._forums if module_id not in listed_ids]
        )

    async def _list_forum(self, module_id: int) -> None:
        forum = self._forums[module_id]
        if self._forum_mod.get_time_of_last_saved_post(forum) == 0:
            # Then this run lists all posts, and notes them before it saves the first one.
            self._unread.add_forum(module_id)
            return
        try:
            discussions = await self._forum_mod.fetch_all_discussions(forum)
            self._unread.add_forum(
                module_id,
                [UnreadDiscussion(module_id, item.discussion_id, item.subject, item.created) for item in discussions],
            )
        except Exception as err:
            # The other forums do not depend on it, and its answer can have any form.
            logging.warning('The old discussions of the forum %r could not be listed: %s', forum.get('name'), err)

    async def _read_batch(self, batch: list[UnreadDiscussion]) -> tuple[int, int]:
        "@return: The number of noted files, and of discussions that could not be read"
        answers = await asyncio.gather(*[self._fetch_missed_files(discussion) for discussion in batch])
        read, failed, noted_files = [], [], []
        for discussion, files in zip(batch, answers, strict=True):
            if files is None:
                failed.append(discussion)
                continue
            read.append(discussion)
            noted_files += [(self._course_id_of[discussion.module_id], file) for file in files]

        # In this order, a run that is killed in between reads the discussions again and finds the notes.
        if noted_files:
            self._database.store_pending_files(noted_files)
        self._unread.remove(read)
        self._unread.postpone(failed)
        return len(noted_files), len(failed)

    async def _fetch_missed_files(self, discussion: UnreadDiscussion) -> list[File] | None:
        "@return: None if the discussion could not be read"
        try:
            posts = await self._forum_mod.fetch_posts(
                Discussion(discussion.discussion_id, discussion.subject, discussion.created)
            )
            return self._find_missed_files(discussion.module_id, posts)
        except Exception as err:
            # One broken discussion must not cost the others, and its answer can have any form.
            logging.warning('The old discussion %r could not be read: %s', discussion.subject, err)
            return None

    def _find_missed_files(self, module_id: int, posts: list[ForumPost]) -> list[File]:
        course_id = self._course_id_of[module_id]
        if course_id not in self._archives:
            self._archives[course_id] = _ArchivedPosts(self._database, course_id)
        archive = self._archives[course_id]

        # A sync lists the newer posts anyway, and reports them.
        time_of_last_saved_post = self._forum_mod.get_time_of_last_saved_post(self._forums[module_id])
        old_posts = [post for post in posts if post.time <= time_of_last_saved_post]

        files = self._build_files(module_id, [post for post in old_posts if not archive.has_post(post)])
        # A saved text stays as it is, and so do the links in it.
        files += [
            file
            for file in self._build_files(module_id, [post for post in old_posts if archive.has_post(post)])
            if find_copied_file(file) is not None
        ]
        missed_files = archive.take_missing(files)
        for file in missed_files:
            file.was_missed = True
        return missed_files

    def _build_files(self, module_id: int, posts: list[ForumPost]) -> list[File]:
        forum = self._forums[module_id]
        return self._result_builder.get_files_of_mod_entry(
            self._core_contents.get(self._course_id_of[module_id], []),
            ForumMod.MOD_NAME,
            module_id,
            {'id': forum['id'], 'name': forum['name'], 'files': [file for post in posts for file in post.files]},
        )


class _ArchivedPosts:
    """
    What the database knows of a course, also if it was replaced or deleted. A file that the student removed from the
    disk still has its entry, so it does not come back.
    """

    def __init__(self, database: StateRecorder, course_id: int):
        entries = database.get_all_entries_of_course(course_id)
        entries += [pending.file for pending in database.get_pending_files() if pending.course_id == course_id]
        self._paths_on_moodle = {copied_file.path for entry in entries if (copied_file := find_copied_file(entry))}
        self._post_ids = {
            int(match[1])
            for entry in entries
            if entry.module_modname == ForumMod.MOD_NAME
            and entry.content_type == 'description'
            and (match := _ID_OF_SAVED_POST.match(entry.content_filename))
        }

    def has_post(self, post: ForumPost) -> bool:
        return post.post_id in self._post_ids

    def take_missing(self, files: list[File]) -> list[File]:
        "@return: The files that the archive lacks. It counts them as known from now on"
        missing_files = []
        for file in files:
            copied_file = find_copied_file(file)
            if copied_file is not None:
                # The address of the site can change.
                if copied_file.path in self._paths_on_moodle:
                    continue
                self._paths_on_moodle.add(copied_file.path)
            missing_files.append(file)
        return missing_files
