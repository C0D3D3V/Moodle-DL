"""A forum on the fake Moodle site, for tests of files that Moodle lists only once."""

import json
import time

from tests.conftest import changed_files
from tests.fake_moodle import section

PDF = b'%PDF-1.4 notes\n'
CREATED = 1_700_000_000
KILL = """
import os, signal
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.task import Task
def kill(*_, **__): os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
"""


class Forum:
    "One post with an attachment and a picture per discussion, and the replies that a test adds"

    def __init__(self, site, posts):
        self.site = site
        self.subjects = {number: f'Task {number}' for number in range(1, posts + 1)}
        self.modified = {number: CREATED + number for number in self.subjects}
        self.written = {}
        self.pinned = set()
        self.starred = set()
        self.start_times = {}
        self.replies = {}
        self.is_teacher = False
        site.ws['mod_forum_get_forums_by_courses'] = [{'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'}]
        site.ws['mod_forum_get_forum_discussions'] = self._list_discussions
        site.ws['mod_forum_get_discussion_posts'] = lambda form: json.loads(
            json.dumps({'posts': self._posts(int(form['discussionid'])), 'forumid': 2})
        )
        site.add_course(
            101, 'Linear Algebra', [section(11, 'Week 1', [{'id': 601, 'name': 'Questions', 'modname': 'forum'}])]
        )
        for number in self.subjects:
            site.add_file(self.attachment(number), PDF)
            site.add_file(self.picture(number), b'picture')

    @staticmethod
    def attachment(number):
        return f'33/mod_forum/attachment/{number}/{number}.pdf'

    @staticmethod
    def picture(number):
        return f'33/mod_forum/post/{number}/{number}.png'

    def add_discussion(self, number, written, start=0):
        self.subjects[number] = f'Task {number}'
        self.modified[number] = self.written[number] = written
        self.start_times[number] = start
        self.site.add_file(self.attachment(number), PDF)
        self.site.add_file(self.picture(number), b'picture')

    def add_reply(self, number, post_id, written, is_private=False):
        "@param is_private: The student does not see it, but it changes the time of the discussion."
        self.modified[number] = written
        if not is_private:
            self.replies.setdefault(number, []).append((post_id, written))

    def answer_like_moodle_3_6(self):
        "Other functions, and no address of a post"
        self.site.site_version = '2018120300'
        ws = self.site.ws
        ws['mod_forum_get_forum_discussions_paginated'] = ws.pop('mod_forum_get_forum_discussions')
        read = ws.pop('mod_forum_get_discussion_posts')

        def read_like_3_6(form):
            return {
                'posts': [
                    {
                        'id': post['id'],
                        'parent': post.get('parentid', 0),
                        'userid': post.get('author', {}).get('id'),
                        'userfullname': None,
                        'message': post['message'],
                        # The time of writing, also for a scheduled discussion
                        'modified': dict(self.replies.get(int(form['discussionid']), [])).get(
                            post['id'], self.written.get(post['id'], CREATED + post['id'])
                        ),
                        'attachments': [],
                    }
                    for post in read(form)['posts']
                ]
            }

        ws['mod_forum_get_forum_discussion_posts'] = read_like_3_6

    def _is_listed(self, number):
        return self.is_teacher or self.start_times.get(number, 0) <= time.time()

    def _place_in_list(self, number):
        "get_sort_order() in mod/forum/classes/local/vaults/discussion_list.php, Moodle 4.5"
        latest = max(self.modified[number], self.start_times.get(number, 0))
        return (number in self.pinned, number in self.starred, latest, number)

    def _list_discussions(self, form):
        first = int(form['page']) * int(form['perpage'])
        listed = sorted(filter(self._is_listed, self.subjects), key=self._place_in_list, reverse=True)
        numbers = listed[first : first + int(form['perpage'])]
        return {
            'discussions': [
                {
                    'discussion': number,
                    'subject': self.subjects[number],
                    'timemodified': self.modified[number],
                    'created': CREATED,
                    'timestart': self.start_times.get(number, 0),
                    'pinned': number in self.pinned,
                    'starred': number in self.starred,
                    'numreplies': len(self.replies.get(number, [])),
                }
                for number in numbers
            ]
        }

    def _posts(self, number):
        return [self._post(number)] + [
            {
                'id': post_id,
                'parentid': number,
                'urls': {'view': f'{self.site.base_url}mod/forum/discuss.php?d={number}#p{post_id}'},
                'message': f'reply {post_id}',
                'timecreated': max(written, self.start_times.get(number, 0)),
                'attachments': [],
            }
            for post_id, written in self.replies.get(number, [])
        ]

    def _post(self, number):
        path = self.attachment(number)
        attachment = {'filename': f'{number}.pdf', 'filepath': '/', 'filesize': len(PDF), 'timemodified': 1}
        return {
            'id': number,
            'urls': {'view': f'{self.site.base_url}mod/forum/discuss.php?d={number}#p{number}'},
            'message': f'<img src="{self.site.base_url}webservice/pluginfile.php/{self.picture(number)}">',
            'timecreated': max(self.written.get(number, CREATED + number), self.start_times.get(number, 0)),
            'attachments': [{**attachment, 'url': f'{self.site.base_url}webservice/pluginfile.php/{path}'}],
        }


def ids_of_posts(changes):
    texts = [file for file in changed_files(changes) if file.content_type == 'description']
    return sorted(int(file.content_filename[1:].split(']')[0]) for file in texts)


def names(workdir):
    return sorted(path.name for path in (workdir / 'Linear Algebra').rglob('*') if path.is_file())


def complete(forum):
    return sorted(
        name for number in forum.subjects for name in (f'[{number}] Unknown.md', f'{number}.pdf', f'{number}.png')
    )
