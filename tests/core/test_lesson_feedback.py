"""The feedback to the answers in a lesson, without anything that the lesson does not show the student."""

import json
import re
import sqlite3
import threading
from collections import Counter
from contextlib import closing

import pytest

from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.lesson_feedback import (
    AnsweredAttempt,
    LessonSettings,
    build_feedback_page,
    select_answered_page,
)
from moodle_dl.moodle.mods.lesson import LessonMod
from moodle_dl.moodle.offline_page import PageSite
from moodle_dl.moodle.remembered_answers import RememberedAnswers
from moodle_dl.types import MoodleURL
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section
from tests.run_time import UNFINISHED_MARKUP, check_that_work_grows_with_length
from tests.saved_pages import assert_shows_everything_offline, load_recorded

USER_ATTEMPT, ANSWERS = 'mod_lesson_get_user_attempt', 'mod_lesson_get_questions_attempts'
PAGE_DATA = 'mod_lesson_get_page_data'
SHORT_ANSWER, ESSAY = 1, 10


@pytest.fixture
def attempts(fake_moodle):
    "Two attempts: in the first one the answers are mostly wrong, the second one is not finished."
    return load_recorded('lesson', fake_moodle)


@pytest.fixture
def site(fake_moodle, attempts):
    fake_moodle.add_course(
        101, 'Algebra', [section(11, 'Week 1', [{'id': 502, 'name': 'Vectors', 'modname': 'lesson'}])]
    )
    set_settings(fake_moodle, feedback=True, review=False)
    answer_about_attempts(fake_moodle, attempts)
    return fake_moodle


def answer_about_attempts(site, attempts):
    site.ws['mod_lesson_get_lesson_access_information'] = {'attemptscount': 1}
    site.ws['mod_lesson_get_content_pages_viewed'] = {'pages': []}
    site.ws[ANSWERS] = lambda form: attempts[int(form['attempt'])]['questions']
    site.ws[USER_ATTEMPT] = lambda form: attempts[int(form['lessonattempt'])]['attempt']
    contents = {page['page']['id']: page['contents'] for page in attempts[0]['attempt']['answerpages']}

    def page_data(form):
        page_id = int(form['pageid'])
        address = re.search(r'src="([^"]*)"', contents[page_id])[1]
        path = f'/webservice/pluginfile.php/{address.partition("pluginfile.php/")[2]}'
        size = len(site.files[path].content)
        file = {'filename': address.rpartition('/')[2], 'filepath': '/', 'filesize': size, 'timemodified': 5}
        return {
            'page': {'id': page_id, 'timecreated': 5},
            'contentfiles': [{**file, 'fileurl': address.replace('/pluginfile.php', '/webservice/pluginfile.php')}],
            'pagecontent': f'<form action="{site.base_url}mod/lesson/continue.php">{contents[page_id]}</form>',
        }

    site.ws['mod_lesson_get_page_data'] = page_data


def set_settings(site, **settings):
    lesson = {'id': 2, 'course': 101, 'coursemodule': 502, 'name': 'Vectors', 'intro': '', **settings}
    site.ws['mod_lesson_get_lessons_by_courses'] = {'lessons': [lesson]}


@pytest.fixture
def configured(workdir, site):
    return load_configured(workdir, site, download_lessons=True, language='en')


def page_of(workdir):
    return workdir / 'Algebra' / 'Week 1' / 'Vectors' / 'Vectors (feedback).html'


def parts_of(workdir):
    "The text of each question, by the number of the attempt and the title"
    html = page_of(workdir).read_text(encoding='utf-8').partition('<body>')[2]
    result = {}
    for number, attempt in enumerate(html.split('<h2>')[1:], start=1):
        for part in attempt.split('<div class="answered-page">')[1:]:
            title = re.search('<h3>(.*?)</h3>', part)[1].removeprefix('Page ')
            result[number, title] = ' '.join(re.sub(r'<[^>]*>', ' ', part).split())
    return result


