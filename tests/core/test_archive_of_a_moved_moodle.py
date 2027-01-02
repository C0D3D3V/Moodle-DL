"""The Moodle has moved, the student has said so, and the archive gets the new address."""

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from contextlib import closing
from pathlib import Path

import pytest
from werkzeug import Response

from moodle_dl import moved_database
from moodle_dl.answer_store import AnswerStore
from moodle_dl.core import moved_moodle
from moodle_dl.core.left_out_courses import find_courses_for_the_hint, find_untold_courses
from moodle_dl.core.login import CheckedLogin, save_checked_login
from moodle_dl.core.moved_moodle import follow_moved_moodle
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import plan_sync
from moodle_dl.database import StateRecorder
from moodle_dl.failures import ArchiveNotMovedError, RunFailureKind, classify_failed_run
from moodle_dl.left_out_courses import LeftOutCourseStore
from moodle_dl.moodle.former_addresses import AddressChange
from moodle_dl.moved_database import change_address, load_former_addresses
from moodle_dl.sqlite_transaction import transaction
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, resource_module, section
from tests.moved_moodle import many_names, parse
from tests.old_databases import interrupt_after_commit
from tests.waiting import LIMIT_SECONDS

HTTP, HTTPS = 'http://moodle.uni.example:{http_port}', 'https://moodle.uni.example:{https_port}'
NEW = 'http://learn.uni.example:{http_port}'
NEWEST = 'http://campus.uni.example:{http_port}'
MOVES = {
    'another name': (HTTP, NEW),
    'a much longer name': (HTTP, 'http://learning.management.new-uni.example:{http_port}'),
    'www': (HTTP, 'http://www.moodle.uni.example:{http_port}'),
    'encryption': (HTTP, HTTPS),
}
LOGGING_FUNCTIONS = (
    'mod_assign_get_submission_status',
    'mod_lesson_get_page_data',
    'mod_quiz_get_quizzes_by_courses',
)
CHANGED_AT = 1_700_000_000
ESSAY = '60/assignsubmission_file/submission_files/1/essay.pdf'
ATTACHMENT = '70/mod_forum/attachment/21/plan.pdf'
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
    old, new = (names.add_moodle(names.address(template)) for template in MOVES[request.param])
    return fill(old), new


@pytest.fixture
def renamed(names):
    return fill(names.add_moodle(names.address(HTTP))), names.add_moodle(names.address(NEW))


def configure(workdir, site, **changes):
    is_http = site.base_url.startswith('http://')
    config, opts = load_configured(workdir, site, **OPTIONS | {'use_http': is_http} | changes)
    opts.skip_cert_verify = True
    return config, opts


def views(site):
    return [call['wsfunction'] for call in site.calls if call['wsfunction'] in LOGGING_FUNCTIONS]


def describe(changes):
    return [(file.content_type, file.content_filename, file.deleted, file.modified) for file in changed_files(changes)]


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


def follow(workdir, old, new, **changes):
    "What the first run after the login does"
    config, opts = configure(workdir, new, moodle_moved_from=old.base_url, **changes)
    is_changed = follow_moved_moodle(Session(opts, config))
    assert 'moodle_moved_from' not in json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    return is_changed


def copies(workdir):
    "Also an unfinished one"
    return sorted(path for path in workdir.glob('moodle_state.*') if not path.name.startswith('moodle_state.db'))


