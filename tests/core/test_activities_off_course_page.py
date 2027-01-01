"""
Activities that Moodle does not list on the course page are known by their course module id. Archives can have entries
with the instance id. They stay as they are and never belong to another activity.
"""

import asyncio
import json
import sqlite3
from dataclasses import replace

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.always_skip import always_skip_key
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import SECTION_ID_OFF_COURSE_PAGE, UnreadPart
from tests.conftest import changed_files, load_configured, sync
from tests.fake_forum import CREATED, PDF, Forum, complete, names
from tests.fake_moodle import file_error, section

LISTING = 'mod_forum_get_forum_discussions'
READING = 'mod_forum_get_discussion_posts'
FORUMS = 'mod_forum_get_forums_by_courses'
# Of the forum of tests.fake_forum
FORUM_ID, MODULE_ID = 2, 601


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_forums=True, download_descriptions=True)


@pytest.fixture
def forum(fake_moodle):
    forum = Forum(fake_moodle, 3)
    show_on_course_page(fake_moodle)
    return forum


def show_on_course_page(site, *modules):
    "@param modules: Pairs of the course module id and the type"
    site.course_contents[101] = [
        section(
            11, 'Week 1', [{'id': module_id, 'name': modname, 'modname': modname} for module_id, modname in modules]
        )
    ]


def full_sync(config, opts):
    return sync(config, replace(opts, full_sync=True))


def preview(config, opts):
    return asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts))), []


def execute(configured, statement, *values):
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        rows = connection.execute(statement, values).fetchall()
    connection.close()
    return rows


def store_instance_id(configured, module_id, instance_id):
    "Change what the activity has in the archive to what older versions stored"
    execute(
        configured,
        'UPDATE files SET module_id = ?, section_id = -1 WHERE module_id = ? AND section_id = -3;',
        instance_id,
        module_id,
    )
    for pending_id, content in execute(configured, 'SELECT pending_id, content FROM pending_files;'):
        note = json.loads(content)
        if (note['module_id'], note['section_id']) == (module_id, -3):
            note.update(module_id=instance_id, section_id=-1)
            execute(
                configured, 'UPDATE pending_files SET content = ? WHERE pending_id = ?;', json.dumps(note), pending_id
            )


def entries(configured):
    return execute(configured, 'SELECT * FROM files ORDER BY file_id;')


def ids_of(configured, name_of_activity):
    return {
        row[0] for row in execute(configured, 'SELECT module_id FROM files WHERE module_name = ?;', name_of_activity)
    }


def assert_nothing_happens(site, configured, run=sync):
    site.calls.clear()
    site.downloads.clear()
    changes, failed = run(*configured)
    assert changed_files(changes) == []
    assert failed == []
    assert site.downloads == []


@pytest.mark.parametrize('run', [sync, full_sync])
def test_second_sync_of_a_forum_that_is_not_on_the_course_page_reads_no_discussion(
    fake_moodle, configured, forum, workdir, run
):
    run(*configured)
    assert names(workdir) == complete(forum)
    assert ids_of(configured, 'Questions') == {MODULE_ID}

    assert_nothing_happens(fake_moodle, configured)
    assert len(fake_moodle.calls_of(LISTING)) == 1
    assert fake_moodle.calls_of(READING) == []


@pytest.mark.parametrize('run', [sync, full_sync, preview])
@pytest.mark.parametrize('has_note', [True, False])
@pytest.mark.parametrize('has_addresses', [True, False])
def test_forum_of_an_old_archive_is_not_read_and_not_saved_again(
    fake_moodle, configured, forum, run, has_note, has_addresses
):
    sync(*configured)
    if not has_note:
        execute(configured, 'DROP TABLE remembered_answers;')
    if not has_addresses and run is not full_sync:
        # Older versions stored none.
        execute(configured, "UPDATE files SET content_fileurl = '' WHERE content_type = 'description';")
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    old = entries(configured)

    assert_nothing_happens(fake_moodle, configured, run)
    assert entries(configured) == old
    if run is not full_sync:
        assert fake_moodle.calls_of(READING) == []


