"""Missing files are only offered for a new download if the next scan finds them."""

import json
import shutil

import pytest

from moodle_dl.core.archive import delete_old_files, forget_files, load_missing_files
from moodle_dl.core.session import Session
from moodle_dl.types import Course, File
from tests.conftest import changed_files, load_configured, sync
from tests.core.test_sync import add_assignment_with_feedback_and_lesson
from tests.fake_forum import CREATED, Forum
from tests.fake_moodle import resource_module, section
from tests.fake_quiz import SUMMARY, add_quiz, attempt

INTRO = '<p>Read <a href="https://example.com/{}">this</a> first</p>'
OPTIONS = (
    'download_books',
    'download_calendars',
    'download_databases',
    'download_descriptions',
    'download_forums',
    'download_ims_packages',
    'download_lessons',
    'download_links_in_descriptions',
    'download_quizzes',
    'download_submissions',
    'download_workshops',
)
ALL_OPTIONS = dict.fromkeys(OPTIONS, True)


def add_every_activity(fake_moodle):
    "Each activity that has an option, with an intro and with something that only the option brings"
    Forum(fake_moodle, 1)
    ws = fake_moodle.ws
    ws['mod_forum_get_forums_by_courses'][0]['intro'] = INTRO.format('forum')
    add_assignment_with_feedback_and_lesson(fake_moodle)
    ws['mod_assign_get_assignments']['courses'][0]['assignments'][0]['intro'] = INTRO.format('assign')
    rules = fake_moodle.add_file('72/mod_assign/introattachment/0/submissions/rules.pdf', b'%PDF')
    ws['mod_assign_get_assignments']['courses'][0]['assignments'][0]['introattachments'] = [
        {'filename': 'rules.pdf', 'filepath': '/submissions/', 'fileurl': rules}
    ]
    ws['mod_lesson_get_lessons_by_courses']['lessons'][0]['intro'] = INTRO.format('lesson')

    toc = json.dumps([{'title': 'Chapter', 'href': '1/index.html', 'level': 0, 'subitems': []}])
    structure = {'type': 'content', 'filename': 'structure', 'filepath': '/', 'filesize': 0, 'content': toc}
    fake_moodle.course_contents[101][0]['modules'] += [
        {'id': 700, 'name': 'Book', 'modname': 'book', 'contents': [structure]},
        {'id': 701, 'name': 'Quiz', 'modname': 'quiz'},
        {'id': 702, 'name': 'Workshop', 'modname': 'workshop'},
        {'id': 703, 'name': 'Database', 'modname': 'data'},
        # An activity of a plugin whose name only ends like that of another one
        {'id': 704, 'name': 'Notebook', 'modname': 'notebook', 'description': INTRO.format('notebook')},
    ]

    def one(module_id, name):
        return [{'id': 1, 'course': 101, 'coursemodule': module_id, 'name': name, 'intro': INTRO.format(name)}]

    ws['mod_book_get_books_by_courses'] = lambda _form: {'books': one(700, 'Book')}
    ws['mod_quiz_get_quizzes_by_courses'] = lambda _form: {'quizzes': one(701, 'Quiz')}
    ws['mod_quiz_get_user_attempts'] = {'attempts': [{'id': 5, 'state': 'finished', 'timemodified': 1}]}
    ws['mod_quiz_get_attempt_review'] = {'questions': [{'html': '<p>Question</p>'}]}
    ws['mod_workshop_get_workshops_by_courses'] = lambda _form: {
        'workshops': [{**one(702, 'Workshop')[0], 'instructauthors': 'Write', 'conclusion': 'Well done'}]
    }
    ws['mod_workshop_get_submissions'] = lambda _form: {
        'submissions': [{'id': 9, 'title': 'My text', 'content': INTRO.format('submission'), 'timemodified': 1}]
    }
    review = {
        'filename': 'review.pdf',
        'fileurl': fake_moodle.add_file('71/mod_workshop/feedback/1/review.pdf', b'%PDF'),
    }
    ws['mod_workshop_get_reviewer_assessments'] = lambda _form: {
        'assessments': [{'submissionid': 10, 'feedbackauthor': 'Good', 'feedbackattachmentfiles': [dict(review)]}]
    }
    ws['mod_workshop_get_submission'] = {'submission': {'id': 10, 'title': 'Their text', 'content': 'Text'}}
    ws['mod_workshop_get_grades'] = {'assessmentlongstrgrade': '20 / 20', 'submissionlongstrgrade': '80 / 80'}
    ws['mod_data_get_databases_by_courses'] = lambda _form: {'databases': one(703, 'Database')}
    ws['mod_data_get_data_access_information'] = {'timeavailable': True}
    entry_file = {'filename': 'entry.pdf', 'fileurl': fake_moodle.add_file('70/mod_data/content/1/entry.pdf', b'%PDF')}
    ws['mod_data_get_entries'] = lambda _form: {'entries': [{'contents': [{'files': [dict(entry_file)]}]}]}
    ws['core_calendar_get_calendar_events'] = {
        'events': [{'name': 'Exam', 'courseid': 101, 'timestart': CREATED, 'timemodified': 1}]
    }