def rows(path):
    "Everything in the database except the notes that only a move leaves"
    with closing(sqlite3.connect(path)) as connection, connection:
        tables = [name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table';")]
        return {
            table: connection.execute(f'SELECT * FROM {table} ORDER BY rowid;').fetchall()
            for table in tables
            if table not in ('former_addresses', 'sqlite_sequence')
        }


def check_that_nothing_is_new(workdir, site):
    site.calls.clear()
    site.downloads.clear()
    for _run in range(2):
        changes, failed = sync(*configure(workdir, site))
        assert (describe(changes), failed) == ([], [])
    assert (site.downloads, views(site)) == ([], [])


@pytest.mark.parametrize('typed', ['new', 'old', 'old, encrypted'])
def test_nothing_that_is_known_arrives_again(workdir, move, names, typed):
    old, new = move
    text = text_with_addresses(old, base=old.base_url.replace('http:', 'https:')) if 'encrypted' in typed else None
    first, _ = sync(*configure(workdir, fill(old, text=text)))
    files = [path for path in workdir.rglob('*') if path.is_file() and path.suffix not in ('.db', '.json')]
    before = {path: path.read_bytes() for path in files}
    assert len(describe(first)) > 10
    assert sorted(views(old)) == sorted(LOGGING_FUNCTIONS)
    fill(new, text=text or (text_with_addresses(new, base=old.base_url) if typed == 'old' else None))
    names.received.clear()

    assert follow(workdir, old, new)

    check_that_nothing_is_new(workdir, new)
    assert names.received_at(old.base_url.rstrip('/')) == []
    assert {path: path.read_bytes() for path in files} == before
    assert len(copies(workdir)) == 1


def test_what_changes_after_the_move_arrives_once(workdir, move):
    old, new = move
    sync(*configure(workdir, old))
    fill(new)
    follow(workdir, old, new)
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


def test_without_the_word_of_the_student_everything_is_as_before(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)

    changes, _ = sync(*configure(workdir, new))

    assert ('description', 'Hint', False, True) in describe(changes)
    assert sorted(views(new)) == sorted(LOGGING_FUNCTIONS)
    assert copies(workdir) == []


def test_the_way_back_gives_the_same_entries(workdir, renamed):
    old, new = renamed
    add_post(old)
    old.file_errors[ATTACHMENT] = Response('Broken', status=500)
    sync(*configure(workdir, old))
    before = rows(workdir / 'moodle_state.db')
    assert before['pending_files']

    follow(workdir, old, new)
    moved = rows(workdir / 'moodle_state.db')
    follow(workdir, new, old)

    assert old.base_url not in json.dumps(moved['files'] + [row[:4] for row in moved['remembered_answers']])
    assert rows(workdir / 'moodle_state.db') == before
    first, second = copies(workdir)
    assert (rows(first), rows(second)) == (before, moved)
    del old.file_errors[ATTACHMENT]
    changes, failed = sync(*configure(workdir, old))
    assert (describe(changes), failed) == ([('forum_file', 'plan.pdf', False, False)], [])


def text_with_links_to_both(old, new):
    "The same page and the same picture at both"
    links = [
        f'<a href="{base}mod/quiz/view.php?id=9">Quiz</a><img src="{base}pluginfile.php/50/mod_label/intro/pic.png">'
        for base in (old.base_url, new.base_url)
    ]
    return ''.join(links)


@pytest.mark.parametrize('is_killed', [False, True])
def test_after_a_wrong_yes_is_taken_back_links_lead_to_the_other_moodle_again(workdir, renamed, monkeypatch, is_killed):
    old, new = renamed
    fill(old, text=text_with_links_to_both(old, new))
    old.add_file('50/mod_label/intro/pic.png', b'picture')
    new.add_file('50/mod_label/intro/pic.png', b'other picture')
    sync(*configure(workdir, old))

    follow(workdir, old, new)
    if is_killed:
        config, opts = configure(workdir, old, moodle_moved_from=new.base_url)
        with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
            patch.setattr('moodle_dl.core.moved_moodle._finish', raise_interrupt)
            follow_moved_moodle(Session(opts, config))
        assert not follow(workdir, new, old)
    else:
        assert follow(workdir, new, old)

    assert load_former_addresses(str(workdir / 'moodle_state.db')) == []
    changes, _ = sync(*configure(workdir, old))
    assert {file.content_type for file in changed_files(changes)} == {'description-url'}
    links = [row['content_fileurl'] for row in current_links(workdir)]
    assert f'{new.base_url}mod/quiz/view.php?id=9' in links
    check_that_nothing_is_new(workdir, old)


def current_links(workdir):
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            "SELECT * FROM files WHERE content_type = 'description-url' AND deleted = 0 AND modified = 0;"
        ).fetchall()


