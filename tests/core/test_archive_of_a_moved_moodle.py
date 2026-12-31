"""After a login at the new address of a Moodle, nothing known arrives again, and no view is logged again."""

import asyncio
import contextlib
import sqlite3
import threading
from contextlib import contextmanager, nullcontext

import pytest
from werkzeug import Response

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.cookie_handler import CookieHandler
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.remembered_answers import RememberedAnswers
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import resource_module, section
from tests.fake_web_login import PUBLIC_CONFIG
from tests.moved_moodle import many_names

HTTP, HTTPS = 'http://moodle.uni.example:{http_port}', 'https://moodle.uni.example:{https_port}'
NEW = 'http://learn.uni.example:{http_port}'
NEWEST = 'http://campus.uni.example:{http_port}'
MOVES = {
    'another name': (HTTP, NEW),
    'a much longer name': (HTTP, 'http://learning.management.new-uni.example:{http_port}'),
    'www': (HTTP, 'http://www.moodle.uni.example:{http_port}'),
    'encryption': (HTTP, HTTPS),
}
NAME_OF_NOTE = 'former addresses'
LOGGING_FUNCTIONS = (
    'mod_assign_get_submission_status',
    'mod_lesson_get_page_data',
    'mod_quiz_get_quizzes_by_courses',
)
CHANGED_AT = 1_700_000_000
ESSAY = '60/assignsubmission_file/submission_files/1/essay.pdf'
OPTIONS = {
    'download_submissions': True,
    'download_lessons': True,
    'download_descriptions': True,
    'download_links_in_descriptions': True,
    'download_calendars': True,
    'download_forums': True,
    'userid': 7,
}


@pytest.fixture
def names(monkeypatch):
    with many_names(monkeypatch) as names:
        names.are_running = False
        yield names


def lead(names, *sites, to):
    "Their servers tell that the Moodle is at another address now."
    for site in sites:
        names.public_config_of[site.base_url.rstrip('/')] = {'wwwroot': to.base_url.rstrip('/')}


def text_with_addresses(site, base=None):
    "@param base: The address that somebody has typed into the text, that of the site if it is None"
    base = base or site.base_url
    picture = site.add_file('50/mod_label/intro/pic.png', b'picture').replace(site.base_url, base)
    quoted = base.replace(':', '%3A').replace('/', '%2F')
    return (
        f'<p>Welcome</p><img src="{picture}"><a href="{base}mod/quiz/view.php?id=9">Quiz</a>'
        f'<a href="https://other.example/x">Other</a>'
        f'<iframe src="{base}h5p/embed.php?url={quoted}pluginfile.php"></iframe>'
    )