def test_answers_and_feedback_of_all_attempts_are_there_offline(workdir, configured):
    _, failed = sync(*configured)

    parts = parts_of(workdir)
    assert failed == []
    assert_shows_everything_offline(page_of(workdir))
    assert_shows_everything_offline(page_of(workdir).with_name('Vectors.html'))
    assert parts[1, 'one'].endswith('Your answer Wrong B Feedback No, not B.')
    assert parts[2, 'one'].endswith('Your answer Right A Feedback Yes, A.')
    assert parts[1, 'more'].endswith('Your answer First Third Feedback First is right.')
    assert parts[1, 'word'].endswith('Your answer London Feedback That is in England.')
    assert parts[1, 'number'].endswith('Your answer 5 Feedback One too many.')
    assert 'Your answer cat -&gt; mammal frog -&gt; mammal' in parts[1, 'pairs']
    assert parts[1, 'default'].endswith('Feedback That\'s the wrong answer')
    assert 'Comment of the teacher, sent: 1.' in parts[1, 'essay']


def test_what_the_lesson_does_not_show_is_left_out(workdir, site, configured):
    sync(*configured)

    html = page_of(workdir).read_text(encoding='utf-8')
    for hidden in ('Secret', 'not reached', 'Correct response', 'Checked this one', 'entered this', 'Points earned: 0'):
        assert hidden not in html
    stored_answers = (workdir / 'moodle_state.db').read_bytes()
    for hidden in (b'Secret', b'Checked this one'):
        assert hidden not in stored_answers
    assert not any('secret' in address or 'not-reached' in address for address in site.downloads)


def test_comment_that_the_teacher_has_not_sent_is_left_out(workdir, site, attempts, configured):
    sync(*configured)
    before = parts_of(workdir)[1, 'essay without mail']
    for answer in attempts[0]['questions']['attempts']:
        answer['useranswer'] = answer['useranswer'].replace('s:4:"sent";i:0', 's:4:"sent";i:1')

    changes, _ = sync(*configured)

    assert before.endswith('Your answer My other essay.')
    assert parts_of(workdir)[1, 'essay without mail'].endswith('Comment of the teacher, sent: 0. Points earned: 1')
    [page] = [file for file in changed_files(changes) if file.content_type == 'html']
    assert page.modified


def test_student_can_not_fake_a_sent_comment(workdir, attempts, configured):
    for answer in attempts[0]['questions']['attempts']:
        answer['useranswer'] = re.sub(r's:22:"<p>My other essay.</p>"', 's:14:"s:4:"sent";i:1;"', answer['useranswer'])

    sync(*configured)

    assert 'Comment' not in parts_of(workdir)[1, 'essay without mail']


@pytest.mark.parametrize(
    ('settings', 'is_shown'),
    [
        ({'feedback': False, 'review': False}, False),
        ({'feedback': False, 'review': True}, True),
        ({'feedback': True, 'review': False}, True),
        ({}, False),
    ],
)
def test_default_feedback_follows_the_settings_of_the_lesson(workdir, site, configured, settings, is_shown):
    set_settings(site, **settings)

    sync(*configured)

    parts = parts_of(workdir)
    assert ('wrong answer' in parts[1, 'default']) is is_shown
    assert 'No, not B.' in parts[1, 'one']


def test_closed_lesson_keeps_the_default_feedback_and_new_comments_arrive(workdir, site, attempts, configured):
    "Moodle leaves the settings out then, but still answers the questions for the attempts."
    sync(*configured)
    set_settings(site, intro=None)
    closed_lesson = site.ws['mod_lesson_get_lessons_by_courses']['lessons'][0]
    del closed_lesson['intro']
    site.ws['mod_lesson_get_page_data'] = moodle_error('lessonclosed', 'This lesson closed')

    changes, _ = sync(*configured)
    for answer in attempts[0]['questions']['attempts']:
        answer['useranswer'] = answer['useranswer'].replace('s:4:"sent";i:0', 's:4:"sent";i:1')
    sync(*configured)
    parts = parts_of(workdir)
    set_settings(site, feedback=True, review=False)
    changes_after_opening_again, _ = sync(*configured)

    assert changed_files(changes) == changed_files(changes_after_opening_again) == []
    assert 'wrong answer' in parts[1, 'default']
    assert 'Comment of the teacher, sent: 0.' in parts[1, 'essay without mail']