def add_package(fake_moodle):
    toc = json.dumps([{'title': 'Page', 'href': 'a.html', 'level': 0, 'subitems': []}])
    page = fake_moodle.add_file('705/mod_imscp/content/1/a.html', b'a', 'text/html')
    picture = {'filename': 'a.png', 'fileurl': fake_moodle.add_file('705/mod_imscp/intro/a.png', b'png')}
    contents = [
        {'type': 'content', 'filename': 'structure', 'filepath': '/', 'filesize': 0, 'content': toc},
        {'type': 'file', 'filename': 'a.html', 'filepath': '/', 'filesize': 1, 'fileurl': page},
    ]
    fake_moodle.course_contents[101][0]['modules'].append(
        {'id': 705, 'name': 'Package', 'modname': 'imscp', 'contents': contents}
    )
    entry = {'id': 1, 'course': 101, 'coursemodule': 705, 'name': 'Package', 'intro': INTRO.format('Package')}
    fake_moodle.ws['mod_imscp_get_imscps_by_courses'] = lambda _form: {
        'imscps': [{**entry, 'introfiles': [dict(picture)]}]
    }


@pytest.fixture
def site(fake_moodle):
    add_every_activity(fake_moodle)
    add_package(fake_moodle)
    return fake_moodle


def archive_without_files(folder, site, **options) -> Session:
    "Everything was downloaded, then the files were removed, and then the options were changed."
    config, opts = load_configured(folder, site, **ALL_OPTIONS, download_open_quiz_attempts=True)
    _, failed = sync(config, opts)
    assert failed == []
    for path in folder.iterdir():
        if path.is_dir():
            shutil.rmtree(path)
    config, opts = load_configured(folder, site, **ALL_OPTIONS | options)
    return Session(opts, config)


def places(courses: list[Course]) -> set[tuple[str, str, str]]:
    return {(file.module_modname, file.content_filepath, file.content_filename) for file in changed_files(courses)}


@pytest.mark.parametrize('option', OPTIONS)
def test_only_what_a_sync_would_bring_is_offered(site, workdir, tmp_path, option):
    session = archive_without_files(workdir, site, **{option: False})
    other_folder = tmp_path / 'other'
    other_folder.mkdir()
    config, opts = load_configured(other_folder, site, **ALL_OPTIONS | {option: False})
    brought, _ = sync(config, opts)
    known = places(session.open_database().get_stored_files())

    offered = places(load_missing_files(session))

    assert offered == places(brought)
    assert offered < known


@pytest.mark.parametrize(
    ('options', 'is_offered'),
    [
        ({'download_open_quiz_attempts': True}, True),
        ({}, False),
        ({'options_of_courses': {'101': {'download_open_quiz_attempts': True}}}, True),
    ],
)
def test_the_page_of_an_open_attempt_is_offered_only_with_its_option(workdir, fake_moodle, options, is_offered):
    fake_moodle.add_course(101, 'Algebra', [section(11, 'Week 1', [{'id': 602, 'name': 'Quiz', 'modname': 'quiz'}])])
    add_quiz(fake_moodle, attempt(3, 'inprogress'))
    fake_moodle.ws[SUMMARY] = {'questions': [{'html': '<p>Question</p>'}]}

    session = archive_without_files(workdir, fake_moodle, download_open_quiz_attempts=True)
    config, opts = load_configured(workdir, fake_moodle, **ALL_OPTIONS | options)
    offered = {file.content_filename for file in changed_files(load_missing_files(Session(opts, config)))}

    assert session.open_database().get_stored_files() != []
    assert ('Quiz (attempt 3 inprogress)' in offered) is is_offered