def fill(site, essay='Essay', text=None, notes_time=1):
    "One activity of each kind whose texts, links or files have the address of the Moodle"
    text = text or text_with_addresses(site)
    essay_file = {'filename': 'essay.pdf', 'filepath': '/', 'filesize': 5, 'timemodified': 1}
    essay_file['fileurl'] = site.add_file(ESSAY, b'essay')
    plugins = [{'type': 'file', 'fileareas': [{'area': 'submission_files', 'files': [essay_file]}]}]
    notes = site.add_file('11/mod_resource/content/1/notes.pdf', b'%PDF-1.4 notes')
    site.add_course(
        101,
        'Algebra',
        [
            section(
                11,
                'Week 1',
                [
                    resource_module(501, 'Notes', notes, 'notes.pdf', 14, notes_time),
                    {'id': 502, 'name': 'Hint', 'modname': 'label', 'description': text},
                    {'id': 503, 'name': essay, 'modname': 'assign'},
                    {'id': 504, 'name': 'Vectors', 'modname': 'lesson'},
                    {'id': 505, 'name': 'Reading', 'modname': 'page'},
                    {'id': 506, 'name': 'Questions', 'modname': 'forum'},
                    {'id': 507, 'name': 'Exam', 'modname': 'quiz'},
                ],
            )
            | {'summary': f'<a href="{site.base_url}course/view.php?id=101">All</a>'}
        ],
    )
    site.ws['mod_assign_get_assignments'] = {
        'courses': [{'id': 101, 'assignments': [{'id': 3, 'cmid': 503, 'name': essay, 'intro': text}]}]
    }
    site.ws['mod_assign_get_submissions'] = {'assignments': []}
    site.ws['mod_assign_get_submission_status'] = {
        'lastattempt': {'submission': {'plugins': plugins}, 'gradingstatus': 'graded'},
        'feedback': {
            'gradefordisplay': f'<img src="{site.base_url}pix/x.png">9',
            'gradeddate': CHANGED_AT,
            'plugins': [],
        },
    }
    site.ws['mod_lesson_get_lessons_by_courses'] = {
        'lessons': [{'id': 4, 'course': 101, 'coursemodule': 504, 'name': 'Vectors', 'intro': ''}]
    }
    site.ws['mod_lesson_get_lesson_access_information'] = {'attemptscount': 0}
    site.ws['mod_lesson_get_content_pages_viewed'] = {'pages': []}
    site.ws['mod_lesson_get_questions_attempts'] = {'attempts': [{'pageid': 1}]}
    page = {'id': 1, 'lessonid': 4, 'qtype': 20, 'timemodified': CHANGED_AT}
    site.ws['mod_lesson_get_user_attempt'] = {
        'answerpages': [{'page': page}],
        'userstats': {'completed': CHANGED_AT, 'gradeinfo': {'earned': 5, 'total': 10}},
    }
    site.ws['mod_lesson_get_page_data'] = {'page': page, 'contentfiles': [], 'pagecontent': text}
    site.ws['mod_page_get_pages_by_courses'] = {
        'pages': [{'id': 5, 'course': 101, 'coursemodule': 505, 'name': 'Reading', 'content': text, 'timemodified': 1}]
    }
    site.ws['mod_forum_get_forums_by_courses'] = [
        {'id': 6, 'course': 101, 'cmid': 506, 'name': 'Questions', 'intro': text}
    ]
    site.ws['mod_forum_get_forum_discussions'] = {'discussions': []}
    # Without `hasquestions`, like a quiz that needs the Safe Exam Browser
    site.ws['mod_quiz_get_quizzes_by_courses'] = {
        'quizzes': [{'id': 8, 'course': 101, 'coursemodule': 507, 'name': 'Exam', 'intro': text}]
    }
    site.ws['mod_quiz_get_user_attempts'] = site.ws['mod_quiz_get_user_quiz_attempts'] = {'attempts': []}
    event = {
        'id': 1,
        'name': 'Exam',
        'courseid': 101,
        'timestart': CHANGED_AT,
        'timemodified': 1,
        'description': text,
    }
    site.ws['core_calendar_get_calendar_events'] = {'events': [event]}
    return site


@pytest.fixture(params=MOVES)
def move(request, names):
    "The old site with its content, and the same Moodle at its new address"
    old, new = (names.address(template) for template in MOVES[request.param])
    old, new = fill(names.add_moodle(old)), names.add_moodle(new)
    lead(names, old, to=new)
    return old, new


@pytest.fixture
def renamed(names):
    old, new = fill(names.add_moodle(names.address(HTTP))), names.add_moodle(names.address(NEW))
    lead(names, old, to=new)
    return old, new


def configure(workdir, site, **changes):
    is_http = site.base_url.startswith('http://')
    config, opts = load_configured(workdir, site, **OPTIONS | {'use_http': is_http} | changes)
    opts.skip_cert_verify = True
    return config, opts


def views(site):
    return [call['wsfunction'] for call in site.calls if call['wsfunction'] in LOGGING_FUNCTIONS]


def views_of_activities(site):
    "Without the list of quizzes, which is also asked for after other quizzes are visible"
    return [function for function in views(site) if function != 'mod_quiz_get_quizzes_by_courses']


def requests_for_more_than_the_public_config(names, site):
    return [text for text in names.received_at(site.base_url.rstrip('/')) if not text.startswith(PUBLIC_CONFIG)]


def describe(changes):
    return [(file.content_type, file.content_filename, file.deleted, file.modified) for file in changed_files(changes)]


@pytest.mark.parametrize('answer_of_old_address', ['new address', 'redirect'])
def test_nothing_that_is_known_arrives_again(workdir, move, names, answer_of_old_address):
    old, new = move
    old_address, new_address = (site.base_url.rstrip('/') for site in move)
    first, _ = sync(*configure(workdir, old))
    files = [path for path in workdir.rglob('*') if path.is_file() and path.suffix not in ('.db', '.json')]
    before = {path: path.read_bytes() for path in files}
    assert len(describe(first)) > 10
    assert sorted(views(old)) == sorted(LOGGING_FUNCTIONS)
    fill(new)
    if answer_of_old_address == 'redirect':
        names.target_of[old_address] = new_address

    for _run in range(2):
        changes, failed = sync(*configure(workdir, new))

        assert (describe(changes), failed) == ([], [])
    assert new.downloads == []
    assert views(new) == []
    assert {path: path.read_bytes() for path in files} == before


