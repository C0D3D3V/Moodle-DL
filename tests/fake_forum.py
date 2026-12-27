"""A forum on the fake Moodle site, for tests of files that Moodle lists only once."""

import json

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
    "One post with an attachment and a picture per discussion"

    def __init__(self, site, posts):
        self.site = site
        self.subjects = {number: f'Task {number}' for number in range(1, posts + 1)}
        self.modified = {number: CREATED + number for number in self.subjects}
        site.ws['mod_forum_get_forums_by_courses'] = [{'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'}]
        site.ws['mod_forum_get_forum_discussions'] = self._list_discussions
        site.ws['mod_forum_get_discussion_posts'] = lambda form: json.loads(
            json.dumps({'posts': self._posts(int(form['discussionid']))})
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

    def _list_discussions(self, form):
        first = int(form['page']) * int(form['perpage'])
        numbers = sorted(self.subjects, key=self.modified.get, reverse=True)[first : first + int(form['perpage'])]
        return {
            'discussions': [
                {
                    'discussion': number,
                    'subject': self.subjects[number],
                    'timemodified': self.modified[number],
                    'created': CREATED,
                }
                for number in numbers
            ]
        }

    def _posts(self, number):
        return [self._post(number)]

    def _post(self, number):
        path = self.attachment(number)
        attachment = {'filename': f'{number}.pdf', 'filepath': '/', 'filesize': len(PDF), 'timemodified': 1}
        return {
            'id': number,
            'urls': {'view': f'{self.site.base_url}mod/forum/discuss.php?d={number}#p{number}'},
            'message': f'<img src="{self.site.base_url}webservice/pluginfile.php/{self.picture(number)}">',
            'timecreated': CREATED + number,
            'attachments': [{**attachment, 'url': f'{self.site.base_url}webservice/pluginfile.php/{path}'}],
        }


def names(workdir):
    return sorted(path.name for path in (workdir / 'Linear Algebra').rglob('*') if path.is_file())


def complete(forum):
    return sorted(
        name for number in forum.subjects for name in (f'[{number}] Unknown.md', f'{number}.pdf', f'{number}.png')
    )
