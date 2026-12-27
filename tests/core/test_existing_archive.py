"""Syncs into an archive of an older version, which cut long names a few bytes above the limit."""

import sys

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.types import File
from moodle_dl.utils import PathTools as PT
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import resource_module, section

pytestmark = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='only Linux limits names in bytes')

LONG_NAMES = [
    pytest.param('x' * 250, id='1 byte'),
    pytest.param('ü' * 250, id='2 bytes'),
    pytest.param('x' + '课' * 249, id='3 bytes'),
    pytest.param('xy' + '📚' * 248, id='4 bytes'),
]


@pytest.fixture
def config_and_opts(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_forums=True, download_quizzes=True)


def cut_like_older_versions(name, max_length):
    kept = ''
    for character in name:
        kept += character
        if len(kept.encode('utf-8')) >= max_length - 2:
            break
    return kept + '…'


def sync_with_older_version(monkeypatch, config, opts):
    with monkeypatch.context() as patch:
        patch.setattr(PT, '_cut_with_ellipsis', staticmethod(cut_like_older_versions))
        _, failed = sync(config, opts)
    assert failed == []


def downloaded_files(workdir):
    return sorted(path for path in (workdir / 'Linear Algebra').rglob('*') if path.is_file())


def forum_post(post_id, created):
    return {
        'id': post_id,
        'message': f'<p>Post {post_id}</p>',
        'author': {'fullname': 'Student'},
        'timecreated': created,
        'attachments': [],
        'urls': {'view': f'https://moodle.invalid/mod/forum/discuss.php?d=9#p{post_id}'},
    }


def add_forum(site, subject, posts):
    site.ws['mod_forum_get_forums_by_courses'] = [{'id': 1, 'course': 101, 'cmid': 601, 'name': 'News', 'intro': ''}]
    site.ws['mod_forum_get_forum_discussions'] = lambda form: {
        'discussions': [
            {
                'discussion': 9,
                'subject': subject,
                'created': 1_700_000_000,
                'timemodified': posts[-1]['timecreated'],
            }
        ]
        if form['page'] == '0'
        else []
    }
    site.ws['mod_forum_get_discussion_posts'] = lambda _form: {'posts': posts}


def add_quiz(site, name):
    site.ws['mod_quiz_get_quizzes_by_courses'] = {
        'quizzes': [{'id': 2, 'course': 101, 'coursemodule': 602, 'name': name, 'intro': ''}]
    }
    site.ws['mod_quiz_get_user_attempts'] = {
        'attempts': [{'id': 5, 'state': 'finished', 'timemodified': 1_700_000_000}]
    }
    site.ws['mod_quiz_get_attempt_review'] = {'questions': [{'html': '<p>Question</p>'}]}


@pytest.mark.parametrize('subject', LONG_NAMES)
def test_new_post_joins_the_old_posts_of_a_discussion_with_a_long_subject(
    monkeypatch, config_and_opts, fake_moodle, workdir, subject
):
    config, opts = config_and_opts
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    posts = [forum_post(1, 1_700_000_000)]
    add_forum(fake_moodle, subject, posts)
    sync_with_older_version(monkeypatch, config, opts)
    posts.append(forum_post(2, 1_700_000_500))

    changes, failed = sync(config, opts)

    assert [file.content_filename for file in changed_files(changes)] == ['[2] Student']
    assert failed == []
    old_post, new_post = downloaded_files(workdir)
    assert (old_post.name, new_post.name) == ('[1] Student.md', '[2] Student.md')
    assert old_post.parent == new_post.parent


@pytest.mark.parametrize('name', LONG_NAMES)
def test_quiz_attempt_with_a_long_name_is_not_moved_or_downloaded_again(
    monkeypatch, config_and_opts, fake_moodle, workdir, name
):
    config, opts = config_and_opts
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    add_quiz(fake_moodle, name)
    sync_with_older_version(monkeypatch, config, opts)
    files_before = downloaded_files(workdir)

    changes, failed = sync(config, opts)

    assert changed_files(changes) == []
    assert failed == []
    assert downloaded_files(workdir) == files_before


@pytest.mark.parametrize('name', LONG_NAMES)
def test_new_file_joins_the_old_files_of_a_section_with_a_long_name(
    monkeypatch, config_and_opts, fake_moodle, workdir, name
):
    config, opts = config_and_opts
    modules = []
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, name, modules)])
    for number in (1, 2):
        filename = f'slides{number}.pdf'
        url = fake_moodle.add_file(f'42/mod_resource/content/{number}/{filename}', b'%PDF')
        modules.append(resource_module(500 + number, f'Lecture {number}', url, filename, 4, 1_700_000_000 + number))
        if number == 1:
            sync_with_older_version(monkeypatch, config, opts)

    _, failed = sync(config, opts)

    assert failed == []
    old_file, new_file = downloaded_files(workdir)
    assert (old_file.name, new_file.name) == ('slides1.pdf', 'slides2.pdf')
    assert old_file.parent == new_file.parent


def submission_file(folder_name):
    return File(
        module_id=701,
        section_name='Week 1',
        section_id=11,
        module_name='Homework',
        content_filepath=f'/all_submissions/{folder_name}/',
        content_filename='solution.pdf',
        content_fileurl='https://moodle.invalid/solution.pdf',
        content_filesize=4,
        content_timemodified=1_700_000_000,
        module_modname='assign',
        content_type='submission_file',
        content_isexternalfile=False,
    )


@pytest.mark.parametrize('name', LONG_NAMES)
def test_stored_path_with_a_name_cut_longer_matches_only_the_same_name(name):
    stored = submission_file(cut_like_older_versions(name, 200))

    assert StateRecorder.files_have_same_path(submission_file(PT.truncate_filename(name, is_file=False)), stored)
    other_name = PT.truncate_filename('Another ' + name, is_file=False)
    assert not StateRecorder.files_have_same_path(submission_file(other_name), stored)