def test_texts_that_keep_the_old_address_bring_nothing(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new, text=text_with_addresses(new, base=old.base_url))

    changes, failed = sync(*configure(workdir, new))

    assert (describe(changes), failed) == ([], [])


@pytest.mark.parametrize('path', ['9000/course/section/21/pic2.png', '9000/block_html/content/pic2.png'])
@pytest.mark.parametrize('place', ['section', 'label'])
def test_a_picture_that_no_activity_lists_is_not_deleted_if_its_text_keeps_the_old_address(workdir, names, path, place):
    first, second, third = (names.add_moodle(names.address(template)) for template in (HTTP, NEW, NEWEST))

    def show_picture(site):
        address = fill(site).add_file(path, b'picture').replace(site.base_url, first.base_url)
        section_or_label = (
            site.course_contents[101][0] if place == 'section' else site.course_contents[101][0]['modules'][1]
        )
        section_or_label['summary' if place == 'section' else 'description'] = f'<img src="{address}">'

    for site in (first, second, third):
        show_picture(site)
    changes, _ = sync(*configure(workdir, first))
    assert ('embedded_file', 'pic2.png', False, False) in describe(changes)

    for site in (second, second, third, first):
        changes, failed = sync(*configure(workdir, site))
        assert (describe(changes), failed) == ([], [])


def test_what_changes_after_the_move_arrives_once(workdir, move):
    old, new = move
    sync(*configure(workdir, old))
    fill(new)
    sync(*configure(workdir, new))
    label = new.course_contents[101][0]['modules'][1]
    label['description'] = label['description'].replace('Welcome', 'Hello')
    new.report_change(503, 'submissions')

    changes, _ = sync(*configure(workdir, new))
    seen = views(new)
    new.changes.clear()
    again, _ = sync(*configure(workdir, new))

    assert describe(changes) == [('description', 'Hint', False, True)]
    assert seen == ['mod_assign_get_submission_status']
    assert describe(again) == []
    assert views(new) == seen


def test_after_a_move_back_the_newest_answers_count(workdir, renamed, names):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)
    new.report_change(503, 'submissions')
    sync(*configure(workdir, new))
    assert views(new) == ['mod_assign_get_submission_status']
    old.calls.clear()
    # The answer of the new address includes this change, the one of the old address does not.
    old.changes = {503: {'submissions': 1}}
    age_answers_of(workdir, old)
    lead(names, new, to=old)

    changes, _ = sync(*configure(workdir, old))

    assert describe(changes) == []
    assert views(old) == []


def test_what_was_proven_once_stays_known_without_the_files(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)
    sync(*configure(workdir, new))
    # The teacher replaces the only file that proves it.
    changed = new.add_file('11/mod_resource/content/2/notes.pdf', b'%PDF-1.4 other')
    modules = new.course_contents[101][0]['modules']
    modules[0] = resource_module(501, 'Notes', changed, 'notes.pdf', 14, 2)
    sync(*configure(workdir, new))

    changes, _ = sync(*configure(workdir, new))

    assert describe(changes) == []
    assert views(new) == []


def age_answers_of(workdir, site):
    database = StateRecorder(*configure(workdir, site))
    with database._transaction() as cursor:
        cursor.execute(
            'UPDATE remembered_answers SET includes_changes_until = 0 WHERE site_url = ? AND request LIKE ?;',
            (site.base_url, '%assign%'),
        )


def test_a_file_of_a_remembered_answer_comes_from_the_new_address(workdir, move, names):
    old, new = move
    old.file_errors[ESSAY] = Response('Broken', status=500)
    _, failed = sync(*configure(workdir, old))
    assert len(failed) == 1
    fill(new)
    names.received.clear()

    _, failed = sync(*configure(workdir, new))

    assert failed == []
    assert new.downloads == [f'/webservice/pluginfile.php/{ESSAY}']
    assert requests_for_more_than_the_public_config(names, old) == []
    assert views(new) == []


