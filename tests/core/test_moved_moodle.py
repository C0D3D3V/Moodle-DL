"""A Moodle gets another address. After a login there, nothing known arrives again, and no view is logged again."""

import logging
import sqlite3
from contextlib import closing

import pytest
from werkzeug import Response

from moodle_dl.answer_store import AnswerStore
from moodle_dl.core.login import check_token, is_of_another_account, save_checked_login
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.failures import MovedMoodleError
from moodle_dl.moodle.site_address import replace_address
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import TOKEN, resource_module, section
from tests.moved_moodle import many_names, parse

HOST, HTTPS_HOST = 'http://moodle.uni.example:{http_port}', 'https://moodle.uni.example:{https_port}'
MOVES = {
    'another name': (HOST, 'http://learn.uni.example:{http_port}'),
    'a much longer name': (HOST, 'http://learning.management.new-uni.example:{http_port}'),
    'www': (HOST, 'http://www.moodle.uni.example:{http_port}'),
    'encryption': (HOST, HTTPS_HOST),
}
LOGGING_FUNCTIONS = ('mod_assign_get_submission_status', 'mod_lesson_get_page_data')
OTHER_TOKEN = '0f' * 16
CHANGED_AT = 1_700_000_000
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
        yield names


def fill(site, essay='Essay'):
    "One activity of each kind whose texts, links or files have the address of the Moodle"
    base = site.base_url
    picture = site.add_file('50/mod_label/intro/pic.png', b'picture')
    quoted = base.replace(':', '%3A').replace('/', '%2F')
    text = (
        f'<p>Welcome</p><img src="{picture}"><a href="{base}mod/quiz/view.php?id=9">Quiz</a>'
        f'<a href="https://other.example/x">Other</a>'
        f'<iframe src="{base}h5p/embed.php?url={quoted}pluginfile.php"></iframe>'
    )
    essay_file = {'filename': 'essay.pdf', 'filepath': '/', 'filesize': 5, 'timemodified': 1}
    essay_file['fileurl'] = site.add_file('60/assignsubmission_file/submission_files/1/essay.pdf', b'essay')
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
                    resource_module(501, 'Notes', notes, 'notes.pdf', 14, 1),
                    {'id': 502, 'name': 'Hint', 'modname': 'label', 'description': text},
                    {'id': 503, 'name': essay, 'modname': 'assign'},
                    {'id': 504, 'name': 'Vectors', 'modname': 'lesson'},
                    {'id': 505, 'name': 'Reading', 'modname': 'page'},
                    {'id': 506, 'name': 'Questions', 'modname': 'forum'},
                ],
            )
            | {'summary': f'<a href="{base}course/view.php?id=101">All</a>'}
        ],
    )
    site.ws['mod_assign_get_assignments'] = {
        'courses': [{'id': 101, 'assignments': [{'id': 3, 'cmid': 503, 'name': essay, 'intro': text}]}]
    }
    site.ws['mod_assign_get_submissions'] = {'assignments': []}
    site.ws['mod_assign_get_submission_status'] = {
        'lastattempt': {'submission': {'plugins': plugins}, 'gradingstatus': 'graded'},
        'feedback': {'gradefordisplay': f'<img src="{base}pix/x.png">9', 'gradeddate': CHANGED_AT, 'plugins': []},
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
    event = {'name': 'Exam', 'courseid': 101, 'timestart': CHANGED_AT, 'timemodified': 1, 'description': text}
    site.ws['core_calendar_get_calendar_events'] = {'events': [event]}
    return site


@pytest.fixture(params=MOVES)
def move(request, names):
    "The old site with its content, and the same Moodle at its new address"
    old, new = (names.address(template) for template in MOVES[request.param])
    return fill(names.add_moodle(old)), names.add_moodle(new)


def configure(workdir, site, **changes):
    is_http = site.base_url.startswith('http://')
    config, opts = load_configured(workdir, site, **OPTIONS | {'use_http': is_http} | changes)
    opts.skip_cert_verify = True
    return config, opts


def views(site):
    return [call['wsfunction'] for call in site.calls if call['wsfunction'] in LOGGING_FUNCTIONS]


def describe(changes):
    return [(file.content_type, file.content_filename, file.deleted, file.modified) for file in changed_files(changes)]


def test_nothing_that_is_known_arrives_again(workdir, move):
    old, new = move
    first, _ = sync(*configure(workdir, old))
    files = [path for path in workdir.rglob('*') if path.is_file() and path.suffix not in ('.db', '.json')]
    before = {path: path.read_bytes() for path in files}
    assert len(describe(first)) > 10
    assert len(views(old)) == 2
    fill(new)

    for _run in range(2):
        changes, failed = sync(*configure(workdir, new))

        assert (describe(changes), failed) == ([], [])
    assert new.downloads == []
    assert views(new) == []
    assert {path: path.read_bytes() for path in files} == before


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


def test_a_file_of_a_remembered_answer_comes_from_the_new_address(workdir, move, names):
    old, new = move
    path = '60/assignsubmission_file/submission_files/1/essay.pdf'
    old.file_errors[path] = Response('Broken', status=500)
    _, failed = sync(*configure(workdir, old))
    assert len(failed) == 1
    fill(new)
    names.received.clear()

    _, failed = sync(*configure(workdir, new))

    assert failed == []
    assert new.downloads == [f'/webservice/pluginfile.php/{path}']
    assert names.received_at(old.base_url.rstrip('/')) == []
    assert views(new) == []


# --- Answers ---


def test_the_answers_of_this_site_come_first(tmp_path):
    database = str(tmp_path / 'state.db')
    here, there = (AnswerStore(database, f'https://{name}.example/', 7) for name in ('here', 'there'))
    there.save(1, 'a', {'from': 'there'}, 10, False)
    there.save(1, 'b', {'from': 'https://www.there.example/x and https://there.example.org'}, 20, False)
    here.save(1, 'a', {'from': 'here'}, 30, False)

    here = AnswerStore(database, 'https://here.example/', 7)

    assert here.load(1, 'a').answer == {'from': 'here'}
    assert here.load(1, 'b').answer == {'from': 'https://here.example/x and https://there.example.org'}
    assert here.load_times() == {1: 20}
    assert AnswerStore(database, 'https://here.example/', 8).load(1, 'b') is None
    here.mark_to_be_fetched_again([1])
    assert here.load(1, 'b').must_be_fetched_again
    # It stays usable for another Moodle with a user that has the same id.
    assert not there.load(1, 'a').must_be_fetched_again


def test_an_answer_of_the_old_address_that_is_used_is_not_deleted(tmp_path):
    database = str(tmp_path / 'state.db')
    AnswerStore(database, 'https://old.example/', 7).save(1, 'a', {}, 10, False)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute('UPDATE remembered_answers SET last_used = 0')
    store = AnswerStore(database, 'https://new.example/', 7)

    store.mark_as_used([(1, 'a')])
    store.delete_unused_for(days=1)

    assert store.load(1, 'a') is not None


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('see https://a.example/m/x', 'see http://b.example/x'),
        ('see https://a.example/m.', 'see http://b.example.'),
        ('https%3A%2F%2Fa.example%2Fm%2Fx', 'http%3A%2F%2Fb.example%2Fx'),
        ('https://a.example/more', 'https://a.example/more'),
        ('https://a.example/m-2/x', 'https://a.example/m-2/x'),
    ],
)
def test_only_the_whole_address_is_replaced(text, expected):
    assert replace_address(text, 'https://a.example/m', 'http://b.example') == expected