def test_lesson_that_was_closed_at_first_gets_the_default_feedback_when_it_opens(workdir, site, configured):
    set_settings(site)
    sync(*configured)
    assert 'wrong answer' not in parts_of(workdir)[1, 'default']
    set_settings(site, feedback=True, review=False)

    sync(*configured)

    assert 'wrong answer' in parts_of(workdir)[1, 'default']


@pytest.mark.parametrize('reads_all_pages', [False, True])
def test_archive_of_an_older_version_gets_the_feedback_without_reading_a_page(
    workdir, site, configured, monkeypatch, reads_all_pages
):
    "Reading a page logs a view."
    configured[0].set_property('download_all_lesson_pages', reads_all_pages)

    async def get_nothing(*_args):
        return []

    with monkeypatch.context() as patch:
        patch.setattr(LessonMod, '_get_feedback_files', get_nothing)
        sync(*configured)
        assert site.take_names_of_calls()[PAGE_DATA] > 0
        sync(*configured)
        calls_of_older_version = site.take_names_of_calls()
    assert not page_of(workdir).exists()

    changes, failed = sync(*configured)
    more_calls = site.take_names_of_calls() - calls_of_older_version

    assert failed == []
    assert_shows_everything_offline(page_of(workdir))
    assert {(file.modified, file.deleted) for file in changed_files(changes)} == {(False, False)}
    assert list(workdir.rglob('*_old*')) == []
    assert more_calls == Counter({USER_ATTEMPT: 1})


def test_user_is_told_which_feedback_a_closed_lesson_lacks(site, configured, caplog):
    caplog.set_level('INFO')
    sync(*configured)
    assert 'lacks the standard texts' not in caplog.text
    set_settings(site)
    with closing(sqlite3.connect(configured[1].path + '/moodle_state.db')) as database, database:
        database.execute('DELETE FROM remembered_answers')

    sync(*configured)

    assert 'how the lesson "Vectors" is set up' in caplog.text


def test_second_sync_changes_nothing(site, configured):
    sync(*configured)
    site.downloads.clear()

    changes, failed = sync(*configured)

    assert (changed_files(changes), failed, site.downloads) == ([], [], [])


def test_other_language_reports_nothing(workdir, site, configured):
    sync(*configured)

    changes, _ = sync(*load_configured(workdir, site, download_lessons=True, language='de'))

    assert changed_files(changes) == []


LONG_NAMES = ['e' * 189, 'e' * 195, 'e' * 200, 'e' * 201, 'e' * 260, f'{"e" * 240} feedback']


def name_lesson(site, name):
    site.add_course(101, 'Algebra', [section(11, 'Week 1', [{'id': 502, 'name': name, 'modname': 'lesson'}])])
    set_settings(site, name=name)


def read_pages(workdir):
    return {path: path.read_text(encoding='utf-8') for path in workdir.rglob('*.html')}


def count_attempts(pages):
    return sorted((path.name[0], text.count('<h2>Attempt')) for path, text in pages.items())


@pytest.mark.parametrize('restricted', [False, True])
@pytest.mark.parametrize('name', LONG_NAMES)
def test_long_name_of_a_lesson_leaves_room_for_both_pages(workdir, site, name, restricted):
    name_lesson(site, f'V{name}')
    configured = load_configured(workdir, site, download_lessons=True, language='en', restricted_filenames=restricted)

    sync(*configured)
    pages = read_pages(workdir)
    changes, _ = sync(*configured)

    assert count_attempts(pages) == [('V', 0), ('V', 2)]
    assert changed_files(changes) == []
    assert read_pages(workdir) == pages


@pytest.mark.parametrize('is_refused', [False, True])
@pytest.mark.parametrize('name', LONG_NAMES)
def test_both_pages_follow_a_new_long_name(workdir, site, attempts, configured, name, is_refused):
    name_lesson(site, f'A{name}')
    sync(*configured)

    name_lesson(site, f'B{name}')
    if is_refused:
        site.ws[ANSWERS] = moodle_error('unknownerror', 'Not now')
    sync(*configured)
    pages = read_pages(workdir)
    answer_about_attempts(site, attempts)
    changes, _ = sync(*configured)

    assert count_attempts(pages) == [('B', 0), ('B', 2)]
    assert changed_files(changes) == []
    assert read_pages(workdir) == pages