def test_a_skipped_link_that_the_user_restores_is_asked_for_at_the_new_address(workdir, renamed, monkeypatch):
    old, new = renamed
    monkeypatch.setattr(CookieHandler, 'check_and_fetch_cookies', lambda *_: True)
    sync(*configure(workdir, old))
    fill(new)
    name = f'{old.base_url}pix/x.png'
    skipped = [f'101::503::description-url::/submissions/::{name}']
    config, opts = configure(workdir, new, download_also_with_cookie=True, always_skip_files=skipped)

    changes = asyncio.run(
        MoodleService(config, opts).fetch_state(StateRecorder(config, opts), keep_always_skipped=True)
    )

    [address] = [file.content_fileurl for file in changed_files(changes) if file.content_filename == name]
    assert address == f'{new.base_url}pix/x.png'


# --- Several moves ---


@pytest.mark.parametrize('second', [NEW, HTTPS], ids=['another name', 'encryption'])
def test_after_two_moves_the_answers_and_texts_of_the_second_address_count(workdir, names, second):
    first, second, third = (names.add_moodle(names.address(template)) for template in (HTTP, second, NEWEST))
    lead(names, first, to=second)
    sync(*configure(workdir, fill(first)))
    changed_text = text_with_addresses(second).replace('Welcome', 'Hello')
    fill(second, text=changed_text)
    second.report_change(503, 'submissions')
    changes, _ = sync(*configure(workdir, second))
    assert ('description', 'Hint', False, True) in describe(changes)
    assert views(second) == ['mod_assign_get_submission_status']
    fill(third, text=text_with_addresses(third).replace('Welcome', 'Hello'))
    third.changes = {503: {'submissions': 1}}
    age_answers_of(workdir, first)
    lead(names, second, to=third)

    changes, failed = sync(*configure(workdir, third))

    assert (describe(changes), failed) == ([], [])
    assert views(third) == []


def test_a_new_name_during_the_move_logs_nothing(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new).course_contents[101][0]['modules'][1]['name'] = 'Another name'

    sync(*configure(workdir, new))

    assert views(new) == []


@pytest.mark.parametrize('has_file', [True, False], ids=['file handed in', 'nothing handed in'])
def test_activities_that_are_hidden_during_the_first_run_log_nothing_later(workdir, renamed, has_file):
    old, new = renamed
    for site in renamed:
        fill(site)
        if not has_file:
            site.ws['mod_assign_get_submission_status']['lastattempt']['submission']['plugins'] = []
    sync(*configure(workdir, old))
    # Nothing newer is listed that could prove them.
    with hidden_after_the_notes(new):
        for _run in range(2):
            sync(*configure(workdir, new))

    sync(*configure(workdir, new))

    assert views_of_activities(new) == []


@contextmanager
def hidden_after_the_notes(site):
    modules, answers = list(site.course_contents[101][0]['modules']), dict(site.ws)
    del site.course_contents[101][0]['modules'][1:]
    site.ws['mod_assign_get_assignments'] = {'courses': []}
    site.ws['mod_lesson_get_lessons_by_courses'] = {'lessons': []}
    site.ws['mod_quiz_get_quizzes_by_courses'] = {'quizzes': []}
    yield
    site.course_contents[101][0]['modules'][:] = modules
    site.ws.update(answers)


@pytest.mark.parametrize('name', ['Room', 'Another room'])
def test_a_course_that_is_listed_much_later_logs_nothing(workdir, renamed, name):
    old, new = renamed

    def add_second_course(site, name):
        label = {'id': 700, 'name': name, 'modname': 'label', 'description': 'Room 5'}
        site.add_course(102, 'Biology', [section(21, 'Week 1', [label])])

    add_second_course(old, 'Room')
    sync(*configure(workdir, old))
    fill(new)
    for _run in range(3):
        sync(*configure(workdir, new))
    add_second_course(new, name)

    sync(*configure(workdir, new))

    assert views_of_activities(new) == []


def test_a_stopped_first_run_changes_nothing_for_the_next_one(workdir, renamed, monkeypatch):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)
    with monkeypatch.context() as patch:
        patch.setattr(RememberedAnswers, 'finish_sync', raise_interrupt)
        with pytest.raises(KeyboardInterrupt):
            sync(*configure(workdir, new))

    changes, _ = sync(*configure(workdir, new))

    assert describe(changes) == []
    assert views(new) == []


async def raise_interrupt(_answers):
    raise KeyboardInterrupt


def test_the_log_tells_once_that_old_answers_are_used(workdir, renamed, caplog):
    caplog.set_level('INFO')
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)

    told = []
    for _run in range(2):
        caplog.clear()
        sync(*configure(workdir, new))
        told.append('The old address of your Moodle leads to the new one' in caplog.text)

    assert told == [True, False]


