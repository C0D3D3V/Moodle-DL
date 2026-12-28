"""
Activities that Moodle does not list on the course page are known by their course module id. Entries with the instance
id, which older versions stored, get it without a download.
"""

import asyncio
import json
import sqlite3
from dataclasses import replace

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.always_skip import always_skip_key
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import changed_files, load_configured, sync
from tests.fake_forum import CREATED, PDF, Forum, complete, names
from tests.fake_moodle import file_error, moodle_error, section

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
def test_old_archive_is_corrected_without_a_download(fake_moodle, configured, forum, run, has_note, has_addresses):
    sync(*configured)
    if not has_note:
        execute(configured, 'DROP TABLE remembered_answers;')
    if not has_addresses and run is not full_sync:
        # Older versions stored none.
        execute(configured, "UPDATE files SET content_fileurl = '' WHERE content_type = 'description';")
    corrected = entries(configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    assert ids_of(configured, 'Questions') == {FORUM_ID}

    assert_nothing_happens(fake_moodle, configured, run)
    assert entries(configured) == corrected
    if run is not full_sync:
        assert fake_moodle.calls_of(READING) == []


def test_deleted_and_replaced_entries_are_corrected_too(fake_moodle, configured, forum):
    sync(*configured)
    execute(configured, "UPDATE files SET deleted = 1 WHERE content_filename = '2.pdf';")
    execute(configured, "UPDATE files SET modified = 1 WHERE content_filename = '3.pdf';")
    corrected = entries(configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)

    assert_nothing_happens(fake_moodle, configured)
    assert entries(configured) == corrected


def test_new_post_in_an_old_archive_arrives_alone(fake_moodle, configured, forum):
    sync(*configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    forum.add_reply(1, 50, CREATED + 100)

    changes, _ = sync(*configured)

    assert [file.content_filename for file in changed_files(changes)] == ['[50] Unknown response to [1]']
    assert ids_of(configured, 'Questions') == {MODULE_ID}


def test_forum_of_an_old_archive_that_is_now_on_the_course_page_is_not_downloaded_again(fake_moodle, configured, forum):
    sync(*configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    show_on_course_page(fake_moodle, (MODULE_ID, 'forum'))

    assert_nothing_happens(fake_moodle, configured)
    assert ids_of(configured, 'Questions') == {MODULE_ID}


def test_forum_that_moodle_does_not_list_now_keeps_its_entries_until_it_comes_back(fake_moodle, configured, forum):
    sync(*configured)
    corrected = entries(configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    old = entries(configured)
    listed = fake_moodle.ws[FORUMS]
    fake_moodle.ws[FORUMS] = []

    assert_nothing_happens(fake_moodle, configured)
    assert entries(configured) == old

    fake_moodle.ws[FORUMS] = listed
    assert_nothing_happens(fake_moodle, configured)
    assert entries(configured) == corrected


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
    assert ids_of(configured, 'Questions') == {MODULE_ID}
    assert_nothing_happens(fake_moodle, configured)


def add_forums(site, *forums):
    "Forums with one intro and one post each. The number of the post is the course module id."
    site.ws[FORUMS] = lambda _form: [
        {'id': forum_id, 'course': 101, 'cmid': module_id, 'name': f'Forum {module_id}', 'intro': f'Intro {module_id}'}
        for forum_id, module_id in forums
    ]
    module_id_of = {str(forum_id): module_id for forum_id, module_id in forums}
    site.ws[LISTING] = lambda form: {
        'discussions': [
            {
                'discussion': module_id_of[form['forumid']],
                'subject': 'Hello',
                'timemodified': CREATED,
                'created': CREATED,
            }
        ]
        if form['page'] == '0'
        else []
    }
    site.ws[READING] = lambda form: {
        'posts': [
            {
                'id': int(form['discussionid']),
                'urls': {'view': f'{site.base_url}mod/forum/discuss.php?d={form["discussionid"]}'},
                'message': f'post {form["discussionid"]}',
                'timecreated': CREATED,
                'attachments': [],
            }
        ]
    }


def test_ids_that_mean_several_forums_go_to_the_right_one(fake_moodle, configured):
    "20 is a course module on the page and an instance, 30 is a course module off the page and an instance."
    fake_moodle.add_course(101, 'Linear Algebra', [])
    show_on_course_page(fake_moodle, (20, 'forum'))
    add_forums(fake_moodle, (5, 20), (20, 30), (30, 40))
    sync(*configured)
    corrected = entries(configured)
    store_instance_id(configured, 30, 20)
    store_instance_id(configured, 40, 30)
    assert ids_of(configured, 'Forum 30') == ids_of(configured, 'forum') == {20}

    for _run in range(2):
        assert_nothing_happens(fake_moodle, configured)
        assert fake_moodle.calls_of(READING) == []
        assert entries(configured) == corrected


def test_entry_of_another_type_course_or_section_stays(fake_moodle, configured, forum):
    sync(*configured)
    corrected = entries(configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    copy = (
        'INSERT INTO files (course_id, course_fullname, module_id, section_name, section_id, module_name,'
        ' content_filepath, content_filename, content_fileurl, content_filesize, content_timemodified, module_modname,'
        ' content_type, content_isexternalfile, saved_to, time_stamp, notified)'
        " SELECT {course}, course_fullname, module_id, {section}, -1, 'other', content_filepath, 'other',"
        " content_fileurl, content_filesize, content_timemodified, {modname}, content_type, 0, '', 0, 1"
        ' FROM files WHERE file_id = 1;'
    )
    execute(configured, copy.format(course=102, section='section_name', modname='module_modname'))
    execute(configured, copy.format(course='course_id', section='section_name', modname="'quiz'"))
    # Moodle itself gives -1 to the section of stealth activities.
    execute(configured, copy.format(course='course_id', section="''", modname='module_modname'))

    preview(*configured)

    assert entries(configured)[: len(corrected)] == corrected
    assert ids_of(configured, 'other') == {FORUM_ID}


def test_instance_id_that_moodle_names_twice_is_not_replaced(fake_moodle, configured, forum):
    sync(*configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    old = entries(configured)
    fake_moodle.ws[FORUMS] = [*fake_moodle.ws[FORUMS], {'id': FORUM_ID, 'course': 101, 'cmid': 777, 'name': 'Copy'}]

    preview(*configured)

    assert entries(configured) == old


@pytest.mark.parametrize('instance_id', [None, 'abc', [1], 2**70, -1])
def test_damaged_instance_id_does_not_stop_the_sync(fake_moodle, configured, forum, instance_id):
    sync(*configured)
    store_instance_id(configured, MODULE_ID, FORUM_ID)
    fake_moodle.ws[FORUMS] = [{**fake_moodle.ws[FORUMS][0], 'id': instance_id}]

    sync(*configured)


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


def test_all_other_types_have_the_course_module_id_and_old_archives_get_it(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True, download_books=True)
    fake_moodle.add_course(101, 'Linear Algebra', [])
    add_other_activities(fake_moodle)
    sync(*configured)
    corrected = entries(configured)
    types = {row[0] for row in execute(configured, 'SELECT DISTINCT module_modname FROM files;')}
    assert types >= {'assign', 'book', 'data', 'folder', 'lesson', 'page', 'quiz', 'workshop'}
    module_ids = {row[0] for row in execute(configured, 'SELECT DISTINCT module_id FROM files;')}
    assert module_ids == set(range(701, 709))
    for module_id in module_ids:
        store_instance_id(configured, module_id, 7)

    assert_nothing_happens(fake_moodle, configured)
    assert entries(configured) == corrected


def old_skip_entry(file, module_id):
    file.module_id = module_id
    return always_skip_key(101, file)


def test_always_skipped_file_of_an_old_archive_stays_skipped(fake_moodle, configured, forum, workdir):
    [attachment] = [file for file in changed_files(preview(*configured)[0]) if file.content_filename == '2.pdf']
    configured[0].set_property('always_skip_files', [old_skip_entry(attachment, FORUM_ID)])

    for _run in range(2):
        sync(*configured)
        assert '2.pdf' not in names(workdir)
        store_instance_id(configured, MODULE_ID, FORUM_ID)


def test_skip_entry_that_another_forum_can_have_does_not_hide_a_file(fake_moodle, configured, workdir):
    fake_moodle.add_course(101, 'Linear Algebra', [])
    show_on_course_page(fake_moodle, (20, 'forum'))
    add_forums(fake_moodle, (5, 20), (20, 30))
    [intro] = [
        file
        for file in changed_files(preview(*configured)[0])
        if file.module_id == 20 and file.content_filename == 'Forum intro'
    ]
    configured[0].set_property('always_skip_files', [old_skip_entry(intro, 20)])

    changes, _ = sync(*configured)

    assert [file.module_id for file in changed_files(changes) if file.content_filename == 'Forum intro'] == [30]


def test_course_that_excludes_the_old_section_id_still_gets_no_such_activity(fake_moodle, configured, forum, workdir):
    configured[0].set_property('options_of_courses', {'101': {'excluded_sections': [-1]}})

    sync(*configured)

    assert not list(workdir.rglob('*.pdf'))


def test_unread_submission_of_an_old_archive_is_not_reported_as_deleted(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_submissions=True)
    fake_moodle.add_course(101, 'Linear Algebra', [])
    fake_moodle.ws['mod_assign_get_assignments'] = {
        'courses': [{'id': 101, 'assignments': [{'id': 2, 'cmid': 602, 'name': 'Task', 'intro': ''}]}]
    }
    fake_moodle.ws['mod_assign_get_submissions'] = {'assignments': []}
    file = {
        'filename': 'solution.pdf',
        'filepath': '/',
        'filesize': len(PDF),
        'timemodified': CREATED,
        'fileurl': fake_moodle.add_file('45/assignsubmission_file/submission_files/9/solution.pdf', PDF),
    }
    submission = {
        'id': 9,
        'timemodified': CREATED,
        'plugins': [{'type': 'file', 'name': 'File', 'fileareas': [{'area': 'submission_files', 'files': [file]}]}],
    }
    fake_moodle.ws['mod_assign_get_submission_status'] = {'lastattempt': {'submission': submission}}
    changes, _ = sync(*configured)
    assert 'solution.pdf' in [file.content_filename for file in changed_files(changes)]
    execute(configured, 'DROP TABLE remembered_answers;')
    store_instance_id(configured, 602, 2)
    fake_moodle.ws['mod_assign_get_submission_status'] = moodle_error('x', 'x')

    assert_nothing_happens(fake_moodle, configured)
