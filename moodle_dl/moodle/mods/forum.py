import asyncio
import logging
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from typing import NamedTuple

from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_error
from moodle_dl.moodle.answer_fields import MalformedAnswerError, get_number, get_objects, get_text, select_files
from moodle_dl.moodle.hidden_answers import HiddenAnswers
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.types import Course, File, is_off_course_page_excluded
from moodle_dl.utils import run_with_final_message

DISCUSSIONS_PER_PAGE = 10
NAME_OF_NOTE = 'known_discussions'
NAME_OF_NOTE_ABOUT_HIDDEN_ANSWERS = 'hidden_answers'
TYPE_OF_QUESTION_FORUM = 'qanda'


@dataclass(frozen=True)
class Discussion:
    discussion_id: int
    subject: str
    # Unix seconds
    created: int
    # The time of its newest post, also of one that the student can not see, like a private reply to somebody else
    time_of_last_post: int = 0
    # That, or a later edit of its first post
    time_modified: int = 0
    # The last change of its first post
    time_of_edit: int = 0
    # Since 3.7 its posts have at least this time. Teachers see them before.
    start_time: int = 0
    # Moodle lists pinned and starred discussions first.
    is_kept_on_top: bool = False
    # Also those that Moodle hides, but no private ones to somebody else
    reply_count: int = 0

    @property
    def place_in_list(self) -> int:
        "Unix seconds. Moodle lists the latest first, apart from those that are kept on top."
        return max(self.time_of_last_post, self.start_time)


class PageOfDiscussions(NamedTuple):
    # Those that no page before has listed
    new_discussions: list[Discussion]
    is_full: bool
    # Unix seconds of the clock of the server
    server_time: int | None


@dataclass(frozen=True)
class KnownDiscussion:
    "What is known about a discussion since its posts were read. It is stored as a note, see to_note()."

    # Unix seconds. Newer posts were not there yet.
    includes_posts_until: int
    # Those that the student can see. A preview reads them, but does not save them.
    post_ids: list[int]

    @classmethod
    def from_posts(cls, discussion: Discussion, posts: 'list[ForumPost]') -> 'KnownDiscussion':
        visible_posts = [post for post in posts if not post.is_placeholder]
        times = [post.time for post in visible_posts if not post.has_start_time_of_discussion]
        return cls(max([discussion.time_of_last_post, *times]), [post.post_id for post in visible_posts])

    @classmethod
    def from_note(cls, note: list) -> 'KnownDiscussion':
        "Raises TypeError, ValueError or OverflowError if the note is damaged."
        includes_posts_until, post_ids = note
        return cls(int(includes_posts_until), [int(post_id) for post_id in post_ids])

    def to_note(self) -> list:
        return [self.includes_posts_until, self.post_ids]


@dataclass(frozen=True)
class ForumPost:
    post_id: int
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


def _get_int(item: dict, key: str) -> int:
    "@return: 0 for everything that is no usable number"
    value = item.get(key)
    if isinstance(value, str) and value.isdecimal() and len(value) < 19:
        return int(value)
    return int(value) if isinstance(value, (int, float)) and abs(value) < 2**63 else 0


def _parse_discussion(item: dict) -> Discussion:
    subject = item.get('subject')
    time_of_last_post = _get_int(item, 'timemodified')
    return Discussion(
        discussion_id=_get_int(item, 'discussion'),
        subject=subject if isinstance(subject, str) else '',
        created=_get_int(item, 'created'),
        time_of_last_post=time_of_last_post,
        time_modified=max(time_of_last_post, _get_int(item, 'modified')),
        time_of_edit=_get_int(item, 'modified'),
        start_time=_get_int(item, 'timestart'),
        is_kept_on_top=bool(item.get('pinned')) or bool(item.get('starred')),
        reply_count=_get_int(item, 'numreplies'),
    )


def _parse_note(note: dict) -> dict[int, KnownDiscussion]:
    known_discussions = {}
    for discussion_id, note_of_discussion in note.items():
        try:
            known_discussions[int(discussion_id)] = KnownDiscussion.from_note(note_of_discussion)
        except (TypeError, ValueError, OverflowError):
            logging.debug('Ignored a damaged note about the discussion %r', discussion_id)
    return known_discussions