def test_a_move_keeps_what_the_user_knows_about_left_out_courses(workdir, renamed):
    old, new = renamed
    fill(new)
    for site in renamed:
        site.add_course(102, 'Broken', [])
        site.ws['core_course_get_contents'] = lambda form, site=site: (
            moodle_error('codingerror', 'Invalid availability text')
            if form['courseid'] == '102'
            else site.course_contents[int(form['courseid'])]
        )
    config, opts = configure(workdir, old)
    sync(config, opts)
    asyncio.run(plan_sync(Session(opts, config), RunControl()))
    store = LeftOutCourseStore(str(workdir / 'moodle_state.db'))
    store.mark_as_hidden([102])
    store.mark_as_notified([102])
    assert store.load_hidden_ids() == store.load_notified_ids() == {102}

    follow(workdir, old, new)
    config, opts = configure(workdir, new)
    plan = asyncio.run(plan_sync(Session(opts, config), RunControl()))

    assert plan.courses == []
    assert [course.course_id for course in plan.scanned_courses.left_out] == [102]
    assert find_courses_for_the_hint(plan.database, plan.scanned_courses) == []
    assert find_untold_courses(plan.database, plan.scanned_courses) == []


def add_assignment(site, name):
    "With the same ids at each site"
    url = site.add_file('80/assignsubmission_file/submission_files/9/' + name, b'own')
    file = {'filename': name, 'filepath': '/', 'filesize': 3, 'timemodified': 1, 'fileurl': url}
    plugins = [{'type': 'file', 'fileareas': [{'area': 'submission_files', 'files': [file]}]}]
    site.course_contents[101][0]['modules'].append({'id': 520, 'name': 'New', 'modname': 'assign'})
    assignments = site.ws['mod_assign_get_assignments']['courses'][0]['assignments']
    assignments.append({'id': 30, 'cmid': 520, 'name': 'New', 'intro': ''})
    answer = {'lastattempt': {'submission': {'plugins': plugins}, 'gradingstatus': 'notgraded'}}
    site.ws['mod_assign_get_submission_status'] = answer


@pytest.mark.parametrize('are_old_answers_deleted', [False, True])
def test_after_a_wrong_yes_no_answer_of_the_other_moodle_hides_an_own_submission(
    workdir, renamed, are_old_answers_deleted
):
    old, new = renamed
    sync(*configure(workdir, old))
    follow(workdir, old, fill(new))
    if are_old_answers_deleted:
        with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
            connection.execute('UPDATE remembered_answers SET last_used = 1;')
        AnswerStore(str(workdir / 'moodle_state.db'), new.base_url, 7).delete_unused_for(1)
    add_assignment(new, 'Theirs.pdf')
    sync(*configure(workdir, new))
    add_assignment(old, 'Mine.pdf')

    follow(workdir, new, old)
    changes, failed = sync(*configure(workdir, old))

    assert failed == []
    assert 'Mine.pdf' in [file.content_filename for file in changed_files(changes)]
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        current = 'SELECT content_filename FROM files WHERE deleted = 0 AND modified = 0 AND moved = 0;'
        names = {name for (name,) in connection.execute(current)}
    assert ('Mine.pdf' in names, 'Theirs.pdf' in names) == (True, False)
    check_that_nothing_is_new(workdir, old)


def raise_interrupt(*_):
    raise KeyboardInterrupt


def test_a_way_back_over_two_moves_forgets_both(workdir, names):
    first, second, third = (names.add_moodle(names.address(template)) for template in (HTTP, NEW, NEWEST))
    sync(*configure(workdir, fill(first)))
    before = rows(workdir / 'moodle_state.db')

    follow(workdir, first, second)
    follow(workdir, second, third)
    follow(workdir, third, first)

    assert rows(workdir / 'moodle_state.db') == before
    assert load_former_addresses(str(workdir / 'moodle_state.db')) == []


WWW = HTTP.replace('://', '://www.')


@pytest.mark.parametrize(('before', 'after'), [(HTTP, WWW), (WWW, HTTP)])
def test_if_only_www_changes_the_next_run_follows_without_a_question(workdir, names, caplog, before, after):
    old, new = (names.add_moodle(names.address(template)) for template in (before, after))
    sync(*configure(workdir, fill(old)))
    fill(new)
    config, opts = configure(workdir, old)
    login = CheckedLogin(parse(new.base_url), new.token, None, 7, 2024100700, is_account_confirmed=True)
    caplog.set_level('INFO')

    save_checked_login(Session(opts, config), login)
    assert follow_moved_moodle(Session(opts, config))
    changes, failed = sync(config, opts)

    assert (describe(changes), failed, views(new)) == ([], [], [])
    assert 'moodle_moved_from' not in json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert caplog.text.count(f'Your Moodle has a new address now: {new.base_url}.') == 1
    assert len(copies(workdir)) == 1
    check_that_nothing_is_new(workdir, new)
    assert len(copies(workdir)) == 1