# --- What failed before the move ---


ATTACHMENT = '70/mod_forum/attachment/21/plan.pdf'


def add_post(site):
    attachment = {
        'filename': 'plan.pdf',
        'filepath': '/',
        'filesize': 4,
        'timemodified': CHANGED_AT,
        'url': site.add_file(ATTACHMENT, b'plan'),
    }
    post = {
        'id': 21,
        'subject': 'Plan',
        'message': 'See the plan',
        'author': {'id': 9, 'fullname': 'Kim'},
        'timecreated': CHANGED_AT,
        'attachments': [attachment],
    }
    discussion = {'id': 1, 'discussion': 20, 'name': 'Plan', 'subject': 'Plan', 'created': CHANGED_AT}
    discussion |= {'timemodified': CHANGED_AT, 'numreplies': 0, 'timestart': 0}
    site.ws['mod_forum_get_forum_discussions'] = {'discussions': [discussion]}
    site.ws['mod_forum_get_discussion_posts'] = {'posts': [post]}


def test_a_file_of_a_forum_that_failed_before_the_move_arrives_after_it(workdir, renamed, names, caplog):
    old, new = renamed
    add_post(old)
    old.file_errors[ATTACHMENT] = Response('Broken', status=500)
    _, failed = sync(*configure(workdir, old))
    assert [task.file.content_filename for task in failed] == ['plan.pdf']
    fill(new)
    new.add_file(ATTACHMENT, b'plan')
    names.received.clear()

    _, failed = sync(*configure(workdir, new))

    assert failed == []
    assert new.downloads == [f'/webservice/pluginfile.php/{ATTACHMENT}']
    assert requests_for_more_than_the_public_config(names, old) == []
    assert 'on another site' not in caplog.text


def test_a_file_that_failed_at_another_moodle_is_not_asked_for(workdir, renamed, caplog):
    old, other = renamed
    add_post(old)
    old.file_errors[ATTACHMENT] = Response('Broken', status=500)
    sync(*configure(workdir, old))
    fill(other, notes_time=2)
    other.add_file(ATTACHMENT, b'of somebody else')

    sync(*configure(workdir, other))

    assert not any(ATTACHMENT in path for path in other.downloads)
    assert '1 files of earlier runs are skipped' in caplog.text
    assert '--full-sync' in caplog.text


# --- Another Moodle in the same folder ---


def test_another_moodle_with_the_same_ids_gets_its_own_answers(workdir, renamed):
    old, other = renamed
    sync(*configure(workdir, old))
    fill(other, notes_time=2)

    sync(*configure(workdir, other))

    assert sorted(views(other)) == sorted(LOGGING_FUNCTIONS)


def become_a_copy(site):
    "It has the notes of the time before the copy. Then it got other activities than the original, with the same ids."
    for module in site.course_contents[101][0]['modules'][1:]:
        module['name'] = f'{module["name"]} of the copy'
    for quiz in site.ws['mod_quiz_get_quizzes_by_courses']['quizzes']:
        quiz['name'] += ' of the copy'


def test_new_activities_of_a_copy_get_their_own_answers(workdir, renamed):
    old, copied = renamed
    sync(*configure(workdir, old))
    become_a_copy(fill(copied))

    sync(*configure(workdir, copied))
    assert sorted(views(copied)) == sorted(LOGGING_FUNCTIONS)

    copied.calls.clear()
    sync(*configure(workdir, copied))
    assert views(copied) == []


def test_a_move_after_a_copy_logs_nothing(workdir, names):
    original, copied, moved = (names.add_moodle(names.address(template)) for template in (HTTP, NEW, NEWEST))
    sync(*configure(workdir, fill(original)))
    become_a_copy(fill(copied))
    names.let_run(original)
    lead(names, copied, to=moved)
    for _run in range(2):
        sync(*configure(workdir, copied))
    become_a_copy(fill(moved))

    changes, _ = sync(*configure(workdir, moved))

    assert describe(changes) == []
    assert views(moved) == []


def test_a_new_quiz_of_a_copy_gets_its_own_introduction(workdir, renamed, names):
    old, copied = renamed
    names.public_config_of.clear()
    for site, name in ((old, 'Exam of A'), (copied, 'Exam of B')):
        fill(site)
        site.course_contents[101][0]['modules'][-1]['name'] = name
        site.ws['mod_quiz_get_quizzes_by_courses']['quizzes'][0] |= {'name': name, 'intro': f'Read this, {name}'}
    sync(*configure(workdir, old, download_descriptions=False, download_links_in_descriptions=False))

    changes, _ = sync(*configure(workdir, copied))

    texts = [file.text_content for file in changed_files(changes) if file.module_name == 'Exam of B']
    assert 'Read this, Exam of B' in texts
    assert not any('Exam of A' in str(text) for text in texts)