@pytest.mark.parametrize('run', [sync, full_sync])
def test_new_post_in_an_old_archive_arrives_alone(fake_moodle, configured, forum, run):
    sync(*configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    forum.add_reply(1, 50, CREATED + 100)

    changes, _ = run(*configured)

    assert [file.content_filename for file in changed_files(changes)] == ['[50] Unknown response to [1]']
    assert_nothing_happens(fake_moodle, configured, run)


def test_changed_post_in_an_old_archive_is_a_new_version(fake_moodle, configured, forum, workdir):
    sync(*configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: {
        'posts': [{**post, 'message': 'edited', 'attachments': []} for post in read(form)['posts']]
    }

    changes, _ = full_sync(*configured)

    assert [file.modified for file in changed_files(changes)] == [True, True, True]
    assert_nothing_happens(fake_moodle, configured, full_sync)


def test_forum_of_an_old_archive_that_is_now_on_the_course_page_is_not_downloaded_again(fake_moodle, configured, forum):
    sync(*configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    show_on_course_page(fake_moodle, (MODULE_ID, 'forum'))

    assert_nothing_happens(fake_moodle, configured)


def test_file_that_did_not_arrive_in_an_old_archive_arrives_once(fake_moodle, configured, forum, workdir):
    fake_moodle.file_errors[forum.attachment(2)] = file_error('x', status=500)
    _, failed = sync(*configured)
    assert len(failed) == 1
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    fake_moodle.file_errors.clear()
    fake_moodle.downloads.clear()

    changes, _ = sync(*configured)

    assert [file.content_filename for file in changed_files(changes)] == ['2.pdf']
    assert len(fake_moodle.downloads) == 1
    assert names(workdir) == complete(forum)
    assert_nothing_happens(fake_moodle, configured)


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('name', ['2.pdf', '2.png'])
def test_missing_file_of_an_old_archive_arrives_once_if_moodle_lists_its_post_again(
    fake_moodle, configured, forum, workdir, run, name
):
    path = forum.attachment(2) if name == '2.pdf' else forum.picture(2)
    fake_moodle.file_errors[path] = file_error('x', status=500)
    sync(*configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    forum.add_reply(2, 50, CREATED + 100)

    _, failed = run(*configured)
    assert len(failed) == 1
    fake_moodle.file_errors.clear()
    changes, _ = run(*configured)

    assert [file.content_filename for file in changed_files(changes)] == [name]
    assert [file for file in names(workdir) if file.startswith('2')] == ['2.pdf', '2.png']
    assert_nothing_happens(fake_moodle, configured, run)


def test_missing_picture_of_a_post_arrives_although_a_page_without_download_shows_it(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_forums=True)
    forum = Forum(fake_moodle, 1)
    fake_moodle.file_errors[forum.picture(1)] = file_error('x', status=500)
    sync(*configured)
    fake_moodle.file_errors.clear()
    address = f'{fake_moodle.base_url}webservice/pluginfile.php/{forum.picture(1)}'
    fake_moodle.ws[FORUMS][0]['intro'] = f'<img src="{address}">'
    page = {'id': 3, 'course': 101, 'coursemodule': 700, 'name': 'Page', 'intro': f'<img src="{address}">'}
    fake_moodle.ws['mod_page_get_pages_by_courses'] = {'pages': [page]}

    sync(*configured)

    assert '1.png' in names(workdir)


PICTURE = '33/mod_forum/post/9/pic.png'


def add_forums(site, texts):
    """
    @param texts: The text of the only post of each forum by its course module id, which is also the id of the post
    @return: The function that writes an answer in the forum
    """
    answers = set()
    site.add_file(PICTURE, b'picture')
    site.ws[FORUMS] = [
        {'id': module_id - 100, 'course': 101, 'cmid': module_id, 'name': f'Forum {module_id}'} for module_id in texts
    ]

    def list_discussions(form):
        number = int(form['forumid']) + 100
        discussion = {
            'discussion': number,
            'subject': 'Topic',
            'created': CREATED,
            'timemodified': CREATED + (number in answers),
        }
        return {'discussions': [discussion] if form['page'] == '0' else []}

    def list_posts(form):
        number = int(form['discussionid'])
        posts = [(number, texts[number], CREATED)] + [(number + 50, 'answer', CREATED + 1)] * (number in answers)
        return {
            'posts': [
                {'id': post_id, 'message': text, 'timecreated': created, 'attachments': []}
                for post_id, text, created in posts
            ]
        }

    site.ws[LISTING], site.ws[READING] = list_discussions, list_posts
    return answers.add


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('is_on_course_page', [True, False])
def test_waiting_link_in_a_forum_with_a_new_name_arrives_once(fake_moodle, workdir, run, is_on_course_page):
    options = dict.fromkeys(['download_forums', 'download_linked_files', 'download_links_in_descriptions'], True)
    configured = load_configured(workdir, fake_moodle, **options)
    fake_moodle.add_course(101, 'Linear Algebra', [])
    # Nothing listens at this port.
    answer = add_forums(fake_moodle, {601: '<a href="http://127.0.0.1:9/slides.pdf">x</a>'})
    if is_on_course_page:
        show_on_course_page(fake_moodle, (601, 'forum'))
    assert len(sync(*configured)[1]) == 1
    fake_moodle.ws[FORUMS][0]['name'] = 'New name'
    if is_on_course_page:
        fake_moodle.course_contents[101][0]['modules'][0]['name'] = 'New name'
    answer(601)

    assert len(run(*configured)[1]) == 1
    assert len(execute(configured, 'SELECT * FROM pending_files;')) == 1


@pytest.mark.parametrize('is_old_archive', [False, True])
def test_waiting_picture_arrives_although_it_is_always_skipped_in_another_forum(
    fake_moodle, configured, workdir, is_old_archive
):
    fake_moodle.add_course(101, 'Linear Algebra', [])
    picture = f'<img src="{fake_moodle.base_url}webservice/pluginfile.php/{PICTURE}">'
    texts = {601: picture}
    add_forums(fake_moodle, texts)
    fake_moodle.file_errors[PICTURE] = file_error('x', status=500)
    [waiting] = [file for file in changed_files(sync(*configured)[0]) if file.content_filename == 'pic.png']
    if is_old_archive:
        store_instance_id(configured, 601, 501)
    texts[602] = picture
    add_forums(fake_moodle, texts)
    waiting.module_id = 602
    configured[0].set_property('always_skip_files', [always_skip_key(101, waiting)])
    sync(*configured)
    fake_moodle.file_errors.clear()

    sync(*configured)

    assert [path.parts[-3] for path in workdir.rglob('pic.png')] == ['Forum 601']


def test_missing_picture_of_an_old_archive_arrives_although_a_skipped_page_with_the_same_name_shows_it(
    fake_moodle, configured, workdir
):
    fake_moodle.add_course(101, 'Linear Algebra', [])
    picture = f'<img src="{fake_moodle.base_url}webservice/pluginfile.php/{PICTURE}">'
    add_forums(fake_moodle, {601: picture})
    fake_moodle.file_errors[PICTURE] = file_error('x', status=500)
    [waiting] = [file for file in changed_files(sync(*configured)[0]) if file.content_filename == 'pic.png']
    store_instance_id(configured, 601, 501)
    page = {'id': 3, 'course': 101, 'coursemodule': 700, 'name': 'Forum 601', 'content': picture}
    fake_moodle.ws['mod_page_get_pages_by_courses'] = {'pages': [page]}
    waiting.module_id, waiting.content_filepath = 700, '/'
    configured[0].set_property('always_skip_files', [always_skip_key(101, waiting)])
    fake_moodle.file_errors.clear()

    sync(*configured)

    assert [path.name for path in workdir.rglob('pic.png')] == ['pic.png']


def test_edited_post_goes_to_its_newest_copy(fake_moodle, configured, forum, workdir):
    "The forum came onto the course page while an older version ran, which saved all posts again."
    sync(*configured)
    show_on_course_page(fake_moodle, (MODULE_ID, 'forum'))
    execute(configured, 'DROP TABLE remembered_answers;')
    execute(configured, 'UPDATE files SET module_id = 999;')
    sync(*configured)
    execute(configured, 'UPDATE files SET module_id = 601 WHERE module_id = 999;')
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: {
        'posts': [{**post, 'message': 'edited' if post['id'] == 2 else post['message']} for post in read(form)['posts']]
    }
    forum.add_reply(2, 50, CREATED + 100)

    sync(*configured)

    edited = [path for path in workdir.rglob('*.md') if 'edited' in path.read_text()]
    assert len(edited) == 1
    assert 'Week 1' in edited[0].parts
    assert_nothing_happens(fake_moodle, configured)


def test_forum_whose_id_is_that_of_an_old_entry_is_read(fake_moodle, configured, forum):
    sync(*configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    # Older versions stored none.
    execute(configured, "UPDATE files SET content_fileurl = '' WHERE content_type = 'description';")
    execute(configured, 'DROP TABLE remembered_answers;')
    fake_moodle.ws[FORUMS] = [{'id': 9, 'course': 101, 'cmid': FORUM_ID, 'name': 'Another'}]
    for number in (1, 2, 3):
        del forum.subjects[number]
        # Not newer than the posts of the old entries
        forum.add_discussion(number + 3, CREATED)

    changes, _ = sync(*configured)

    texts = [file.content_filename for file in changed_files(changes) if file.content_type == 'description']
    assert sorted(texts) == ['[4] Unknown', '[5] Unknown', '[6] Unknown']


def add_other_activities(site):
    "Each has the instance id 7, a file and an intro."
    keys = {
        'mod_book_get_books_by_courses': 'books',
        'mod_data_get_databases_by_courses': 'databases',
        'mod_folder_get_folders_by_courses': 'folders',
        'mod_lesson_get_lessons_by_courses': 'lessons',
        'mod_page_get_pages_by_courses': 'pages',
        'mod_quiz_get_quizzes_by_courses': 'quizzes',
        'mod_workshop_get_workshops_by_courses': 'workshops',
        'mod_assign_get_assignments': 'assignments',
    }
    for module_id, (function, key) in enumerate(keys.items(), start=701):
        file = {
            'filename': 'notes.pdf',
            'filepath': '/',
            'filesize': len(PDF),
            'timemodified': CREATED,
            'fileurl': site.add_file(f'{module_id}/mod_x/intro/0/notes.pdf', PDF),
        }
        ids = {'id': 7, 'course': 101, 'coursemodule': module_id, 'cmid': module_id}
        activity = {**ids, 'name': key, 'intro': f'<p>{key}</p>', 'introfiles': [file]}
        site.ws[function] = {key: [activity]}
    site.ws['mod_assign_get_assignments'] = {'courses': [{'id': 101, **site.ws['mod_assign_get_assignments']}]}


def changes_of(configured, run=sync):
    changes, failed = run(*configured)
    assert failed == []
    return [
        (file.module_modname, file.content_filename, file.modified, file.moved, file.deleted)
        for file in changed_files(changes)
    ]


def test_all_other_types_have_the_course_module_id(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True, download_books=True)
    fake_moodle.add_course(101, 'Linear Algebra', [])
    add_other_activities(fake_moodle)
    sync(*configured)

    types = {row[0] for row in execute(configured, 'SELECT DISTINCT module_modname FROM files;')}
    assert types == {'assign', 'book', 'data', 'folder', 'lesson', 'page', 'quiz', 'workshop'}
    assert {row[0] for row in execute(configured, 'SELECT DISTINCT module_id FROM files;')} == set(range(701, 709))
    assert_nothing_happens(fake_moodle, configured)


def test_other_types_of_an_old_archive_save_only_their_texts_again_and_only_once(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True, download_books=True)
    fake_moodle.add_course(101, 'Linear Algebra', [])
    add_other_activities(fake_moodle)
    sync(*configured)
    files_before = names(workdir)
    for module_id in range(701, 709):
        store_instance_id(configured, module_id, 7)
    fake_moodle.downloads.clear()

    changes = changes_of(configured)

    new = [change for change in changes if not any(change[2:])]
    assert len(new) == 8
    assert all(name.endswith(' intro') for _, name, *_ in new)
    # The files keep their place on disk and get a new entry.
    assert [change for change in changes if change not in new] == [
        (modname, 'notes.pdf', False, True, False) for modname, name, *_ in changes if name == 'notes.pdf'
    ]
    assert fake_moodle.downloads == []
    copies = sorted(workdir.rglob('* intro_01.md'))
    assert len(copies) == 8
    assert len(names(workdir)) == len(files_before) + 8
    assert_nothing_happens(fake_moodle, configured)

    for copy in copies:
        first = copy.with_name(copy.name.replace('_01', ''))
        assert first.read_bytes() == copy.read_bytes()
        first.unlink()
    assert_nothing_happens(fake_moodle, configured)
    assert names(workdir).count('Page intro.md') == 0
    fake_moodle.ws['mod_page_get_pages_by_courses']['pages'][0]['intro'] = 'changed'
    assert changes_of(configured) == [('page', 'Page intro', True, False, False)]
    assert [name for name in names(workdir) if name.startswith('Page intro')] == [
        'Page intro.md',
        'Page intro_01_old.md',
    ]


def make_page(site, instance_id, module_id, content):
    file = {
        'filename': 'notes.pdf',
        'filepath': '/',
        'filesize': len(content),
        'timemodified': CREATED,
        'fileurl': site.add_file(f'{module_id}/mod_page/intro/0/notes.pdf', content),
    }
    ids = {'id': instance_id, 'course': 101, 'coursemodule': module_id}
    return {**ids, 'name': f'Page {module_id}', 'intro': '', 'introfiles': [file]}


@pytest.mark.parametrize('content', [PDF, PDF + b'more'], ids=['same size', 'other size'])
def test_entry_with_the_same_number_is_not_the_file_of_another_activity(fake_moodle, configured, workdir, content):
    fake_moodle.add_course(101, 'Linear Algebra', [])
    hidden, listed = make_page(fake_moodle, 20, 900, PDF), make_page(fake_moodle, 3, 20, content)
    fake_moodle.ws['mod_page_get_pages_by_courses'] = {'pages': [hidden]}
    sync(*configured)
    store_instance_id(configured, 900, 20)
    old = entries(configured)
    fake_moodle.ws['mod_page_get_pages_by_courses'] = {'pages': [listed]}

    assert changes_of(configured) == [('page', 'notes.pdf', False, False, False)]
    assert entries(configured)[:1] == old
    assert sorted(path.read_bytes() for path in workdir.rglob('*.pdf')) == sorted([PDF, content])
    assert_nothing_happens(fake_moodle, configured)


def test_unread_activity_does_not_cover_an_entry_with_the_same_number(fake_moodle, configured):
    fake_moodle.add_course(101, 'Linear Algebra', [])
    fake_moodle.ws['mod_page_get_pages_by_courses'] = {'pages': [make_page(fake_moodle, 20, 900, PDF)]}
    sync(*configured)
    store_instance_id(configured, 900, 20)
    [course] = StateRecorder(*configured).get_stored_files()

    assert not UnreadPart('page', 20, lambda _file: True).covers(course.files[0])
    assert UnreadPart('page', 900, lambda _file: True).covers(replace_ids(course.files[0], 900))


def replace_ids(file, module_id):
    file.module_id, file.section_id = module_id, SECTION_ID_OFF_COURSE_PAGE
    return file


@pytest.mark.parametrize('name_of_section', ['', 'Week 1'])
def test_section_id_of_moodle_does_not_mean_an_instance_id(fake_moodle, configured, forum, name_of_section):
    "Moodle itself gives -1 to the section of stealth activities."
    show_on_course_page(fake_moodle, (MODULE_ID, 'forum'))
    fake_moodle.course_contents[101][0].update(id=-1, name=name_of_section)
    sync(*configured)

    [course] = StateRecorder(*configured).get_stored_files()
    assert not any(file.has_instance_id for file in course.files)
    assert_nothing_happens(fake_moodle, configured)


@pytest.mark.parametrize('section_id', [-1, -3])
def test_excluded_forum_is_not_read(fake_moodle, configured, forum, workdir, section_id):
    configured[0].set_property('options_of_courses', {'101': {'excluded_sections': [section_id]}})

    sync(*configured)

    assert not list(workdir.rglob('*.pdf'))
    assert fake_moodle.calls_of(LISTING) == []


def test_text_does_not_multiply_if_an_older_version_ran_in_between(fake_moodle, configured, forum):
    listed = fake_moodle.ws[FORUMS][0]
    listed['intro'] = 'one'
    sync(*configured)
    execute(
        configured,
        'INSERT INTO files SELECT NULL, course_id, course_fullname, ?, section_name, module_name, content_filepath,'
        ' content_filename, content_fileurl, content_filesize, content_timemodified, module_modname, content_type,'
        ' content_isexternalfile, saved_to, hash, time_stamp, old_file_id, modified, moved, deleted, notified, -1,'
        ' parent_section_name'
        " FROM files WHERE content_filename = 'Forum intro';",
        FORUM_ID,
    )

    for number in range(3):
        listed['intro'] = f'text {number}'
        assert changes_of(configured) == [('forum', 'Forum intro', True, False, False)]
        assert_nothing_happens(fake_moodle, configured)