# --- Whose login it is ---


@pytest.fixture
def moved_session(names, workdir):
    old, new = (names.address(template) for template in MOVES['another name'])
    site, moved = fill(names.add_moodle(old)), fill(names.add_moodle(new))
    config, opts = configure(workdir, site)
    names.target_of = {old: new}
    moved.accepted_tokens.add(OTHER_TOKEN)
    return Session(opts, config), moved


@pytest.mark.parametrize('token', [TOKEN, OTHER_TOKEN])
def test_the_same_user_at_the_new_address_is_no_other_account(names, moved_session, workdir, token):
    session, moved = moved_session
    with pytest.raises(MovedMoodleError):
        run_sync(session, RunControl(), [])
    cookies = workdir / 'Cookies.txt'
    row = 'learn.uni.example\tFALSE\t/\tFALSE\t0\tMoodleSession\tx\n'
    cookies.write_text('# Netscape HTTP Cookie File\n' + row, encoding='utf-8')

    login = check_token(session, parse(moved.base_url), token)
    names.received.clear()

    assert not is_of_another_account(session, login)
    # Only the public settings are asked there, and only without the equal token.
    assert not any(token in text for _, text in names.received)
    assert (names.received == []) is (token == TOKEN)
    save_checked_login(session, login)
    # Nobody can prove whose cookies they are, and new ones cost nothing.
    assert ('MoodleSession' in cookies.read_text(encoding='utf-8')) is (token == TOKEN)
    assert run_sync(session, RunControl(), []) == []


@pytest.mark.parametrize('case', ['no redirect', 'another user', 'leads elsewhere'])
def test_without_evidence_it_is_another_account(names, moved_session, case):
    session, moved = moved_session
    old = names.address(HOST)
    if case == 'no redirect':
        names.target_of = {}
    elif case == 'another user':
        moved.user_id = 8
    else:
        names.target_of[old] = names.address('http://third.uni.example:{http_port}')
        names.add_moodle(names.target_of[old])

    login = check_token(session, parse(moved.base_url), OTHER_TOKEN)

    assert is_of_another_account(session, login)


def test_the_message_of_a_run_names_only_the_new_server(moved_session, caplog):
    session, moved = moved_session
    caplog.set_level(logging.DEBUG)

    with pytest.raises(MovedMoodleError) as error:
        run_sync(session, RunControl(), [])

    assert f'probably at {moved.domain}.' in str(error.value)
    assert TOKEN not in str(error.value) + caplog.text