def add_activities(site, *modules, course_id=101):
    if course_id not in site.course_contents:
        site.add_course(course_id, 'Biology', [section(21, 'Week 1', [])])
    site.course_contents[course_id][0]['modules'] += modules


def add_assignment(site, name, file_name):
    add_activities(site, {'id': 610, 'name': name, 'modname': 'assign'})
    assignment = {'id': 610, 'cmid': 610, 'name': name, 'intro': f'Task of {name}'}
    site.ws['mod_assign_get_assignments']['courses'][0]['assignments'].append(assignment)
    file = {'filename': file_name, 'filepath': '/', 'filesize': 5, 'timemodified': 1}
    file['fileurl'] = site.add_file(f'{file_name}/assignsubmission_file/submission_files/1/{file_name}', b'essay')
    plugins = [{'type': 'file', 'fileareas': [{'area': 'submission_files', 'files': [file]}]}]
    of_this = {'lastattempt': {'submission': {'plugins': plugins}, 'gradingstatus': 'notgraded'}, 'feedback': {}}
    of_others = site.ws['mod_assign_get_submission_status']
    site.ws['mod_assign_get_submission_status'] = lambda data: (
        of_this if str(data.get('assignid')) == '610' else of_others
    )


def views_at_every_turn(workdir, sites):
    seen = []
    for site in sites:
        site.calls.clear()
        sync(*configure(workdir, site))
        seen.append(sorted(views_of_activities(site)))
    return seen


@pytest.fixture
def original_and_copy(renamed, names):
    "Both run. Each got another assignment with the same id after the copy."
    original, copied = renamed
    add_assignment(original, 'Essay of the original', 'original.pdf')
    add_assignment(fill(copied), 'Essay of the copy', 'copy.pdf')
    names.let_run(original, copied)
    return original, copied


def test_an_original_and_its_copy_get_their_own_answers_by_turns(workdir, original_and_copy):
    original, copied = original_and_copy
    first_two_turns = views_at_every_turn(workdir, original_and_copy)
    assert [len(seen) for seen in first_two_turns] == [3, 3]

    assert views_at_every_turn(workdir, original_and_copy * 2) == [[]] * 4


@pytest.mark.parametrize('kind', ['forum', 'label'])
def test_a_text_that_only_the_copy_has_changes_nothing_for_the_original(workdir, names, original_and_copy, kind):
    original, copied = original_and_copy
    original.ws['mod_assign_get_assignments']['courses'][0]['assignments'].pop()
    del original.course_contents[101][0]['modules'][-1]
    add_assignment(moved := fill(names.add_moodle(names.address(NEWEST))), 'Essay of the copy', 'copy.pdf')
    for site in (copied, moved):
        add_activities(site, {'id': 700, 'name': 'Talk', 'modname': kind, 'description': 'Talk here'})
        if kind == 'forum':
            talk = {'id': 77, 'course': 101, 'cmid': 700, 'name': 'Talk', 'intro': 'Talk here'}
            site.ws['mod_forum_get_forums_by_courses'].append(talk)
    views_at_every_turn(workdir, (original, copied, original))
    names.target_of[copied.base_url.rstrip('/')] = moved.base_url.rstrip('/')
    names.let_run(moved)
    assert views_at_every_turn(workdir, (moved,)) == [[]]
    add_assignment(original, 'Essay of the original', 'original.pdf')

    changes, _ = sync(*configure(workdir, original))

    assert ('submission_file', 'original.pdf', False, False) in describe(changes)


@pytest.mark.parametrize('is_stopped', [True, False], ids=['stopped', 'preview'])
def test_a_run_at_the_copy_that_saves_nothing_changes_nothing_for_the_original(
    workdir, original_and_copy, is_stopped, monkeypatch
):
    original, copied = original_and_copy
    sync(*configure(workdir, original))
    config, opts = configure(workdir, copied)
    with monkeypatch.context() as patch:
        if is_stopped:
            patch.setattr(RememberedAnswers, 'finish_sync', raise_interrupt)
        with pytest.raises(KeyboardInterrupt) if is_stopped else nullcontext():
            asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts)))

    changes, _ = sync(*configure(workdir, original))

    assert describe(changes) == []