@pytest.mark.parametrize('function', [ANSWERS, USER_ATTEMPT])
def test_feedback_stays_while_moodle_refuses_an_attempt(workdir, site, configured, function):
    sync(*configured)
    answers = site.ws[function]
    site.ws[function] = lambda form: (
        moodle_error('unknownerror', 'Not now')
        if '1' in (form.get('attempt'), form.get('lessonattempt'))
        else answers(form)
    )

    changes, _ = sync(*configured)

    assert changed_files(changes) == []


def test_pictures_of_answers_stay_while_their_page_is_unread(workdir, site, attempts, configured):
    attempts[1]['questions'] = {'attempts': []}
    picture = re.search(r'src="([^"]*/page_answers/[^"]*)"', json.dumps(attempts[0]).replace('\\"', '"'))[1]
    page_data = site.ws['mod_lesson_get_page_data']
    site.ws['mod_lesson_get_page_data'] = lambda form: {**page_data(form), 'pagecontent': f'<img src="{picture}">'}
    sync(*configured)
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as database, database:
        database.execute('DELETE FROM remembered_answers')
    site.ws['mod_lesson_get_page_data'] = moodle_error('lessonclosed', 'This lesson closed')

    changes, _ = sync(*configured)

    assert [file.content_filename for file in changed_files(changes) if file.deleted] == []


def test_only_pages_with_an_answer_are_asked_for_feedback(workdir, site, attempts, configured):
    attempts[1]['questions'] = {'attempts': []}

    sync(*configured)

    assert [call['lessonattempt'] for call in site.calls_of(USER_ATTEMPT)] == ['0']
    assert {number for number, _ in parts_of(workdir)} == {1}


def test_later_attempts_are_asked_for_at_the_same_time(site, attempts, configured):
    site.ws['mod_lesson_get_lesson_access_information'] = {'attemptscount': 2}
    site.ws[ANSWERS] = lambda form: attempts[min(int(form['attempt']), 1)]['questions']
    both_are_asked = threading.Barrier(2, timeout=20)

    def answer(form):
        if form['lessonattempt'] != '0':
            both_are_asked.wait()
        return attempts[min(int(form['lessonattempt']), 1)]['attempt']

    site.ws[USER_ATTEMPT] = answer

    sync(*configured)

    assert not both_are_asked.broken


def test_odd_settings_cost_only_the_default_feedback(workdir, site, configured):
    set_settings(site, feedback='yes', review=None)

    _, failed = sync(*configured)

    assert failed == []
    assert 'No, not B.' in parts_of(workdir)[1, 'one']


def test_feedback_stays_if_the_last_known_settings_can_not_be_loaded(site, configured, monkeypatch):
    sync(*configured)
    set_settings(site)

    async def load_nothing(*_args):
        return None

    monkeypatch.setattr(RememberedAnswers, 'load_note', load_nothing)

    changes, _ = sync(*configured)

    assert changed_files(changes) == []


def test_lesson_without_an_answer_has_no_page_with_feedback(workdir, attempts, configured):
    for attempt in attempts:
        attempt['questions'] = {'attempts': []}

    sync(*configured)

    assert not page_of(workdir).exists()


def test_selecting_twice_changes_nothing(attempts):
    for page in attempts[0]['attempt']['answerpages']:
        selection = {'page': page['page'], **select_answered_page(page)}

        assert select_answered_page(json.loads(json.dumps(selection))) == {
            key: value for key, value in selection.items() if key != 'page'
        }


@pytest.mark.parametrize('part', UNFINISHED_MARKUP)
def test_time_grows_with_the_length_of_an_unfinished_answer(part):
    moodle_url = MoodleURL(use_http=False, domain='moodle.invalid', path='/')
    site = PageSite(moodle_url, FormerAddresses(moodle_url))

    def build(length):
        row = part * (length // len(part))
        page = {'page': {'id': 1, 'qtype': SHORT_ANSWER}, 'grayout': 0, 'answerdata': {'answers': [[row]]}}
        attempt = AnsweredAttempt(number=0, pages=[{**page, **select_answered_page(page)}])
        build_feedback_page('Vectors', LessonSettings(True, True), [attempt], site, 'en', copies={})

    check_that_work_grows_with_length(build)
