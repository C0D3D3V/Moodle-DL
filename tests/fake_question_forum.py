"""A question and answer forum on the fake Moodle site. The first post of each discussion is the question."""

import json

from tests.fake_forum import CREATED, PDF, Forum

READING = 'mod_forum_get_discussion_posts'
STUDENT_ID = 9
OTHER_ID = 8
TEACHER_ID = 5


class QuestionForum(Forum):
    """
    Moodle hides the answers of others until some time after the own one. The number of replies in the list always
    includes them.
    """

    def __init__(self, site, posts, sends_placeholders=False):
        "@param sends_placeholders: Like Moodle 3.7 to 3.11. Later versions leave hidden posts out."
        super().__init__(site, posts)
        site.user_id = STUDENT_ID
        self.type = 'qanda'
        self.sends_placeholders = sends_placeholders
        self.answers_are_visible_in = set()
        self.own_answers = set()
        site.ws['mod_forum_get_forums_by_courses'] = lambda _form: [
            {'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions', 'type': self.type}
        ]
        site.ws[READING] = lambda form: json.loads(
            json.dumps({'posts': self._visible_posts(int(form['discussionid']))})
        )

    @staticmethod
    def answer_file(post_id):
        return f'33/mod_forum/attachment/{post_id}/answer{post_id}.pdf'

    def add_answer(self, number, post_id, written):
        self.add_reply(number, post_id, written)
        self.site.add_file(self.answer_file(post_id), PDF)

    def add_own_answer(self, number, post_id, written):
        self.own_answers.add(post_id)
        self.add_reply(number, post_id, written)

    def _visible_posts(self, number):
        question, *answers = self._posts(number)
        posts = [{**question, 'author': {'id': TEACHER_ID, 'fullname': 'Teacher'}}]
        for answer in answers:
            if answer['id'] in self.own_answers:
                posts.append({**answer, 'author': {'id': STUDENT_ID, 'fullname': 'Me'}})
            elif self.type != 'qanda' or number in self.answers_are_visible_in:
                url = f'{self.site.base_url}webservice/pluginfile.php/{self.answer_file(answer["id"])}'
                file = {'filename': f'answer{answer["id"]}.pdf', 'filepath': '/', 'filesize': len(PDF)}
                posts.append(
                    {
                        **answer,
                        'author': {'id': OTHER_ID, 'fullname': 'Robin'},
                        'attachments': [{**file, 'timemodified': CREATED, 'url': url}],
                    }
                )
            elif self.sends_placeholders:
                posts.append(make_placeholder(answer))
        return posts


def make_placeholder(post, is_deleted=False):
    "Recorded from the exporter of Moodle: mod/forum/classes/local/exporters/post.php, 3.11 and 4.5"
    return {
        **post,
        'message': 'This post was removed' if is_deleted else 'This post is currently hidden',
        'author': {'id': None, 'fullname': 'Author (hidden)'},
        'timecreated': None,
        'urls': {'view': None},
        'attachments': [],
        'isdeleted': is_deleted,
    }