SILENT = Response('Broken', status=502)


@pytest.mark.parametrize('answer', [SILENT, Response('<html>University</html>'), {}], ids=['silent', 'website', 'odd'])
def test_a_move_logs_each_view_once_more_if_the_old_address_does_not_lead_to_the_new_one(
    workdir, renamed, names, answer
):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)
    names.public_config_of[old.base_url.rstrip('/')] = answer
    changes, failed = sync(*configure(workdir, new))
    assert (describe(changes), failed) == ([], [])
    assert sorted(views(new)) == sorted(LOGGING_FUNCTIONS)
    new.calls.clear()
    names.received.clear()

    changes, _ = sync(*configure(workdir, new))

    assert (describe(changes), views(new)) == ([], [])
    assert names.received_at(old.base_url.rstrip('/')) == []


def test_a_move_between_schemes_needs_no_answer_of_the_old_address(workdir, names):
    old, new = (names.add_moodle(names.address(template)) for template in MOVES['www'])
    sync(*configure(workdir, fill(old)))
    fill(new)

    changes, _ = sync(*configure(workdir, new))

    assert (describe(changes), views(new)) == ([], [])


@pytest.fixture
def same_essay_everywhere(names):
    "An original, its copy and a third address. An assignment that came after the copy has the same id and name."
    sites = [fill(names.add_moodle(names.address(template))) for template in (HTTP, NEW, NEWEST)]
    names.public_config_of.clear()
    return sites


def archived_submission(workdir):
    with contextlib.closing(sqlite3.connect(workdir / 'moodle_state.db')) as database:
        rows = database.execute(
            "SELECT content_filename FROM files WHERE module_id = 610 AND content_type = 'submission_file'"
            ' AND deleted = 0 AND modified = 0 AND moved = 0'
        )
        return [name for (name,) in rows]


@pytest.mark.parametrize('moved', ['original', 'copy'])
@pytest.mark.parametrize('last', ['original', 'copy'])
def test_the_submission_of_an_original_and_its_copy_are_never_mixed_up_if_the_old_addresses_are_silent(
    workdir, names, same_essay_everywhere, moved, last
):
    original, copied, new = same_essay_everywhere
    add_assignment(original, 'Essay', 'original.pdf')
    add_assignment(copied, 'Essay', 'copy.pdf')
    add_assignment(new, 'Essay', f'{moved}.pdf')
    names.let_run(original, copied)
    for site in (original, copied, original) if last == 'original' else (original, copied):
        sync(*configure(workdir, site))
    names.public_config_of.clear()

    for _run in range(2):
        sync(*configure(workdir, new))

        assert archived_submission(workdir) == [f'{moved}.pdf']


def test_two_moodles_stay_two_after_the_original_got_a_new_name(workdir, names, same_essay_everywhere):
    original, copied, new = same_essay_everywhere
    names.let_run(original, copied)
    for site in (original, copied):
        sync(*configure(workdir, site))
    lead(names, original, to=new)
    add_assignment(new, 'Essay', 'original.pdf')
    sync(*configure(workdir, new))
    add_assignment(copied, 'Essay', 'copy.pdf')
    names.public_config_of.clear()

    sync(*configure(workdir, copied))

    assert archived_submission(workdir) == ['copy.pdf']


def test_an_original_that_leads_to_a_third_address_is_not_the_copy(workdir, names, same_essay_everywhere):
    original, copied, new = same_essay_everywhere
    add_assignment(original, 'Essay', 'original.pdf')
    add_assignment(copied, 'Essay', 'copy.pdf')
    names.public_config_of[original.base_url.rstrip('/')] = {'error': 'x', 'errorcode': 'redirecterrordetected'}
    original.web_login.redirects['/login/index.php'] = f'{new.base_url}login/index.php'
    sync(*configure(workdir, original))

    sync(*configure(workdir, copied))

    assert archived_submission(workdir) == ['copy.pdf']


