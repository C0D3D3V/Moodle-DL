import asyncio
import logging
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from typing import NamedTuple

from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_error
from moodle_dl.http_connections import gather_or_cancel
from moodle_dl.moodle.answer_fields import (
    MalformedAnswerError,
    get_objects,
    get_text,
    get_whole_number,
    parse_whole_number,
    select_files,
)
from moodle_dl.moodle.forum_discussion import Discussion, ForumOfDiscussion, parse_discussion
from moodle_dl.moodle.known_discussions import KnownForum
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.moodle.skipped_discussions import (
    ReachOfFault,
    SkippedDiscussions,
    can_second_try_help,
    find_reach_of_fault,
)
from moodle_dl.types import Course, File, is_off_course_page_excluded
from moodle_dl.utils import run_with_final_message

DISCUSSIONS_PER_PAGE = 10
NAME_OF_NOTE = 'known_discussions'
NAME_OF_NOTE_OF_SKIPPED = 'skipped_discussions'
# So many discussions without an answer mean that maybe the whole Moodle is in trouble.
MOST_DOUBTS_WITHOUT_A_CHECK = 10
SECONDS_BEFORE_SECOND_TRY = 1
TYPE_OF_QUESTION_FORUM = 'qanda'


class PageOfDiscussions(NamedTuple):
    # Those that no page before has listed
    new_discussions: list[Discussion]
    is_full: bool
    # Unix seconds of the clock of the server
    server_time: int | None


@dataclass(frozen=True)
class ForumPost:
    # None if Moodle sent no usable one
    post_id: int | None
    # Unix seconds. The newest one that is saved decides what the next sync asks for.
    time: int
    # Moodle sends a placeholder for a post that was deleted. Before 4.0 it can also be one that the student can not see
    # yet.
    is_placeholder: bool
    is_hidden: bool
    is_reply: bool
    is_own: bool
    has_start_time_of_discussion: bool
    # The text and the attachments, in the form that ResultBuilder expects
    files: list[dict]


class ReadDiscussion(NamedTuple):
    discussion: Discussion
    # None if Moodle did not send them
    posts: list[ForumPost] | None
    # If there are posts too, other ones of the discussion are damaged.
    error: Exception | None = None
    # The instance id, 0 if Moodle did not tell it
    forum_id: int = 0

    @property
    def visible_posts(self) -> list[ForumPost]:
        return [post for post in self.posts or [] if not post.is_placeholder]


@dataclass(frozen=True)
class ReadForum:
    forum: dict
    known: KnownForum
    server_time: int | None
    # Unix seconds. Posts from this time on are left for the next run.
    end_time: float = math.inf