def test_answers_survive_changes_of_the_spelling_and_a_wrong_yes_after_them(workdir, names):
    plain, www, other = (names.add_moodle(names.address(template)) for template in (HTTP, WWW, NEW))
    path = str(workdir / 'moodle_state.db')
    sync(*configure(workdir, fill(plain)))

    def read_answer(site, module_id):
        AnswerStore(path, site.base_url, 7).save(module_id, 'request', {}, 1, False)

    def known(site):
        store = AnswerStore(path, site.base_url, 7)
        return [module_id for module_id in range(900, 905) if store.load(module_id, 'request')]

    for module_id, (old, new) in enumerate([(plain, www), (www, plain), (plain, www), (www, plain)], start=900):
        read_answer(old, module_id)
        follow(workdir, old, new)
    read_answer(plain, 904)
    assert known(plain) == [900, 901, 902, 903, 904]

    follow(workdir, plain, other)
    follow(workdir, other, www)

    assert known(www) == [900, 901, 902, 903, 904]


@pytest.mark.parametrize('is_text_from_www', [False, True])
def test_after_a_way_back_to_another_spelling_no_text_arrives_again(workdir, names, is_text_from_www):
    plain, www, other = (names.add_moodle(names.address(template)) for template in (HTTP, WWW, NEW))
    sync(*configure(workdir, fill(plain)))
    before, after = plain, fill(www)
    if is_text_from_www:
        follow(workdir, plain, www)
        sync(*configure(workdir, fill(www, text=text_with_addresses(www) + '<p>More</p>')))
        before, after = www, fill(plain, text=text_with_addresses(plain) + '<p>More</p>')

    follow(workdir, before, other)
    follow(workdir, other, after)

    check_that_nothing_is_new(workdir, after)


def test_answers_from_before_a_second_move_away_survive_the_way_back(workdir, names):
    first, second, third = (names.add_moodle(names.address(template)) for template in (HTTP, NEW, NEWEST))
    sync(*configure(workdir, fill(first)))
    follow(workdir, first, second)
    # A script logs in at the old address without the option.
    sync(*configure(workdir, first))

    follow(workdir, first, third)
    follow(workdir, third, first)

    first.calls.clear()
    sync(*configure(workdir, first))
    assert views(first) == []


def test_a_second_move_of_the_same_moodle_is_no_way_back(workdir, names):
    first, second, third = (names.add_moodle(names.address(template)) for template in (HTTP, WWW, WWW + '/m'))
    sync(*configure(workdir, fill(first)))

    follow(workdir, first, second)
    follow(workdir, second, third)

    known = [site.url_for_links for site in load_former_addresses(str(workdir / 'moodle_state.db'))]
    assert sorted(known) == sorted([first.base_url, second.base_url])


def test_an_edit_of_an_activity_that_links_to_the_old_address_is_no_news(workdir, renamed):
    old, new = renamed

    def add_link(site, time):
        content = {'type': 'url', 'filename': 'Forum', 'filepath': None, 'filesize': 0, 'timemodified': time}
        content['fileurl'] = f'{old.base_url}mod/forum/view.php?id=506'
        module = {'id': 510, 'name': 'To the forum', 'modname': 'url', 'contents': [content]}
        site.course_contents[101][0]['modules'].append(module)

    add_link(old, 1)
    sync(*configure(workdir, old))
    add_link(fill(new), 1)
    follow(workdir, old, new)
    check_that_nothing_is_new(workdir, new)
    fill(new)
    add_link(new, CHANGED_AT)

    changes = [describe(sync(*configure(workdir, new))[0]) for _run in range(2)]

    # As without a move, where a new time of a link is no news.
    assert changes == [[], []]