@pytest.mark.parametrize('answer_of_original', ['silent', 'leads to the copy'])
@pytest.mark.parametrize('first_run', ['call fails', 'submissions are off'])
def test_a_copy_gets_its_own_submission_although_the_first_run_did_not_read_it(
    workdir, original_and_copy, names, first_run, answer_of_original
):
    original, copied = original_and_copy
    names.public_config_of.clear()
    if answer_of_original == 'leads to the copy':
        lead(names, original, to=copied)
    sync(*configure(workdir, original))
    answer = copied.ws['mod_assign_get_submission_status']
    if first_run == 'call fails':
        copied.ws['mod_assign_get_submission_status'] = {'exception': 'x', 'errorcode': 'x', 'message': 'x'}
    sync(*configure(workdir, copied, download_submissions=first_run == 'call fails'))
    copied.ws['mod_assign_get_submission_status'] = answer

    sync(*configure(workdir, copied))

    assert archived_submission(workdir) == ['copy.pdf']


def test_a_move_while_the_old_moodle_still_runs_logs_each_view_once_more_and_never_again(workdir, renamed, names):
    old, new = renamed
    fill(new)
    names.let_run(old, new)
    sync(*configure(workdir, old))

    changes, failed = sync(*configure(workdir, new))
    assert failed == []
    assert not any(name == 'notes.pdf' for _, name, *_ in describe(changes))
    assert sorted(views(new)) == sorted(LOGGING_FUNCTIONS)

    names.public_config_of.clear()
    new.calls.clear()
    for _run in range(2):
        changes, _ = sync(*configure(workdir, new))
        assert (describe(changes), views(new)) == ([], [])


def test_a_former_address_that_another_moodle_got_later_is_another_moodle(workdir, renamed, names):
    old, new = renamed
    sync(*configure(workdir, old))
    sync(*configure(workdir, fill(new)))
    names.let_run(old, new)

    sync(*configure(workdir, old))
    [note] = [text for text in notes_of(workdir) if new.base_url.rstrip('/') in text]

    assert 'other moodle' in note


def notes_of(workdir):
    with contextlib.closing(sqlite3.connect(workdir / 'moodle_state.db')) as database:
        rows = database.execute('SELECT answer FROM remembered_answers WHERE request = ?', (NAME_OF_NOTE,))
        return [answer for (answer,) in rows]


def test_the_question_has_nothing_of_the_student_and_not_the_new_address(workdir, renamed, names):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)
    names.received.clear()
    config, opts = configure(workdir, new)

    sync(config, opts)

    [question] = names.received_at(old.base_url.rstrip('/'))
    assert question.startswith(PUBLIC_CONFIG)
    assert 'Cookie' not in question
    assert not any(secret in question for secret in (config.get_token(), 'learn.uni.example', 'wstoken'))


def test_a_stop_does_not_wait_for_an_old_address_that_hangs(workdir, renamed, names):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)
    is_asked, may_answer = threading.Event(), threading.Event()

    def hang():
        is_asked.set()
        may_answer.wait(30)
        return Response('{}')

    names.public_config_of[old.base_url.rstrip('/')] = hang
    config, opts = configure(workdir, new)

    async def stop_during_the_question():
        run = asyncio.create_task(MoodleService(config, opts).fetch_state(StateRecorder(config, opts)))
        assert await asyncio.to_thread(is_asked.wait, 30)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run

    try:
        asyncio.run(stop_during_the_question())
        assert not may_answer.is_set()
    finally:
        may_answer.set()


def test_courses_that_are_listed_only_after_the_first_run_at_the_new_address_log_nothing(workdir, renamed):
    def fill_without_a_file_that_proves_the_assignment(site):
        fill(site).ws['mod_assign_get_submission_status']['lastattempt']['submission']['plugins'] = []

    old, new = renamed
    fill_without_a_file_that_proves_the_assignment(old)
    sync(*configure(workdir, old))
    sync(*configure(workdir, new))
    fill_without_a_file_that_proves_the_assignment(new)

    for _run in range(2):
        changes, _ = sync(*configure(workdir, new))

        assert describe(changes) == []
        assert views_of_activities(new) == []


def test_a_change_by_turns_does_not_ask_for_the_quizzes_again(workdir, renamed, names):
    sites = renamed
    names.let_run(*sites)
    for site in sites:
        become_a_copy(fill(site))
        site.course_contents[101][0]['modules'][-1]['name'] = site.base_url
        site.ws['mod_quiz_get_quizzes_by_courses']['quizzes'][0]['name'] = site.base_url
    for _turn in range(2):
        asked = []
        for site in sites:
            site.calls.clear()
            sync(*configure(workdir, site, download_descriptions=False, download_links_in_descriptions=False))
            asked.append('mod_quiz_get_quizzes_by_courses' in views(site))

    assert asked == [False, False]