class ForumMod(MoodleMod):
    MOD_NAME = 'forum'
    MOD_PLURAL_NAME = 'forums'
    MOD_MIN_VERSION = 2013051400  # 2.5
    READ_AFTER_CHANGE = 'forums'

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
                },
            )

        await self.add_forum_posts(
            {
                course_id: {
                    module_id: forum
                    for module_id, forum in forums_of_course.items()
                    if not self._is_in_excluded_section(course_id, module_id, core_contents)
                }
                for course_id, forums_of_course in result.items()
            }
        )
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

    async def add_forum_posts(self, forums: dict[int, dict[int, dict]]):
        """
        Fetches for the forums list the forum posts
        @param forums: Dictionary of all forums, indexed by courses, then module id
        """
        if not self.is_switched_on():
            return

        load_function = self.load_all_discussions if self.is_full_sync else self.load_latest_discussions
        await self.run_async_load_function_on_mod_entries(forums, load_function)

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
            if not isinstance(answer, dict) or 'discussions' not in answer:
                raise MalformedAnswerError('The answer of Moodle has no list of discussions.')
            discussions = {
                discussion.discussion_id: discussion
                for discussion in map(_parse_discussion, get_objects(answer, 'discussions'))
            }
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
        return self.saved_posts.get_time_of_last_reading(forum.get('_cmid', 0), _get_int(forum, 'id'))

    async def load_all_discussions(self, forum: dict):
        "Adds the posts of all discussions to the forum dict. An old discussion that is broken costs only itself."
        time_of_last_reading = self._get_time_of_last_reading(forum)
        pages = [page async for page in self._iterate_pages_of_discussions(forum, discussions_per_page=100)]
        discussions = [discussion for page in pages for discussion in page.new_discussions]
        server_time = pages[0].server_time if pages else None
        posts_of_discussions = await self._load_posts(discussions, partial(self._fetch_posts_unless_broken, forum))
        await self._remember_discussions(forum, posts_of_discussions)
        hidden_answers = HiddenAnswers({}, self._is_question_forum(forum))
        await self._remember_hidden_answers(forum, hidden_answers, posts_of_discussions, server_time)
        posts = [post for _, posts in posts_of_discussions for post in posts or []]
        times_of_skipped_discussions = [
            discussion.time_modified for discussion, posts in posts_of_discussions if posts is None
        ]

        times_with_new_posts = [time for time in times_of_skipped_discussions if time > time_of_last_reading]
        newest_listed_time = max((discussion.time_modified for discussion in discussions), default=0)
        # The next normal sync finds missing posts only on the first pages of the list. So nothing is saved that is as
        # new as a skipped discussion with new posts, or that was written after the list was fetched: an older post can
        # be missing, if its discussion was read before.
        time_of_list = math.inf if server_time is None else max(newest_listed_time + 1, server_time)
        end_time = min([time_of_list, *times_with_new_posts])
        # The discussion of a post with a start time can be much older, and then the next sync may not find it.
        listed_posts = [
            post
            for post in posts
            if not post.is_placeholder and (post.time < end_time or post.has_start_time_of_discussion)
        ]
        count_left_out = sum(not post.is_placeholder for post in posts) - len(listed_posts)
        if count_left_out > 0:
            logging.debug('Left out %d posts of the forum %r', count_left_out, forum.get('name', ''))
        if len(listed_posts) < len(posts) or times_of_skipped_discussions:
            # Another file with the same name must not replace one that is not listed.
            self.add_unread_part(forum, lambda _file: True)
        if times_with_new_posts:
            logging.warning(
                'The newest posts of the forum %r are left for the next run, because a discussion with new posts was'
                ' skipped',
                forum.get('name', ''),
            )
        forum['files'] += [file for post in listed_posts for file in post.files]

    async def _fetch_posts_unless_broken(self, forum: dict, discussion: Discussion) -> list[ForumPost] | None:
        "@return: None if only this discussion can not be read"
        error = None
        for _attempt in range(2):
            try:
                posts = await self.fetch_posts(discussion)
                return [replace(post, files=self._select_files_of_post(post)) for post in posts]
            except Exception as err:
                # The answer can have any form.
                error = err
            # If this fails too, Moodle is in trouble. Then the run ends like any other.
            await self._fetch_page_of_discussions(forum, 0)
        logging.warning(
            'The discussion %r in the forum %r is skipped, because Moodle does not send it: %s. %s tries it again',
            discussion.subject,
            forum.get('name', ''),
            describe_error(error),
            'The next full sync' if self.is_full_sync else 'The next sync',
        )
        return None

    @staticmethod
    def _select_files_of_post(post: ForumPost) -> list[dict]:
        "Raises MalformedAnswerError for a damaged post, because it would stop the whole sync later."
        if not isinstance(post.post_id, int):
            raise MalformedAnswerError('A post in the answer of Moodle has no id.')
        text, *attachments = post.files
        get_text(text, 'fileurl')
        get_text(text, 'description')
        selected_attachments = select_files({'attachments': attachments}, 'attachments')
        if not all(file.get('filename') and file.get('fileurl') for file in selected_attachments):
            raise MalformedAnswerError('An attachment in the answer of Moodle has no name or no address.')
        # Not true for NaN either
        if not all(
            abs(get_number(file, key) or 0) < 2**63
            for file in [text, *selected_attachments]
            for key in ('timemodified', 'filesize')
        ):
            raise MalformedAnswerError('A time or size in the answer of Moodle is no usable number.')
        return [text, *({**file, 'type': 'forum_file'} for file in selected_attachments)]

    async def load_latest_discussions(self, forum: dict):
        "Adds the posts of new and changed discussions to the forum dict, and those that the archive lacks"
        module_id = forum.get('_cmid', 0)
        known_discussions = _parse_note(await self.remembered_answers.load_note(module_id, NAME_OF_NOTE))
        hidden_answers = HiddenAnswers(
            await self.remembered_answers.load_note(module_id, NAME_OF_NOTE_ABOUT_HIDDEN_ANSWERS),
            self._is_question_forum(forum),
        )
        hidden_answers.forget_saved(
            lambda discussion_id: (
                discussion_id in known_discussions
                and self.saved_posts.has_all(known_discussions[discussion_id].post_ids)
            )
        )
        try:
            newest_discussions, other_discussions, server_time = await self._find_discussions_to_read(
                forum, known_discussions, hidden_answers
            )
        except MalformedAnswerError as err:
            logging.warning('The forum %r is left for the next sync: %s', forum.get('name', ''), describe_error(err))
            return

        posts_of_newest = await self._load_posts(newest_discussions, self.fetch_posts)
        # The next sync finds them again, so a broken one does not have to end this run.
        posts_of_others = await self._load_posts(other_discussions, partial(self._fetch_posts_unless_broken, forum))
        await self._remember_discussions(forum, posts_of_newest + posts_of_others, known_discussions)
        await self._remember_hidden_answers(forum, hidden_answers, posts_of_newest + posts_of_others, server_time)

        time_of_last_reading = self._get_time_of_last_reading(forum)
        for discussion, posts in posts_of_newest + posts_of_others:
            # Of an old discussion only what is missing: a saved post can have another name on Moodle by now.
            is_newer = discussion.time_modified > time_of_last_reading
            forum['files'] += [
                file
                for post in posts or []
                if not post.is_placeholder and (is_newer or not self.saved_posts.has_all([post.post_id]))
                for file in post.files
            ]

    async def _find_discussions_to_read(
        self, forum: dict, known_discussions: dict[int, KnownDiscussion], hidden_answers: HiddenAnswers
    ) -> tuple[list[Discussion], list[Discussion], int | None]:
        """
        Finds the discussions that are newer than the last saved post, or of which the archive lacks a post. Reads the
        list until another one was listed at this place before. All below it was listed then too. Only for answers that
        were hidden it reads on.
        @return: Those at the top, before the first old one, all others, and the time of the server in Unix seconds
        """
        time_of_last_reading = self._get_time_of_last_reading(forum)
        newest, others = [], []
        server_time = None
        is_at_top = True
        is_end = False
        ids_to_read = hidden_answers.get_discussions_to_read()
        async for page in self._iterate_pages_of_discussions(forum, DISCUSSIONS_PER_PAGE):
            server_time = page.server_time
            is_below_end = is_end
            for discussion in page.new_discussions:
                can_have_unseen_answers = discussion.discussion_id in ids_to_read or (
                    hidden_answers.is_first_search and discussion.reply_count > 0
                )
                ids_to_read.discard(discussion.discussion_id)
                is_newer = discussion.time_modified > time_of_last_reading
                is_at_top = is_at_top and is_newer
                lacks_posts = self._lacks_posts(forum, discussion, known_discussions)
                has_only_hidden_news = (
                    hidden_answers.need_own_answer(discussion.discussion_id)
                    and discussion.time_of_edit <= time_of_last_reading
                    and not lacks_posts
                )
                has_news = not is_below_end and (lacks_posts or (is_newer and not has_only_hidden_news))
                if has_news or can_have_unseen_answers:
                    (newest if is_at_top else others).append(discussion)
                if (
                    not (is_newer or lacks_posts or discussion.is_kept_on_top)
                    and discussion.place_in_list <= time_of_last_reading
                ):
                    is_end = True
            if not page.is_full or (is_end and not ids_to_read and not hidden_answers.is_first_search):
                break
        # Moodle does not list them any more.
        hidden_answers.forget(ids_to_read)
        return newest, others, server_time

    def _lacks_posts(
        self, forum: dict, discussion: Discussion, known_discussions: Mapping[int, KnownDiscussion]
    ) -> bool:
        known = known_discussions.get(discussion.discussion_id)
        if known is not None:
            is_included = discussion.time_of_last_post <= known.includes_posts_until
            return not (is_included and self.saved_posts.has_all(known.post_ids))
        # Its place, because a student sees a scheduled discussion later than it was written
        return discussion.place_in_list > self.saved_posts.get_known_time_of_discussion(
            forum.get('_cmid', 0), _get_int(forum, 'id'), discussion.discussion_id
        )

    async def _load_posts(
        self,
        discussions: list[Discussion],
        fetch: Callable[[Discussion], Awaitable[list[ForumPost] | None]],
    ) -> list[tuple[Discussion, list[ForumPost] | None]]:
        "@return: Each discussion with what fetch() returned for it"
        total = len(discussions)
        digits = len(str(total))
        posts = await asyncio.gather(
            *(
                run_with_final_message(
                    fetch,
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
        return list(zip(discussions, posts, strict=True))

    async def _remember_discussions(
        self,
        forum: dict,
        posts_of_discussions: Iterable[tuple[Discussion, list[ForumPost] | None]],
        known_discussions: Mapping[int, KnownDiscussion] | None = None,
    ) -> None:
        "Without it, a discussion whose last post the student can not see would be read in each sync."
        discussions = dict(known_discussions or {})
        for discussion, posts in posts_of_discussions:
            if posts is not None:
                discussions[discussion.discussion_id] = KnownDiscussion.from_posts(discussion, posts)
        if discussions != known_discussions:
            note = {discussion_id: known.to_note() for discussion_id, known in discussions.items()}
            await self.remembered_answers.save_note(forum.get('_cmid', 0), NAME_OF_NOTE, note)

    @staticmethod
    def _is_question_forum(forum: dict) -> bool:
        return forum.get('type') == TYPE_OF_QUESTION_FORUM

    async def _remember_hidden_answers(
        self,
        forum: dict,
        hidden_answers: HiddenAnswers,
        posts_of_discussions: Iterable[tuple[Discussion, list[ForumPost] | None]],
        server_time: int | None,
    ) -> None:
        discussions_to_read = hidden_answers.get_discussions_to_read()
        for discussion, posts in posts_of_discussions:
            if posts is None or not (
                hidden_answers.is_question_forum or discussion.discussion_id in discussions_to_read
            ):
                continue
            # Since 4.0 only the number of replies tells that there are hidden ones. It does not include replies that
            # were written after Moodle sent the list.
            count_of_seen_replies = sum(
                post.is_reply and not post.is_hidden and post.time <= discussion.place_in_list for post in posts
            )
            hidden_answers.update(
                discussion.discussion_id,
                has_hidden_answers=discussion.reply_count > count_of_seen_replies
                or any(post.is_hidden for post in posts),
                time_of_own_answer=min((post.time for post in posts if post.is_own and post.time > 0), default=None),
                is_saved=self.saved_posts.has_all([post.post_id for post in posts if not post.is_placeholder]),
                server_time=server_time,
            )
        if hidden_answers.is_changed:
            await self.remembered_answers.save_note(
                forum.get('_cmid', 0), NAME_OF_NOTE_ABOUT_HIDDEN_ANSWERS, hidden_answers.to_note()
            )

    async def fetch_posts(self, discussion: Discussion) -> list[ForumPost]:
        result = []

        data = {
            'discussionid': discussion.discussion_id,
            'sortby': 'modified',
            'sortdirection': 'ASC',
        }
        if self.version >= 2019052000:  # 3.7
            posts = (await self.client.async_post('mod_forum_get_discussion_posts', data)).get('posts', [])
        else:
            posts = (await self.client.async_post('mod_forum_get_forum_discussion_posts', data)).get('posts', [])

        for post in posts:
            post_message = post.get('message', '') or ''

            post_files = post.get('attachments') or []
            if self.version >= 2019052000:  # 3.7
                post_parent = post.get('parentid', 0)
                post_user_fullname = (post.get('author') or {}).get('fullname') or 'Unknown'
                post_author_id = _get_int(post.get('author') or {}, 'id')
                post_modified = post.get('timecreated') or 0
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
                post_author_id = _get_int(post, 'userid')
                post_modified = post.get('modified') or 0

                # Also add legacy inline files from messageinlinefiles attribute
                self.add_legacy_inline_files(post.get('messageinlinefiles') or [], post_files)

            post_filename = self.naming.to_valid_name(f"[{post.get('id', 0)}] " + post_user_fullname, is_file=False)
            if post_parent is not None and post_parent != 0:
                post_filename = self.naming.to_valid_name(
                    post_filename + ' response to [' + str(post_parent) + ']', is_file=False
                )

            post_path = self.naming.to_valid_name(
                datetime.utcfromtimestamp(discussion.created).strftime('%y-%m-%d') + ' ' + discussion.subject,
                is_file=False,
            )

            post_url = (post.get('urls') or {}).get('view') or ''
            if self.version < 2019052000:  # 3.7
                # It does not send the address, but SavedPosts finds the discussion of a post by it.
                site = self.client.moodle_url.url_for_links
                post_url = f"{site}mod/forum/discuss.php?d={discussion.discussion_id}#p{post.get('id', 0)}"

            post_text = {
                'filename': post_filename,
                'filepath': post_path,
                'fileurl': post_url,
                'timemodified': post_modified,
                'description': post_message,
                'type': 'description',
            }

            self.set_props_of_files(post_files, type='forum_file')
            self.set_base_file_path_of_files(post_files, post_path)

            # A placeholder has no time. Before 3.7, hidden posts are left out, and deleted ones have a time and a mark.
            is_placeholder = post_modified == 0 or bool(post.get('deleted'))
            post_time = _get_int(post_text, 'timemodified')
            has_start_time = post_time == discussion.start_time
            result.append(
                ForumPost(
                    post.get('id', 0),
                    post_time,
                    is_placeholder,
                    is_hidden=is_placeholder and not (post.get('isdeleted') or post.get('deleted')),
                    is_reply=bool(post_parent),
                    is_own=post_author_id == self.user_id,
                    has_start_time_of_discussion=has_start_time,
                    files=[post_text, *post_files],
                )
            )

        return result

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