@pytest.mark.parametrize('login', ['old', 'third, yes', 'third, no'])
def test_after_a_login_during_the_move_the_next_run_knows_where_the_files_are(
    workdir, renamed, names, monkeypatch, login
):
    old, new = renamed
    third = names.add_moodle(names.address(NEWEST))
    sync(*configure(workdir, old))
    config, opts = configure(workdir, new, moodle_moved_from=old.base_url)

    def log_in_during_the_move(*args):
        copy = change_address(*args)
        note = {'moodle_moved_from': old.base_url} if login == 'third, yes' else {}
        configure(workdir, old if login == 'old' else third, **note)
        return copy

    change_address = moved_moodle.change_address
    monkeypatch.setattr(moved_moodle, 'change_address', log_in_during_the_move)

    follow_moved_moodle(Session(opts, config))

    note = json.loads((workdir / 'config.json').read_text(encoding='utf-8')).get('moodle_moved_from')
    assert note == (None if login == 'third, no' else new.base_url)


def test_a_list_from_before_the_move_is_not_downloaded(workdir, renamed):
    old, new = renamed
    config, opts = configure(workdir, old)
    sync(config, opts)
    database = StateRecorder(config, opts)
    known_state = database.get_state_of_current_files()

    follow(workdir, old, new)

    assert database.get_state_of_current_files() != known_state


def test_after_two_moves_a_text_can_still_have_each_former_address(workdir, names):
    first, second, third = (names.add_moodle(names.address(template)) for template in (HTTP, NEW, NEWEST))
    sync(*configure(workdir, fill(first)))
    fill(second, text=text_with_addresses(second, base=first.base_url))
    follow(workdir, first, second)
    second.course_contents[101][0]['modules'].append(
        {'id': 509, 'name': 'Later', 'modname': 'label', 'description': text_with_addresses(second)}
    )
    changes, _ = sync(*configure(workdir, second))
    assert ('description', 'Later', False, False) in describe(changes)
    fill(third, text=text_with_addresses(third, base=first.base_url))
    third.course_contents[101][0]['modules'].append(
        {'id': 509, 'name': 'Later', 'modname': 'label', 'description': text_with_addresses(third)}
    )

    follow(workdir, second, third)

    check_that_nothing_is_new(workdir, third)


def test_texts_can_get_the_new_address_at_one_move_and_keep_it_at_the_next(workdir, names):
    first, second, third = (names.add_moodle(names.address(template)) for template in (HTTP, NEW, NEWEST))
    sync(*configure(workdir, fill(first)))
    fill(second)
    follow(workdir, first, second)
    check_that_nothing_is_new(workdir, second)
    fill(third, text=text_with_addresses(third, base=second.base_url))

    follow(workdir, second, third)

    check_that_nothing_is_new(workdir, third)