@pytest.mark.parametrize('has_new_name', [False, True])
def test_files_of_a_switched_off_section_are_not_offered(site, workdir, tmp_path, has_new_name):
    slides = site.add_file('80/mod_resource/content/1/slides.pdf', b'%PDF')
    module = resource_module(801, 'Slides', slides, 'slides.pdf', 4, 1)
    site.course_contents[101].append(section(12, 'Week 2', [module]))
    options = {'options_of_courses': {'101': {'excluded_sections': [12]}}}
    session = archive_without_files(workdir, site, **options)
    if has_new_name:
        site.course_contents[101][1]['name'] = 'Limits'
        sync(session.config, session.opts)
    other_folder = tmp_path / 'other'
    other_folder.mkdir()
    brought, _ = sync(*load_configured(other_folder, site, **ALL_OPTIONS | options))
    known = places(session.open_database().get_stored_files())

    offered = places(load_missing_files(session))

    assert offered == places(brought)
    assert known - offered == {('resource', '/', 'slides.pdf')}


def test_a_file_whose_section_is_not_known_is_offered(workdir, fake_moodle):
    config, opts = load_configured(
        workdir, fake_moodle, options_of_courses={'101': {'excluded_sections': [11, 12, -3]}}
    )
    session = Session(opts, config)
    # Older versions did not save the section, and the database has 0 for it.
    file = File(501, 'Week 1', 0, 'Slides', '/', 'slides.pdf', 'https://example.com', 4, 1, 'resource', 'file', False)
    session.open_database().new_file(file, 101, 'Linear Algebra')

    assert len(changed_files(load_missing_files(session))) == 1


def test_excluded_sections_of_a_wrong_type_exclude_nothing(workdir, fake_moodle):
    options = {'options_of_courses': {'101': {'excluded_sections': None}}}
    session = archive_without_files(workdir, fake_moodle, **options)
    known = places(session.open_database().get_stored_files())

    assert places(load_missing_files(session)) == known


@pytest.mark.parametrize('is_on', [True, False])
def test_an_activity_that_logs_a_view_is_offered_only_with_its_option(workdir, fake_moodle, is_on):
    config, opts = load_configured(workdir, fake_moodle, download_lti_and_log_view=is_on)
    session = Session(opts, config)
    video = File(501, 'Week 1', 11, 'Video', '/', 'Video', '', 0, 0, 'cookie_mod-lti', 'cookie_mod', True)
    session.open_database().start_logged_view(video, 101, 'Linear Algebra')

    assert len(changed_files(load_missing_files(session))) == is_on


def test_a_link_is_offered_although_a_switched_off_forum_had_it_first(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, download_forums=False, download_links_in_descriptions=True)
    session = Session(opts, config)
    address = 'https://example.com/slides'
    for module_id, modname, folder in ((5, 'forum', '23-11-14 Task 1'), (6, 'label', '/')):
        place = (module_id, 'Week 1', 11, modname, folder, address, address)
        link = File(*place, 0, 0, f'url-description-{modname}', 'description-url', True)
        session.open_database().new_file(link, 101, 'Linear Algebra')

    offered = changed_files(load_missing_files(session))

    assert [file.module_modname for file in offered] == ['url-description-label']


def test_files_of_courses_that_are_not_chosen_are_not_offered(site, workdir):
    session = archive_without_files(workdir, site, course_filter_mode='whitelist', download_course_ids=[5])

    assert load_missing_files(session) == []


def test_a_file_on_the_disk_is_not_missing(site, workdir):
    session = archive_without_files(workdir, site)
    [file, *others] = changed_files(session.open_database().get_stored_files())
    (workdir / 'Linear Algebra').mkdir()
    file.saved_to = str(workdir / 'Linear Algebra' / 'found.pdf')
    session.open_database().store_new_path(file)
    (workdir / 'Linear Algebra' / 'found.pdf').write_bytes(b'%PDF')

    offered = changed_files(load_missing_files(session))

    assert {entry.file_id for entry in offered} == {entry.file_id for entry in others}


@pytest.mark.parametrize('function', [forget_files, delete_old_files])
@pytest.mark.parametrize('is_file', [True, False])
def test_what_is_no_entry_of_the_database_is_refused_before_anything_happens(site, workdir, function, is_file):
    session = archive_without_files(workdir, site)
    before = places(session.open_database().get_stored_files())
    entry = changed_files(load_missing_files(session))[0]
    wrong = File(1, 'S', 1, 'M', '/', 'a.pdf', '', 1, 1, 'resource', 'file', False) if is_file else 'a.pdf'

    with pytest.raises(ValueError, match='^files must be'):
        function(session, [entry, wrong])

    assert places(session.open_database().get_stored_files()) == before
