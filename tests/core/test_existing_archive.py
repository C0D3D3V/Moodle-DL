"""Syncs into an archive whose database holds names that were cut a few bytes above the name length limit."""

import sqlite3
import sys

import pytest

from moodle_dl.config import ConfigHelper
from tests.conftest import make_opts, write_config
from tests.core.test_sync import changed_files, sync
from tests.fake_moodle import section

pytestmark = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='only Linux limits names in bytes')

LONG_SUBJECT = 'x' * 250


@pytest.fixture
def config_and_opts(workdir, fake_moodle):
    write_config(workdir, fake_moodle, download_forums=True, download_quizzes=True)
    opts = make_opts(workdir)
    config = ConfigHelper(opts)
    config.load()
    return config, opts


def forum_post(post_id, created):
    return {
        'id': post_id,
        'message': f'<p>Post {post_id}</p>',
        'author': {'fullname': 'Student'},
        'timecreated': created,
        'attachments': [],
        'urls': {'view': f'https://moodle.invalid/mod/forum/discuss.php?d=9#p{post_id}'},
    }


def add_forum(site, posts):
    site.ws['mod_forum_get_forums_by_courses'] = [{'id': 1, 'course': 101, 'cmid': 601, 'name': 'News', 'intro': ''}]
    site.ws['mod_forum_get_forum_discussions'] = lambda form: {
        'discussions': [
            {
                'discussion': 9,
                'subject': LONG_SUBJECT,
                'created': 1_700_000_000,
                'timemodified': posts[-1]['timecreated'],
            }
        ]
        if form['page'] == '0'
        else []
    }
    site.ws['mod_forum_get_discussion_posts'] = lambda _form: {'posts': posts}


def add_quiz(site):
    site.ws['mod_quiz_get_quizzes_by_courses'] = {
        'quizzes': [{'id': 2, 'course': 101, 'coursemodule': 602, 'name': LONG_SUBJECT, 'intro': ''}]
    }
    site.ws['mod_quiz_get_user_attempts'] = {
        'attempts': [{'id': 5, 'state': 'finished', 'timemodified': 1_700_000_000}]
    }
    site.ws['mod_quiz_get_attempt_review'] = {'questions': [{'html': '<p>Question</p>'}]}


def lengthen_cut_names_in_database(config, column):
    "Keep one more byte of each cut name, which makes it 201 bytes long."
    with sqlite3.connect(f'{config.get_misc_files_path()}/moodle_state.db') as connection:
        updated = connection.execute(f"UPDATE files SET {column} = replace({column}, 'x…', 'xx…')").rowcount
        lengths = [len(name.strip('/').encode()) for (name,) in connection.execute(f'SELECT {column} FROM files')]
    connection.close()
    assert updated > 0
    assert 201 in lengths


def test_new_post_in_a_discussion_with_a_long_subject_does_not_duplicate_the_old_posts(config_and_opts, fake_moodle):
    config, opts = config_and_opts
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    posts = [forum_post(1, 1_700_000_000)]
    add_forum(fake_moodle, posts)
    sync(config, opts)
    lengthen_cut_names_in_database(config, 'content_filepath')
    posts.append(forum_post(2, 1_700_000_500))

    changes, failed = sync(config, opts)

    assert [file.content_filename for file in changed_files(changes)] == ['[2] Student']
    assert failed == []


def test_quiz_attempt_with_a_long_name_is_not_moved_or_downloaded_again(config_and_opts, fake_moodle):
    config, opts = config_and_opts
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    add_quiz(fake_moodle)
    sync(config, opts)
    lengthen_cut_names_in_database(config, 'content_filename')

    changes, failed = sync(config, opts)

    assert changed_files(changes) == []
    assert failed == []