class ForumMod(MoodleMod):
    MOD_NAME = 'forum'
    MOD_PLURAL_NAME = 'forums'
    MOD_MIN_VERSION = 2013051400  # 2.5
    READ_AFTER_CHANGE = 'forums'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._count_of_failures = 0
        self._skipped = SkippedDiscussions({}, self.saved_posts, self.user_id)
        # By instance id, only those whose new posts are all in the forum dict
        self._read_forums: dict[int, ReadForum] = {}

    def is_switched_on(self) -> bool:
        return self.config.get_download_forums() and self.version >= 2014111000  # 2.8

    @classmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        # TODO: Add download condition, currently forums get filtered on API Call, and are not deleted at all
        return True

    @classmethod
    def is_switched_off(cls, config: ConfigHelper, stored_file: File) -> bool:
        # The intro lies in the root, and each post in the folder of its discussion.
        is_from_post = stored_file.content_filepath != '/' and stored_file.content_type != 'forum_introfile'
        return not config.get_download_forums() and cls._is_from_this_activity(stored_file) and is_from_post

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        forums = await self.client.async_post(
            'mod_forum_get_forums_by_courses', self.get_data_for_mod_entries_endpoint(courses)
        )

        result = {}
        for forum in forums:
            course_id = forum.get('course', 0)
            forum_module_id = forum.get('cmid', 0)
            forum_files = forum.get('introfiles', [])
            self.set_props_of_files(forum_files, type='forum_introfile')

            forum_intro = forum.get('intro', '')
            if forum_intro != '':
                forum_files.append(
                    {
                        'filename': 'Forum intro',
                        'filepath': '/',
                        'description': forum_intro,
                        'type': 'description',
                    }
                )

            self.add_module(
                result,
                course_id,
                forum_module_id,
                {
                    'id': forum.get('id', 0),
                    'name': forum.get('name', 'forum'),
                    'type': forum.get('type'),
                    'files': forum_files,
                    '_cmid': forum_module_id,
                    '_course_id': course_id,
                },
            )

        wanted_forums = {}
        excluded_forum_ids = set()
        for course_id, forums_of_course in result.items():
            for module_id, forum in forums_of_course.items():
                if self._is_in_excluded_section(course_id, module_id, core_contents):
                    excluded_forum_ids.add(get_whole_number(forum, 'id'))
                else:
                    wanted_forums.setdefault(course_id, {})[module_id] = forum
        await self.add_forum_posts(wanted_forums, excluded_forum_ids, {course.id for course in courses})
        return result

    def _is_in_excluded_section(self, course_id: int, module_id: int, core_contents: dict[int, list[dict]]) -> bool:
        "MoodleService.filter_courses() would drop its posts, so they would be asked for in each sync."
        excluded_ids = self.config.get_excluded_sections(course_id)
        section_ids = [
            section.get('id', 0)
            for section in core_contents.get(course_id, [])
            for module in section.get('modules', [])
            if module.get('id', 0) == module_id
        ]
        if not section_ids:
            return is_off_course_page_excluded(excluded_ids)
        return any(section_id in excluded_ids for section_id in section_ids)

    async def add_forum_posts(
        self, forums: dict[int, dict[int, dict]], excluded_forum_ids: Collection[int], course_ids: Collection[int]
    ):
        """
        Fetches for the forums list the forum posts
        @param forums: Dictionary of all forums whose posts the student wants, indexed by courses, then module id
        @param excluded_forum_ids: The instance ids of the others
        @param course_ids: All courses that are read, also those without a forum
        """
        if not self.is_switched_on():
            return

        note = await self.remembered_answers.load_note_of_archive(NAME_OF_NOTE_OF_SKIPPED)
        self._skipped = SkippedDiscussions(note, self.saved_posts, self.user_id)
        load_function = self.load_all_discussions if self.is_full_sync else self.load_latest_discussions
        await self.run_async_load_function_on_mod_entries(
            forums, partial(self._load_unless_forum_is_refused, load_function)
        )
        forum_ids = {get_whole_number(forum, 'id') for of_course in forums.values() for forum in of_course.values()}
        await self._ask_for_skipped_discussions(course_ids, forum_ids - self._read_forums.keys(), excluded_forum_ids)
        if self._skipped.is_loaded and self._skipped.to_note() != note:
            await self.remembered_answers.save_note_of_archive(NAME_OF_NOTE_OF_SKIPPED, self._skipped.to_note())
        if self._count_of_failures > 0:
            logging.warning(
                'Forum discussions that could not be read completely in this run: %d. They are tried again in later'
                ' runs',
                self._count_of_failures,
            )

    @staticmethod
    async def _load_unless_forum_is_refused(load_function: Callable[[dict], Awaitable[None]], forum: dict) -> None:
        "@param load_function: It must not change the forum dict before the last thing that Moodle can refuse."
        try:
            await load_function(forum)
        except RequestRejectedError as err:
            if find_reach_of_fault(err) == ReachOfFault.EVERYTHING:
                raise
            logging.warning('The forum %r is left for the next run: %s', forum.get('name', ''), describe_error(err))

    async def _fetch_page_of_discussions(
        self, forum: dict, page_num: int, discussions_per_page: int = DISCUSSIONS_PER_PAGE
    ) -> tuple[dict, int | None]:
        "@return: The answer, and when the server sent it (Unix seconds of its own clock) if it says that"
        data = {'forumid': forum.get('id', 0), 'perpage': discussions_per_page, 'page': page_num}
        if self.version >= 2019052000:  # 3.7
            function = 'mod_forum_get_forum_discussions'
        else:
            function = 'mod_forum_get_forum_discussions_paginated'
        answer, server_time = await self.client.async_post_with_server_time(function, data)
        logging.debug(
            'Loaded %(mod_name)s page %(page_num)d of "%(forum_name)s"',
            {'mod_name': self.MOD_NAME, 'page_num': page_num, 'forum_name': forum.get('name', '')},
        )
        if not isinstance(answer, dict) or 'discussions' not in answer:
            raise MalformedAnswerError('The answer of Moodle has no list of discussions.')
        return answer, server_time

    async def _iterate_pages_of_discussions(
        self, forum: dict, discussions_per_page: int
    ) -> AsyncIterator[PageOfDiscussions]:
        """
        Ends after a page with nothing new. A discussion is listed again if somebody writes while the pages are read.
        Raises an exception if an answer is no list of discussions, so the pages are complete if there is none,
        apart from one case: the list also ends if as many discussions as a page has get new posts between two pages.
        """
        listed_ids = set()
        hidden_ids = set()
        page_num = 0
        while True:
            answer, server_time = await self._fetch_page_of_discussions(forum, page_num, discussions_per_page)
            discussions = {
                discussion.discussion_id: discussion
                for discussion in map(parse_discussion, get_objects(answer, 'discussions'))
            }
            if discussions.pop(0, None) is not None:
                logging.warning('The forum %r lists a discussion without a usable id', forum.get('name', ''))
            # Moodle names a discussion that the student can not see only here, so a page in between can be empty.
            warnings = answer.get('warnings')
            warnings = warnings if isinstance(warnings, list) else []
            hidden_ids_of_page = {str(warning.get('itemid')) for warning in warnings if isinstance(warning, dict)}
            new_discussions = [discussions[key] for key in discussions if key not in listed_ids]
            if not new_discussions and hidden_ids_of_page <= hidden_ids:
                return
            listed_ids.update(discussions)
            hidden_ids.update(hidden_ids_of_page)
            is_full = len(answer['discussions']) + len(warnings) >= discussions_per_page
            yield PageOfDiscussions(new_discussions, is_full, server_time)
            page_num += 1

    def _get_time_of_last_reading(self, forum: dict) -> int:
        return self.saved_posts.get_time_of_last_reading(forum.get('_cmid', 0), get_whole_number(forum, 'id'))

    async def load_all_discussions(self, forum: dict):
        "Adds the posts of all discussions to the forum dict. A broken discussion costs only itself."
        pages = [page async for page in self._iterate_pages_of_discussions(forum, discussions_per_page=100)]
        discussions = [discussion for page in pages for discussion in page.new_discussions]
        listed_ids = {discussion.discussion_id for discussion in discussions}
        server_time = pages[0].server_time if pages else None
        known = await self._load_known_forum(forum)
        for discussion in discussions:
            if discussion.discussion_id in self._skipped:
                self._skipped.update(discussion, _describe_forum(forum))
        readings = await self._read_discussions(forum, discussions)
        if not await self._note_failures(forum, readings, server_time):
            return
        unlisted_ids = known.discussions.keys() - listed_ids - self._skipped.ids
        await self._remember_discussions(forum, known, readings, unlisted_ids, server_time)

        newest_listed_time = max((discussion.time_modified for discussion in discussions), default=0)
        # The next normal sync finds missing posts only on the first pages of the list. So nothing is saved that was
        # written after the list was fetched: an older post can be missing, if its discussion was read before.
        end_time = math.inf if server_time is None else max(newest_listed_time + 1, server_time)
        count_left_out = 0
        for reading in readings:
            posts = reading.visible_posts
            # The discussion of a post with a start time can be much older, and then the next sync may not find it.
            usable_posts = [post for post in posts if post.time < end_time or post.has_start_time_of_discussion]
            count_left_out += len(posts) - len(usable_posts)
            self._add_posts(forum, usable_posts)
        if count_left_out > 0:
            logging.debug('Left out %d posts of the forum %r', count_left_out, forum.get('name', ''))
        has_placeholders = any(post.is_placeholder for reading in readings for post in reading.posts or [])
        if count_left_out > 0 or has_placeholders or self._skipped.ids:
            # Another file with the same name must not replace one that is not listed.
            self.add_unread_part(forum, lambda _file: True)
        self._read_forums[get_whole_number(forum, 'id')] = ReadForum(forum, known, server_time, end_time)

    @staticmethod
    def _add_posts(forum: dict, posts: Iterable[ForumPost]) -> None:
        forum['files'] += [file for post in posts for file in post.files]

    async def _read_discussions(self, forum: dict, discussions: list[Discussion]) -> list[ReadDiscussion]:
        "Raises the error if the fault is not only in a discussion."
        count_of_doubts = 0
        count_of_checked_doubts = 0

        async def check_list() -> None:
            nonlocal count_of_checked_doubts
            count_of_checked_doubts = count_of_doubts
            await self._fetch_page_of_discussions(forum, 0)

        async def read(discussion: Discussion) -> ReadDiscussion:
            nonlocal count_of_doubts
            reading = await self._read_discussion(discussion)
            # A damaged post is no doubt, because Moodle has sent the others. A noted discussion stays noted anyway.
            is_refused = reading.error is not None and reading.posts is None
            is_noted = discussion.discussion_id in self._skipped
            if is_refused and not is_noted and find_reach_of_fault(reading.error) == ReachOfFault.UNCLEAR:
                count_of_doubts += 1
                if count_of_doubts == MOST_DOUBTS_WITHOUT_A_CHECK:
                    await check_list()
            return reading

        total = len(discussions)
        digits = len(str(total))
        readings = await gather_or_cancel(
            *(
                run_with_final_message(
                    read,
                    discussion,
                    # Example: [ 5/16] Loaded forum discussion 123 "Good discussion"
                    f'[%{digits}d/%d] Loaded forum discussion %d "%s"',
                    number,
                    total,
                    discussion.discussion_id,
                    discussion.subject,
                )
                for number, discussion in enumerate(discussions, start=1)
            )
        )
        if count_of_doubts > count_of_checked_doubts:
            await check_list()
        return readings

    async def _read_discussion(self, discussion: Discussion) -> ReadDiscussion:
        # It has the next run as its next try.
        is_noted = discussion.discussion_id in self._skipped
        for is_last_try in (True,) if is_noted else (False, True):
            try:
                return await self._fetch_usable_posts(discussion, is_noted)
            except (RequestRejectedError, ConnectionError) as err:
                error = err
            reach = find_reach_of_fault(error)
            # A noted discussion can be in another forum by now.
            if reach == ReachOfFault.EVERYTHING or (reach == ReachOfFault.FORUM and not is_noted):
                raise error
            if is_last_try or not can_second_try_help(error):
                break
            await asyncio.sleep(SECONDS_BEFORE_SECOND_TRY)
        return ReadDiscussion(discussion, None, error)

    async def _fetch_usable_posts(self, discussion: Discussion, is_noted: bool) -> ReadDiscussion:
        "A damaged post costs only itself. Raises MalformedAnswerError if nothing is left."
        answer = await self._fetch_answer_with_posts(discussion, is_noted)
        if not isinstance(answer, dict) or 'posts' not in answer:
            raise MalformedAnswerError('The answer of Moodle has no posts.')
        posts = []
        error = None
        for item in get_objects(answer, 'posts'):
            try:
                post = self._parse_post(item, discussion)
                posts.append(replace(post, files=self._select_files_of_post(post)))
            except MalformedAnswerError as err:
                error = err
            except Exception as err:
                # The post can have any form.
                error = MalformedAnswerError(f'A post in the answer of Moodle is damaged: {describe_error(err)}')
        if error is not None and not posts:
            raise error
        return ReadDiscussion(discussion, posts, error, get_whole_number(answer, 'forumid'))

    @staticmethod
    def _select_files_of_post(post: ForumPost) -> list[dict]:
        "Raises MalformedAnswerError for a damaged post, because it would stop the whole sync later."
        if post.post_id is None:
            raise MalformedAnswerError('A post in the answer of Moodle has no id.')
        text, *attachments = post.files
        get_text(text, 'fileurl')
        get_text(text, 'description')
        selected_attachments = select_files({'attachments': attachments}, 'attachments')
        if not all(file.get('filename') and file.get('fileurl') for file in selected_attachments):
            raise MalformedAnswerError('An attachment in the answer of Moodle has no name or no address.')
        if text['timemodified'] is None:
            raise MalformedAnswerError('A time in the answer of Moodle is no usable number.')
        return [text, *({**file, 'type': 'forum_file'} for file in selected_attachments)]

    async def load_latest_discussions(self, forum: dict):
        "Adds the posts of new and changed discussions to the forum dict, and those that the archive lacks"
        known = await self._load_known_forum(forum)
        discussions, unlisted_ids, server_time = await self._find_discussions_to_read(forum, known)
        readings = await self._read_discussions(forum, discussions)
        if not await self._note_failures(forum, readings, server_time):
            return
        await self._remember_discussions(forum, known, readings, unlisted_ids, server_time)

        time_of_last_reading = self._get_time_of_last_reading(forum)
        for reading in readings:
            # Of an old discussion only what is missing: a saved post can have another name on Moodle by now.
            is_newer = reading.discussion.time_modified > time_of_last_reading
            self._add_posts(forum, reading.visible_posts if is_newer else self._select_missing_posts(reading))
        self._read_forums[get_whole_number(forum, 'id')] = ReadForum(forum, known, server_time)

    def _select_missing_posts(self, reading: ReadDiscussion) -> list[ForumPost]:
        return [post for post in reading.visible_posts if not self.saved_posts.has_all([post.post_id])]

    async def _find_discussions_to_read(
        self, forum: dict, known: KnownForum
    ) -> tuple[list[Discussion], set[int], int | None]:
        """
        Finds the discussions that are newer than the last saved post, or of which the archive lacks a post. Reads the
        list until another one was listed at this place before. All below it was listed then too. It reads on only for
        discussions that wait for hidden answers, and an error there ends only this search.
        Skipped discussions are asked for later, so they are not returned, and they do not end the list.
        @return: The discussions, the ids of waiting ones that Moodle does not list any more, and the time of the server
            in Unix seconds
        """
        time_of_last_reading = self._get_time_of_last_reading(forum)
        discussions = []
        server_time = None
        is_end = False
        waiting_ids = known.get_waiting_ids(self.saved_posts) - self._skipped.ids
        ids_to_find = set(waiting_ids)
        try:
            async for page in self._iterate_pages_of_discussions(forum, DISCUSSIONS_PER_PAGE):
                server_time = page.server_time
                is_below_end = is_end
                for discussion in page.new_discussions:
                    if discussion.discussion_id in self._skipped:
                        self._skipped.update(discussion, _describe_forum(forum))
                        continue
                    ids_to_find.discard(discussion.discussion_id)
                    if discussion.discussion_id in waiting_ids or (
                        not is_below_end and self._has_news(forum, discussion, known)
                    ):
                        discussions.append(discussion)
                    is_newer = discussion.time_modified > time_of_last_reading
                    if (
                        not (is_newer or discussion.is_kept_on_top or self._lacks_posts(forum, discussion, known))
                        and discussion.place_in_list <= time_of_last_reading
                    ):
                        is_end = True
                if not page.is_full or (is_end and not ids_to_find):
                    break
        except (RequestRejectedError, ConnectionError) as err:
            if not is_end or find_reach_of_fault(err) == ReachOfFault.EVERYTHING:
                raise
            logging.warning(
                'The search for answers that were hidden in the forum %r ended early: %s',
                forum.get('name', ''),
                describe_error(err),
            )
            ids_to_find.clear()
        return discussions, ids_to_find, server_time

    def _has_news(self, forum: dict, discussion: Discussion, known: KnownForum) -> bool:
        if self._lacks_posts(forum, discussion, known):
            return True
        # Otherwise each question would be read in each sync, if its hidden answer is newer than all saved posts.
        needs_own_answer = known.needs_own_answer(discussion.discussion_id)
        time_of_news = discussion.time_of_edit if needs_own_answer else discussion.time_modified
        return time_of_news > self._get_time_of_last_reading(forum)

    def _lacks_posts(self, forum: dict, discussion: Discussion, known: KnownForum) -> bool:
        known_discussion = known.discussions.get(discussion.discussion_id)
        if known_discussion is not None:
            is_included = discussion.time_of_last_post <= known_discussion.includes_posts_until
            return not (is_included and self.saved_posts.has_all(known_discussion.post_ids))
        # Its place, because a student sees a scheduled discussion later than it was written
        return discussion.place_in_list > self.saved_posts.get_known_time_of_discussion(
            forum.get('_cmid', 0), get_whole_number(forum, 'id'), discussion.discussion_id
        )

    async def _load_known_forum(self, forum: dict) -> KnownForum:
        note = await self.remembered_answers.load_note(forum.get('_cmid', 0), NAME_OF_NOTE)
        return KnownForum(note, is_question_forum=forum.get('type') == TYPE_OF_QUESTION_FORUM)

    async def _note_failures(self, forum: dict, readings: Iterable[ReadDiscussion], server_time: int | None) -> bool:
        """
        Call it before the posts are handed on, because a saved newer post hides a skipped discussion.
        @return: False if a failure could not be stored. Then no post of the forum may be saved in this run.
        """
        for reading in readings:
            self._note_reading(reading, _describe_forum(forum), server_time)
        if all(reading.error is None for reading in readings) or (
            self._skipped.is_loaded
            and await self.remembered_answers.save_note_of_archive(NAME_OF_NOTE_OF_SKIPPED, self._skipped.to_note())
        ):
            return True
        logging.warning(
            'The forum %r is left for the next run, because its skipped discussions can not be noted',
            forum.get('name', ''),
        )
        return False

    def _note_reading(self, reading: ReadDiscussion, forum: ForumOfDiscussion, server_time: int | None) -> None:
        discussion, error = reading.discussion, reading.error
        names = (discussion.subject, forum.name)
        if error is None:
            if discussion.discussion_id in self._skipped:
                post_ids = [post.post_id for post in reading.visible_posts]
                self._skipped.add_success(discussion, post_ids, server_time)
                if not post_ids:
                    logging.info(
                        'Moodle shows no post of the skipped discussion %r in the forum %r to you at the moment. It is'
                        ' asked for again once a day',
                        *names,
                    )
            return
        if self._skipped.forget_if_gone(discussion.discussion_id, error):
            logging.info('The skipped discussion %r in the forum %r does not exist on Moodle any more', *names)
            return
        self._skipped.add_failure(discussion, forum, server_time)
        self._count_of_failures += 1
        if reading.posts is not None:
            state = f'incomplete, because a part of it is damaged: {describe_error(error)}'
        elif find_reach_of_fault(error) == ReachOfFault.FORUM:
            state = 'skipped, because you can not open its forum at the moment'
        else:
            state = f'skipped, because Moodle does not send it: {describe_error(error)}'
        logging.warning('The discussion %r in the forum %r is %s. It is tried again in later runs', *names, state)

    async def _ask_for_skipped_discussions(
        self, course_ids: Collection[int], left_forum_ids: Collection[int], excluded_forum_ids: Collection[int]
    ) -> None:
        """
        Those that no forum has read in this run. Call it after all forums are read, because a teacher can have moved
        them.
        @param left_forum_ids: Forums that are left for the next run
        """
        server_time = next(
            (read.server_time for read in self._read_forums.values() if read.server_time is not None), None
        )
        discussions = self._skipped.find_due(server_time, course_ids, self._read_forums, left_forum_ids)
        for reading in await gather_or_cancel(*map(self._read_discussion, discussions)):
            old_forum = self._skipped.get_forum(reading.discussion.discussion_id)
            # Moodle before 3.7 does not name the forum.
            target = self._read_forums.get(reading.forum_id or old_forum.forum_id)
            missing_posts = self._select_missing_posts(reading)
            if missing_posts and target is None:
                # It can be excluded, hidden or refused, so no other forum may get the posts.
                self._skipped.add_failure(reading.discussion, old_forum, server_time)
                logging.debug(
                    'The posts of the skipped discussion %r wait, because its forum is not read in this run',
                    reading.discussion.subject,
                )
                if not (reading.forum_id or self.is_full_sync or old_forum.forum_id in excluded_forum_ids):
                    logging.warning(
                        'The discussion %r was in the forum %r, which is not read any more, and Moodle does not tell'
                        ' where it is now. If it is in another forum that you download, run a full sync'
                        ' (`--full-sync`) to get its posts',
                        reading.discussion.subject,
                        old_forum.name,
                    )
                continue
            self._note_reading(reading, old_forum, server_time)
            if target is None:
                continue
            self._add_posts(
                target.forum,
                [post for post in missing_posts if post.time < target.end_time or post.has_start_time_of_discussion],
            )
            if reading.error is None and reading.visible_posts:
                self._remember_discussion(target.known, reading, server_time)
                await self._save_known_forum(target.forum, target.known)

    async def _remember_discussions(
        self,
        forum: dict,
        known: KnownForum,
        readings: Iterable[ReadDiscussion],
        unlisted_ids: Iterable[int],
        server_time: int | None,
    ) -> None:
        """
        Without it, a discussion whose last post the student can not see would be read in each sync. Also forgets
        discussions that are not listed any more, or that were not found for too long.
        """
        # The skipped ones have a note of their own.
        waiting_ids = known.get_waiting_ids(self.saved_posts) - self._skipped.ids
        for reading in readings:
            waiting_ids.discard(reading.discussion.discussion_id)
            if reading.error is None:
                self._remember_discussion(known, reading, server_time)
        known.forget_lost(unlisted_ids, waiting_ids, server_time)
        await self._save_known_forum(forum, known)

    async def _save_known_forum(self, forum: dict, known: KnownForum) -> None:
        if known.must_be_saved:
            await self.remembered_answers.save_note(forum.get('_cmid', 0), NAME_OF_NOTE, known.to_note())

    def _remember_discussion(self, known: KnownForum, reading: ReadDiscussion, server_time: int | None) -> None:
        discussion, posts, visible_posts = reading.discussion, reading.posts, reading.visible_posts
        times = [post.time for post in visible_posts if not post.has_start_time_of_discussion]
        known.remember(
            discussion.discussion_id,
            includes_posts_until=max([discussion.time_of_last_post, *times]),
            post_ids=[post.post_id for post in visible_posts],
            has_hidden_answers=self._has_hidden_answers(discussion, posts),
            time_of_own_answer=min((post.time for post in posts if post.is_own and post.time > 0), default=None),
            server_time=server_time,
        )

    @staticmethod
    def _has_hidden_answers(discussion: Discussion, posts: list[ForumPost]) -> bool:
        # Since 4.0 only the number of replies tells that there are hidden ones. It does not include replies that
        # were written after Moodle sent the list.
        count_of_seen_replies = sum(
            post.is_reply and not post.is_hidden and post.time <= discussion.place_in_list for post in posts
        )
        return discussion.reply_count > count_of_seen_replies or any(post.is_hidden for post in posts)

    async def _fetch_answer_with_posts(self, discussion: Discussion, is_noted: bool) -> dict:
        data = {
            'discussionid': discussion.discussion_id,
            'sortby': 'modified',
            'sortdirection': 'ASC',
        }
        if self.version >= 2019052000:  # 3.7
            function = 'mod_forum_get_discussion_posts'
        else:
            function = 'mod_forum_get_forum_discussion_posts'
        return await self.client.async_post(function, data, most_tries_without_answer=1 if is_noted else None)

    def _parse_post(self, post: dict, discussion: Discussion) -> ForumPost:
        "It can raise any exception if the post is damaged."
        post_message = post.get('message', '') or ''

        post_files = post.get('attachments') or []
        if self.version >= 2019052000:  # 3.7
            post_parent = post.get('parentid', 0)
            post_user_fullname = (post.get('author') or {}).get('fullname') or 'Unknown'
            post_author_id = get_whole_number(post.get('author') or {}, 'id')
            post_time = parse_whole_number(post.get('timecreated') or 0)
            for post_file in post_files:
                # This function names the address url, not fileurl, and it can lack /webservice/.
                post_file['fileurl'] = post_file.get('url', '')
                if post_file['fileurl'].find('/webservice/') < 0:
                    post_file['fileurl'] = post_file['fileurl'].replace(
                        '/pluginfile.php/', '/webservice/pluginfile.php/'
                    )
        else:
            post_parent = post.get('parent', 0)
            post_user_fullname = post.get('userfullname', '') or 'Unknown'
            post_author_id = get_whole_number(post, 'userid')
            post_time = parse_whole_number(post.get('modified') or 0)

            # Also add legacy inline files from messageinlinefiles attribute
            self.add_legacy_inline_files(post.get('messageinlinefiles') or [], post_files)

        post_filename = self.naming.to_valid_name(f"[{post.get('id', 0)}] " + post_user_fullname, is_file=False)
        if post_parent is not None and post_parent != 0:
            post_filename = self.naming.to_valid_name(
                post_filename + ' response to [' + str(post_parent) + ']', is_file=False
            )

        # Only a damaged note or list has no time.
        beginning_of_path = (
            datetime.utcfromtimestamp(discussion.created).strftime('%y-%m-%d')
            if discussion.created != 0
            else f'Discussion {discussion.discussion_id}'
        )
        post_path = self.naming.to_valid_name(f'{beginning_of_path} {discussion.subject}'.strip(), is_file=False)

        post_url = (post.get('urls') or {}).get('view') or ''
        if self.version < 2019052000:  # 3.7
            # It does not send the address, but SavedPosts finds the discussion of a post by it.
            site = self.client.moodle_url.url_for_links
            post_url = f"{site}mod/forum/discuss.php?d={discussion.discussion_id}#p{post.get('id', 0)}"

        post_text = {
            'filename': post_filename,
            'filepath': post_path,
            'fileurl': post_url,
            'timemodified': post_time,
            'description': post_message,
            'type': 'description',
        }

        self.set_props_of_files(post_files, type='forum_file')
        self.set_base_file_path_of_files(post_files, post_path)

        # A placeholder has no time. Before 3.7, hidden posts are left out, and deleted ones have a time and a mark.
        is_placeholder = post_time == 0 or bool(post.get('deleted'))
        return ForumPost(
            parse_whole_number(post.get('id')),
            post_time or 0,
            is_placeholder,
            is_hidden=is_placeholder and not (post.get('isdeleted') or post.get('deleted')),
            is_reply=bool(post_parent),
            is_own=post_author_id == self.user_id,
            has_start_time_of_discussion=post_time == discussion.start_time,
            files=[post_text, *post_files],
        )

    def add_legacy_inline_files(self, inline_files: list, post_files: list):
        for inline_file in inline_files:
            new_inline_file = True
            for attachment in post_files:
                address_of_inline_copy = attachment.get('fileurl', '').replace(
                    '/mod_forum/attachment/', '/mod_forum/post/', 1
                )
                if address_of_inline_copy == inline_file.get('fileurl', ''):
                    if (
                        attachment.get('filesize', 0) == inline_file.get('filesize', 0)
                        # we assume that inline attachments can have different timestamps than the actual
                        # attachment. However, they are still the same file.
                        and attachment.get('filename', '') == inline_file.get('filename', '')
                    ):
                        new_inline_file = False
                        break
            if new_inline_file:
                post_files.append(inline_file)


def _describe_forum(forum: dict) -> ForumOfDiscussion:
    return ForumOfDiscussion(forum.get('_course_id', 0), get_whole_number(forum, 'id'), forum.get('name', ''))