def test_a_damaged_address_does_not_stop_the_other_files_after_a_move(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    follow(workdir, old, fill(new))
    damaged = {'type': 'file', 'filename': 'x.pdf', 'filepath': '/', 'fileurl': 5, 'filesize': 1, 'timemodified': 1}
    later = resource_module(512, 'Later', new.add_file('12/mod_resource/content/1/later.pdf', b'x'), 'later.pdf', 1, 1)
    new.course_contents[101][0]['modules'] += [
        {'id': 511, 'name': 'Damaged', 'modname': 'resource', 'contents': [damaged]},
        later,
    ]

    changes, _ = sync(*configure(workdir, new))

    assert ('file', 'later.pdf', False, False) in describe(changes)


def test_files_that_failed_before_the_move_come_from_the_new_address(workdir, move, names, caplog):
    old, new = move
    add_post(old)
    old.file_errors[ATTACHMENT] = old.file_errors[ESSAY] = Response('Broken', status=500)
    _, failed = sync(*configure(workdir, old))
    assert len(failed) == 2
    fill(new)
    new.add_file(ATTACHMENT, b'plan')
    follow(workdir, old, new)
    names.received.clear()

    _, failed = sync(*configure(workdir, new))

    assert failed == []
    assert sorted(new.downloads) == [f'/webservice/pluginfile.php/{path}' for path in sorted((ATTACHMENT, ESSAY))]
    assert names.received_at(old.base_url.rstrip('/')) == []
    assert views(new) == []
    assert 'on another site' not in caplog.text


def test_a_skipped_link_stays_skipped(workdir, renamed):
    old, new = renamed
    link = '101::502::description-url::/::{}mod/quiz/view.php?id=9'
    other = '101::502::description-url::/::https://other.example/x'
    follow_options = {'always_skip_files': [link.format(old.base_url), other, '101::501::file::/::notes.pdf']}
    sync(*configure(workdir, old))

    follow(workdir, old, new, **follow_options)

    config = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert config['always_skip_files'] == [link.format(new.base_url), other, '101::501::file::/::notes.pdf']


def test_the_answer_of_the_new_address_wins(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    path = str(workdir / 'moodle_state.db')
    stores = [AnswerStore(path, site.base_url, 7) for site in (old, new)]
    for store, text in zip(stores, ('old', 'new'), strict=True):
        store.save(900, 'request', {'text': text}, 1, False)

    follow(workdir, old, new)

    # Otherwise a login at the old address would find files of both and ask nothing.
    assert stores[0].load(900, 'request') is None
    assert stores[1].load(900, 'request').answer == {'text': 'new'}


NOTE = 'skipped_discussions'


def stores_of_archive(workdir, addresses):
    return [AnswerStore(str(workdir / 'moodle_state.db'), address, 7).for_all_users() for address in addresses]


def test_notes_of_the_archive_survive_the_way_back(workdir, renamed):
    "Newer posts are saved, so nothing else finds a skipped discussion again."
    old, new = renamed
    sync(*configure(workdir, old))
    stores = stores_of_archive(workdir, [old.base_url, new.base_url])
    stores[0].save(900, NOTE, {'1': {}}, 0, True)
    follow(workdir, old, new)
    after_the_move = stores[1].load(900, NOTE).answer
    stores[1].save(900, NOTE, {'1': {}, '2': {}}, 0, True)
    stores[1].save(901, NOTE, {'3': {}}, 0, True)

    follow(workdir, new, old)

    assert after_the_move == {'1': {}}
    assert [stores[0].load(number, NOTE).answer for number in (900, 901)] == [{'1': {}, '2': {}}, {'3': {}}]
    assert [stores[1].load(number, NOTE) for number in (900, 901)] == [None, None]


@pytest.mark.parametrize('has_note_at_the_new_address', [True, False])
def test_notes_of_the_archive_from_several_addresses_become_one(workdir, renamed, has_note_at_the_new_address):
    old, new = renamed
    sync(*configure(workdir, old))
    encrypted = old.base_url.replace('http://', 'https://')
    stores = stores_of_archive(workdir, [old.base_url, encrypted, new.base_url])
    stores[0].save(900, NOTE, {'1': {'last_try': 1}, '2': {}}, 0, True)
    stores[1].save(900, NOTE, {'4': {}}, 0, True)
    if has_note_at_the_new_address:
        stores[2].save(900, NOTE, {'1': {'last_try': 2}, '3': {}}, 0, True)

    follow(workdir, old, new)

    newer = {'1': {'last_try': 2}, '3': {}} if has_note_at_the_new_address else {'1': {'last_try': 1}}
    assert [stores[0].load(900, NOTE), stores[1].load(900, NOTE)] == [None, None]
    assert stores[2].load(900, NOTE).answer == {'2': {}, '4': {}, **newer}


@pytest.mark.parametrize('damaged', [0, 1])
def test_damaged_note_of_the_archive_costs_no_other_one(workdir, renamed, damaged):
    old, new = renamed
    sync(*configure(workdir, old))
    stores = stores_of_archive(workdir, [old.base_url, new.base_url])
    for store in stores:
        store.save(900, NOTE, {'1': {}}, 0, True)
    with transaction(stores[0].db_file) as cursor:
        cursor.execute(
            "UPDATE remembered_answers SET answer = '{' WHERE request = ? AND site_url = ?;",
            (NOTE, [old.base_url, new.base_url][damaged]),
        )
        cursor.connection.commit()

    follow(workdir, old, new)

    assert stores[1].load(900, NOTE).answer == {'1': {}}


def test_damaged_entries_do_not_stop_the_move(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    path = workdir / 'moodle_state.db'
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE remembered_answers SET answer = 'damaged' WHERE module_id = 503;")
        connection.execute("INSERT INTO pending_files (course_id, content) VALUES (101, '[1]'), (101, 'x');")
        connection.execute("UPDATE files SET content_fileurl = 'http://[' WHERE module_id = 505;")

    assert follow(workdir, old, new)

    sites = {row[0] for row in rows(path)['remembered_answers']}
    assert sites == {new.base_url}


@pytest.mark.parametrize('note', ['x', '', 5, ['http://a.example/'], 'http://['])
def test_a_damaged_note_is_removed(workdir, renamed, note, caplog):
    old, _ = renamed
    config, opts = configure(workdir, old, moodle_moved_from=note)

    assert not follow_moved_moodle(Session(opts, config))

    assert config.get_property_or('moodle_moved_from') is None
    assert 'moodle_moved_from' in caplog.text


def test_a_note_without_entries_changes_nothing(workdir, renamed, names):
    old, _ = renamed
    sync(*configure(workdir, old))
    before = rows(workdir / 'moodle_state.db')

    assert not follow(workdir, names.add_moodle(names.address(NEWEST)), old)

    assert rows(workdir / 'moodle_state.db') == before
    assert copies(workdir) == []


def test_a_copy_of_an_earlier_move_is_never_replaced(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    follow(workdir, old, new)
    [first] = copies(workdir)
    content = first.read_bytes()

    follow(workdir, new, old)

    assert first.read_bytes() == content
    assert len(copies(workdir)) == 2


# --- Faults ---

DIES = """
    import os, sqlite3, sys
    from moodle_dl import moved_database
    from moodle_dl.config import ConfigHelper
    from moodle_dl.core.moved_moodle import follow_moved_moodle
    from moodle_dl.core.session import Session
    from tests.conftest import make_opts

    def die(*_, **__):
        # Like a power cut, nothing is cleaned up.
        os._exit(9)

    moment, folder = sys.argv[1:]
    if moment == 'during the copy':
        os.rename = die
    elif moment == 'before the change':
        make_copy = moved_database.copy_before_change
        def die_after_copy(*args):
            with make_copy(*args):
                die()
        moved_database.copy_before_change = die_after_copy
    elif moment == 'during the change':
        class Connection(sqlite3.Connection):
            def commit(self):
                die()

        connect = sqlite3.connect

        def connect_with_small_cache(path):
            connection = connect(path, factory=Connection)
            # So that a part of the change is already in the file
            connection.execute('PRAGMA cache_size = 1;')
            return connection

        moved_database.transaction.__wrapped__.__globals__['sqlite3'] = type(
            'sqlite3', (), {'connect': staticmethod(connect_with_small_cache), 'Cursor': sqlite3.Cursor}
        )
    else:
        ConfigHelper.in_one_write = die
    opts = make_opts(folder)
    config = ConfigHelper(opts)
    config.load()
    follow_moved_moodle(Session(opts, config))
"""


@pytest.mark.parametrize(
    'moment', ['during the copy', 'before the change', 'during the change', 'before the note goes']
)
def test_a_run_that_is_killed_changes_everything_or_nothing(workdir, renamed, moment):
    old, new = renamed
    sync(*configure(workdir, old))
    path = workdir / 'moodle_state.db'
    before = rows(path)
    fill(new)
    configure(workdir, new, moodle_moved_from=old.base_url)

    command = [sys.executable, '-c', textwrap.dedent(DIES), moment, str(workdir)]
    killed = subprocess.run(command, check=False, timeout=LIMIT_SECONDS)

    assert killed.returncode == 9
    shutil.copytree(workdir, workdir / 'look')
    assert (rows(workdir / 'look' / 'moodle_state.db') == before) is (moment != 'before the note goes')
    shutil.rmtree(workdir / 'look')
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['token']
    follow(workdir, old, new)
    check_that_nothing_is_new(workdir, new)
    made = copies(workdir)
    # A second day has a name of its own.
    assert made and not any(copy.stem.endswith('_2') for copy in made)
    assert all(rows(copy) == before for copy in made)


def test_an_interrupt_in_the_commit_of_a_move_leaves_the_copy(workdir, renamed, monkeypatch):
    old, new = renamed
    sync(*configure(workdir, old))
    path = workdir / 'moodle_state.db'
    before = rows(path)

    with monkeypatch.context() as patch:
        interrupt_after_commit(patch, path)
        with pytest.raises(KeyboardInterrupt):
            change_address(str(path), AddressChange(parse(old.base_url), parse(new.base_url)))

    assert rows(path) != before
    [copy] = copies(workdir)
    assert rows(copy) == before


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no such rights')
def test_the_copy_of_a_move_has_the_rights_of_the_database(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    (workdir / 'moodle_state.db').chmod(0o640)

    follow(workdir, old, new)

    [copy] = copies(workdir)
    assert copy.stat().st_mode & 0o777 == 0o640


def lock(path):
    connection = sqlite3.connect(path)
    connection.execute('BEGIN IMMEDIATE;')
    return connection


@pytest.mark.parametrize('fault', ['full disk', 'no room for the copy', 'locked'])
def test_after_a_fault_the_run_asks_nothing_and_the_next_one_tries_again(workdir, renamed, monkeypatch, fault):
    old, new = renamed
    sync(*configure(workdir, old))
    path = workdir / 'moodle_state.db'
    before = rows(path)
    fill(new)
    config, opts = configure(workdir, new, moodle_moved_from=old.base_url)
    connect = sqlite3.connect
    holder = None
    kind = RunFailureKind.DISK_FULL
    if fault == 'locked':
        holder, kind = lock(path), RunFailureKind.DATABASE
        monkeypatch.setattr(sqlite3, 'connect', lambda path: connect(path, timeout=0))
    elif fault == 'no room for the copy':

        def fail(*_):
            raise OSError(28, 'No space left on device')

        monkeypatch.setattr(os, 'rename', fail)
    else:

        def connect_to_full_disk(path):
            connection = connect(path)
            pages = connection.execute('PRAGMA page_count;').fetchone()[0]
            if pages:
                # The copy still has room.
                connection.execute(f'PRAGMA max_page_count = {pages};')
            return connection

        monkeypatch.setattr(sqlite3, 'connect', connect_to_full_disk)

    with pytest.raises(ArchiveNotMovedError) as error:
        asyncio.run(plan_sync(Session(opts, config), RunControl()))

    monkeypatch.undo()
    if holder is not None:
        holder.close()
    assert classify_failed_run(error.value) is kind
    assert str(error.value).startswith('Your files do not have the new address yet. Nothing was changed')
    assert (new.calls, rows(path), copies(workdir)) == ([], before, [])
    assert config.get_property_or('moodle_moved_from') == old.base_url


@pytest.mark.parametrize('step', ['copy', 'change'])
def test_a_file_that_can_not_be_removed_does_not_hide_the_first_error(workdir, renamed, monkeypatch, step):
    "On Windows a virus scanner can have it open."
    old, new = renamed
    sync(*configure(workdir, old))
    path = workdir / 'moodle_state.db'
    before = rows(path)

    def fail(*_):
        raise OSError(28, 'No space left on device')

    def refuse(file, missing_ok=False):
        if file.exists():
            raise PermissionError(13, 'The file is in use')

    monkeypatch.setattr(*((os, 'rename') if step == 'copy' else (moved_database, '_note_move')), fail)
    monkeypatch.setattr(Path, 'unlink', refuse)

    with pytest.raises(OSError, match='No space left'):
        change_address(str(path), AddressChange(parse(old.base_url), parse(new.base_url)))

    monkeypatch.undo()
    assert rows(path) == before


def is_open(path):
    folder = Path('/proc/self/fd')
    return any(os.path.realpath(handle) == os.path.realpath(path) for handle in folder.iterdir())


needs_proc = pytest.mark.skipif(not os.path.isdir('/proc/self/fd'), reason='The system does not list its open files')


@needs_proc
def test_the_copy_is_closed_before_it_gets_its_name(workdir, renamed, monkeypatch):
    "Windows renames and removes no open file."
    old, new = renamed
    sync(*configure(workdir, old))
    rename, were_open = os.rename, []

    def look_and_rename(source, target):
        were_open.append(is_open(source))
        rename(source, target)

    monkeypatch.setattr(os, 'rename', look_and_rename)
    follow(workdir, old, new)

    assert False in were_open and True not in were_open


@needs_proc
def test_a_transaction_closes_the_database_also_if_a_cursor_is_still_used(tmp_path):
    path = tmp_path / 'state.db'
    with transaction(str(path)) as cursor:
        cursor.execute('CREATE TABLE numbers (number integer);')
        cursor.executemany('INSERT INTO numbers VALUES (?);', [(1,), (2,)])

    with transaction(str(path)) as cursor:
        cursor.execute('SELECT number FROM numbers;')
        assert next(cursor) == (1,)
        assert is_open(path)

    assert not is_open(path)
