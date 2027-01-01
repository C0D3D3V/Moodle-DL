"What the list of a forum says about one discussion, and which forum it is"

from dataclasses import dataclass
from typing import NamedTuple

from moodle_dl.moodle.answer_fields import get_whole_number


class ForumOfDiscussion(NamedTuple):
    course_id: int
    # The instance id
    forum_id: int
    name: str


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


def parse_discussion(item: dict) -> Discussion:
    subject = item.get('subject')
    time_of_last_post = get_whole_number(item, 'timemodified')
    return Discussion(
        discussion_id=get_whole_number(item, 'discussion'),
        subject=subject if isinstance(subject, str) else '',
        created=get_whole_number(item, 'created'),
        time_of_last_post=time_of_last_post,
        time_modified=max(time_of_last_post, get_whole_number(item, 'modified')),
        time_of_edit=get_whole_number(item, 'modified'),
        start_time=get_whole_number(item, 'timestart'),
        is_kept_on_top=bool(item.get('pinned')) or bool(item.get('starred')),
        reply_count=get_whole_number(item, 'numreplies'),
    )
