"""Syncs into an archive of an older version, which cut long names a few bytes above the limit."""

import sys

import pytest

from moodle_dl.downloader.existing_folders import reuse_folders_cut_longer
from moodle_dl.file_comparison import files_have_same_path
from moodle_dl.file_naming import FileNaming
from moodle_dl.types import File
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import resource_module, section

needs_byte_limit = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='only Linux limits names in bytes')

NAMING = FileNaming(restricted=False)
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
        patch.setattr(FileNaming, '_cut_with_ellipsis', lambda _naming, *args: cut_like_older_versions(*args))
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


@needs_byte_limit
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


@needs_byte_limit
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


@needs_byte_limit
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


@needs_byte_limit
@pytest.mark.parametrize('name', LONG_NAMES)
def test_stored_path_with_a_name_cut_longer_matches_only_the_same_name(name):
    stored = submission_file(cut_like_older_versions(name, 200))

    assert files_have_same_path(submission_file(NAMING.truncate(name, is_file=False)), stored)
    other_name = NAMING.truncate('Another ' + name, is_file=False)
    assert not files_have_same_path(submission_file(other_name), stored)


START = 'x' * 197


@needs_byte_limit
@pytest.mark.parametrize(
    'existing, wanted, cleaned_twice, expected',
    [
        pytest.param([START + 'a…'], START + '…', [], START + 'a…', id='cut longer'),
        pytest.param([START + 'a…', START + '…'], START + '…', [], START + '…', id='exact name exists'),
        pytest.param([START + 'a…', START + 'b…'], START + '…', [], START + '…', id='two candidates'),
        pytest.param([START + ' 1'], START + '…', [], START + '…', id='existing name is not cut'),
        pytest.param([START + ' 1'], START + ' 2', [], START + ' 2', id='both names are not cut'),
        pytest.param([START + ' 1'], START, [], START, id='wanted name is not cut'),
        pytest.param([START + 'a'], START, [START + '…'], START + 'a', id='cleaned twice'),
        pytest.param(['y' + START], START, [START + '…'], START, id='cleaned twice, different start'),
    ],
)
def test_only_a_folder_with_the_same_cut_name_is_reused(tmp_path, existing, wanted, cleaned_twice, expected):
    for name in existing:
        (tmp_path / name).mkdir()

    path = reuse_folders_cut_longer(str(tmp_path), str(tmp_path / wanted / 'files'), NAMING, cleaned_twice)

    assert path == str(tmp_path / expected / 'files')


def test_path_outside_the_storage_folder_is_left_alone(tmp_path):
    outside = str(tmp_path / 'other')

    assert reuse_folders_cut_longer(str(tmp_path / 'storage'), outside, NAMING) == outside


def test_unreadable_folder_is_treated_as_empty(tmp_path, monkeypatch):
    def deny(_path):
        raise PermissionError

    monkeypatch.setattr('moodle_dl.downloader.existing_folders.os.scandir', deny)
    path = str(tmp_path / NAMING.truncate('x' * 250, is_file=False))

    assert reuse_folders_cut_longer(str(tmp_path), path, NAMING) == path


@needs_byte_limit
def test_sections_whose_long_names_differ_only_at_the_end_keep_their_own_folders(config_and_opts, fake_moodle, workdir):
    config, opts = config_and_opts
    sections = []
    fake_moodle.add_course(101, 'Linear Algebra', sections)
    names = [START + ' 1', START + ' 2']
    for number, name in enumerate(names):
        url = fake_moodle.add_file(f'42/mod_resource/content/{number}/slides.pdf', b'%PDF')
        module = resource_module(500 + number, 'Lecture', url, 'slides.pdf', 4, 1_700_000_000 + number)
        sections.append(section(11 + number, name, [module]))
        sync(config, opts)

    assert [path.parent.name for path in downloaded_files(workdir)] == names


def test_windows_name_that_was_not_cut_before_still_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')
    old_name = 'x' * 193 + '📚' * 5
    new_name = NAMING.truncate(old_name, is_file=False)
    # Creating the folder would exceed the path limit of a real Windows
    monkeypatch.setattr('moodle_dl.downloader.existing_folders._folder_names', lambda _parent: [old_name])

    assert new_name != old_name
    assert files_have_same_path(submission_file(new_name), submission_file(old_name))
    assert reuse_folders_cut_longer(str(tmp_path), str(tmp_path / new_name), NAMING) == str(tmp_path / old_name)
