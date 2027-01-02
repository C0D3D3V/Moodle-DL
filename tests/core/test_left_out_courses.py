"""A course that Moodle does not give costs only itself, its files stay, and the user is told once."""

import asyncio
import contextlib
import logging
import shutil
import sqlite3
from contextlib import closing

import pytest
from werkzeug import Response

from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.database_schema import CURRENT_VERSION, bring_up_to_date
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.failures import ExpiredLoginError
from moodle_dl.left_out_courses import LeftOutCourseStore, Reason
from moodle_dl.moodle.core_handler import CoreHandler
from moodle_dl.moodle.request_helper import BadStatusError, NoWebServiceError, RequestRejectedError
from moodle_dl.notifications.notification_service import NotificationService
from tests.conftest import load_configured, sync
from tests.fake_moodle import moodle_error, resource_module, section

NO_ACCESS = moodle_error('errorcoursecontextnotvalid', 'Course or activity not accessible.')
BROKEN = moodle_error('codingerror', 'Invalid availability text')
OWN, OTHER, PUBLIC, SECOND_PUBLIC, THIRD_PUBLIC = 101, 102, 103, 104, 105
NAMES = {OWN: 'Algebra', OTHER: 'Databases', PUBLIC: 'History', SECOND_PUBLIC: 'Python', THIRD_PUBLIC: 'Logic'}
PASSING_FAULTS = {
    'limit': Response('Slow down', 429),
    'forbidden': Response('Forbidden', 403),
    'not found': Response('Not found', 404),
    'error': Response('Error', 500),
    'gateway': Response('Bad gateway', 502),
    'busy': Response('Busy', 503),
    'timeout': Response('Timeout', 504),
    'web page': Response('<html>Busy</html>', content_type='text/html'),
    'no database': moodle_error('dbconnectionfailed', 'Database connection failed'),
}
each_passing_fault = pytest.mark.parametrize('fault', PASSING_FAULTS.values(), ids=PASSING_FAULTS)


class Channel(NotificationService):
    CHANNEL = 'telegram'

    def __init__(self, wants_errors=True, fails=False):
        self.channel_config = {'send_error_msg': wants_errors}
        self.fails = fails
        self.told = []

    def notify_about_changes_in_moodle(self, changes):
        pass

    def notify_about_error(self, error):
        pass

    def notify_about_failed_downloads(self, failed_downloads):
        pass

    def notify_about_left_out_courses(self, courses):
        if self.fails:
            raise ConnectionError('no way')
        self.told.append([(course.course_id, course.reason, course.is_own, course.name) for course in courses])


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    for module in ('request_helper', 'public_courses'):
        monkeypatch.setattr(f'moodle_dl.moodle.{module}.sleep', lambda _seconds: None)
    sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, 'sleep', lambda _seconds: sleep(0))

    async def wait_for_the_end(_downloader):
        await asyncio.Event().wait()

    # It repeats itself during the downloads, and without a pause it would write thousands of lines.
    monkeypatch.setattr(DownloadService, 'log_download_status', wait_for_the_end)


@pytest.fixture
def site(fake_moodle):
    "Two own courses and three public ones with one file each. Answers like Moodle 4.5 and 5.3."
    refused, hidden = {}, set()
    for course_id, name in NAMES.items():
        url = fake_moodle.add_file(f'{course_id}/mod_resource/content/1/{course_id}.pdf', b'%PDF')
        file = resource_module(course_id * 10, 'File', url, f'{course_id}.pdf', 4, 1)
        sections = [section(course_id, 'Week 1', [file])]
        if course_id in (OWN, OTHER):
            fake_moodle.add_course(course_id, name, sections)
        else:
            fake_moodle.course_contents[course_id] = sections

    def list_public_courses(form):
        ids = [int(course_id) for course_id in form['value'].split(',')]
        gone = [course_id for course_id in ids if course_id in hidden or course_id not in NAMES]
        if gone and form['field'] == 'ids':
            return {'exception': 'Error', 'message': 'Attempt to assign property "contextvalidated" on null'}
        return {'courses': [{'id': i, 'fullname': NAMES[i], 'visible': 1} for i in ids if i not in gone]}

    fake_moodle.ws['core_course_get_courses_by_field'] = list_public_courses
    fake_moodle.ws['core_course_get_contents'] = lambda form: refused.get(
        int(form['courseid']), fake_moodle.course_contents[int(form['courseid'])]
    )
    fake_moodle.refused, fake_moodle.hidden = refused, hidden
    return fake_moodle


@pytest.fixture
def run(workdir, site, caplog):
    "@return: Runs the whole sync and gives what the log says about left out courses. The options are for config.json."
    caplog.set_level(logging.INFO)

    def run(*services, **options):
        config, opts = load_configured(workdir, site, **({'download_public_course_ids': [PUBLIC]} | options))
        caplog.clear()
        run_sync(Session(opts, config), RunControl(), list(services))
        return [record.getMessage() for record in caplog.records if 'left out' in record.getMessage()]

    return run


def files_on_disk(workdir):
    return sorted(path.stem for path in workdir.rglob('*.pdf'))


def deleted_files(workdir):
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        return connection.execute('SELECT content_filename FROM files WHERE deleted = 1').fetchall()


def saved_rows(workdir):
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        return connection.execute('SELECT course_id, reason, is_notified, is_hidden FROM left_out_courses').fetchall()


@pytest.mark.parametrize('options', [{}, {'course_filter_mode': 'whitelist', 'download_course_ids': [OWN, OTHER]}])
@pytest.mark.parametrize(
    ('course_id', 'refusal', 'reason', 'explanation'),
    [
        (OWN, NO_ACCESS, Reason.NO_CONTENT, 'The course "Algebra" (ID 101) is left out: Moodle does not give its'),
        (OWN, BROKEN, Reason.NO_CONTENT, 'The course "Algebra" (ID 101) is left out: Moodle does not give its'),
        (OWN, None, Reason.NO_CONTENT, 'The course "Algebra" (ID 101) is left out: Moodle does not give its'),
        (OWN, [None], Reason.NO_CONTENT, 'The course "Algebra" (ID 101) is left out: Moodle does not give its'),
        (PUBLIC, NO_ACCESS, Reason.NO_ACCESS, 'The public course "History" (ID 103) is left out: Moodle does not let'),
        (PUBLIC, BROKEN, Reason.NO_CONTENT, 'The public course "History" (ID 103) is left out: Moodle does not give'),
        (PUBLIC, 'hidden', Reason.NOT_SHOWN, 'The public course "History" (ID 103) is left out: Moodle does not show'),
    ],
)
def test_a_course_that_fails_costs_only_itself(
    run, site, workdir, caplog, options, course_id, refusal, reason, explanation
):
    run(**options)
    channel = Channel()
    url = site.add_file('9/mod_resource/content/1/new.pdf', b'%PDF')
    site.course_contents[OTHER][0]['modules'].append(resource_module(9, 'New', url, 'new.pdf', 4, 1))
    if refusal == 'hidden':
        site.hidden.add(course_id)
    else:
        site.refused[course_id] = refusal

    [warning] = run(channel, **options)

    assert warning.startswith(explanation)
    assert 'Its files stay as they are, and each run tries it again.' in warning
    assert channel.told == [[(course_id, reason, course_id == OWN, NAMES[course_id])]]
    assert 'is not in the list of courses of this run' not in caplog.text
    assert files_on_disk(workdir) == ['101', '102', '103', 'new']
    assert deleted_files(workdir) == []

    site.hidden.clear()
    site.refused.clear()
    site.downloads.clear()
    assert run(channel, **options) == []
    assert site.downloads == []
    assert files_on_disk(workdir) == ['101', '102', '103', 'new']
    assert deleted_files(workdir) == []


def test_a_course_that_comes_back_with_another_name_keeps_its_files(run, site, workdir):
    run()
    site.refused[OWN] = BROKEN
    run()
    site.refused.clear()
    site.ws['core_enrol_get_users_courses'][0]['fullname'] = 'Algebra II'
    site.downloads.clear()

    run()

    assert site.downloads == []
    assert files_on_disk(workdir) == ['101', '102', '103']
    assert deleted_files(workdir) == []


def test_a_gone_course_does_not_take_the_others_with_it(run, site, workdir):
    site.hidden.add(SECOND_PUBLIC)
    channel = Channel()
    public_ids = [PUBLIC, SECOND_PUBLIC, THIRD_PUBLIC, 99999]

    warnings = run(channel, download_public_course_ids=public_ids)

    assert files_on_disk(workdir) == ['101', '102', '103', '105']
    assert [reported[0] for reported in channel.told[0]] == [SECOND_PUBLIC, 99999]
    assert warnings[1].startswith('The public course with the ID 99999 is left out: Moodle does not show it.')

    site.calls.clear()
    assert run(channel, download_public_course_ids=public_ids) == [
        'Courses that are still left out: 104 (public, not shown), 99999 (public, not shown).'
    ]
    questions = [(call['field'], call['value']) for call in site.calls_of('core_course_get_courses_by_field')]
    assert questions == [('ids', '103,105'), ('id', '104'), ('id', '99999')]


@pytest.mark.parametrize('name', ['', 'Typed by hand'])
@pytest.mark.parametrize('course_id', [2**63, -(2**70)])
def test_a_number_that_no_database_can_hold_costs_only_itself(run, workdir, course_id, name):
    channel = Channel()
    options = {
        'download_public_course_ids': [PUBLIC, 99999, course_id],
        'options_of_courses': {str(course_id): {'original_name': name}},
    }

    for _ in range(2):
        run(channel, **options)

    assert files_on_disk(workdir) == ['101', '102', '103']
    told_in_each_run = (course_id, Reason.NOT_SHOWN, False, name)
    assert channel.told == [[(99999, Reason.NOT_SHOWN, False, ''), told_in_each_run], [told_in_each_run]]


def test_a_fault_of_the_server_at_a_number_that_no_database_can_hold_costs_only_itself(run, site, workdir):
    list_public_courses = site.ws['core_course_get_courses_by_field']
    site.ws['core_course_get_courses_by_field'] = lambda form: (
        list_public_courses(form) if form['field'] == 'ids' else PASSING_FAULTS['error']
    )

    run(download_public_course_ids=[PUBLIC, 2**63])

    assert files_on_disk(workdir) == ['101', '102']


def test_an_own_course_with_a_number_that_no_database_can_hold_costs_only_itself(run, site, workdir):
    site.add_course(2**63, 'Odd', [])

    run()

    assert files_on_disk(workdir) == ['101', '102', '103']


@pytest.mark.parametrize('answer', [None, {'courses': None}, BROKEN, moodle_error('accessexception', 'No')], ids=str)
def test_a_refused_list_is_told_once_and_keeps_what_is_known_about_each_course(run, site, workdir, answer):
    public_ids = [PUBLIC, SECOND_PUBLIC, THIRD_PUBLIC]
    run(download_public_course_ids=public_ids)
    site.hidden.add(PUBLIC)
    channel = Channel()
    run(channel, download_public_course_ids=public_ids)
    list_public_courses = site.ws['core_course_get_courses_by_field']
    site.ws['core_course_get_courses_by_field'] = answer
    site.calls.clear()

    [warning] = run(channel, download_public_course_ids=public_ids)
    [still] = run(channel, download_public_course_ids=public_ids)

    assert warning.startswith('The public courses are left out: Moodle does not answer the question about them.')
    assert still == 'Courses that are still left out: all public courses.'
    assert len(channel.told) == 2
    assert channel.told[1] == [(0, Reason.LIST_REFUSED, False, '')]
    assert saved_rows(workdir) == [(0, 'list_refused', 1, 0), (PUBLIC, 'not_shown', 1, 0)]
    assert len(site.calls_of('core_course_get_courses_by_field')) <= 8
    assert files_on_disk(workdir) == ['101', '102', '103', '104', '105']
    assert deleted_files(workdir) == []

    site.ws['core_course_get_courses_by_field'] = list_public_courses
    run(channel, download_public_course_ids=public_ids)
    assert len(channel.told) == 2
    assert saved_rows(workdir) == [(PUBLIC, 'not_shown', 1, 0)]


def test_it_is_told_again_only_after_the_course_has_worked(run, site):
    channel = Channel()
    site.refused[PUBLIC] = NO_ACCESS
    first = run(channel)
    site.refused[PUBLIC] = BROKEN
    with_another_reason = run(channel)
    site.refused.clear()
    run(channel)
    site.refused[PUBLIC] = BROKEN

    again = run(channel)

    assert len(channel.told) == 2
    assert first[0].startswith('The public course "History"')
    assert with_another_reason == ['Courses that are still left out: 103 (public, no content).']
    assert again[0].startswith('The public course "History"')


def test_a_course_page_that_stays_damaged_is_told_once_and_changes_nothing(run, site, workdir):
    channel = Channel()
    run(channel)
    site.refused[OWN] = [{**site.course_contents[OWN][0], 'modules': None}]

    first, *later = [run(channel) for _ in range(3)]

    assert first[0].startswith('The course "Algebra" (ID 101) is left out')
    assert later == [['Courses that are still left out: 101 (no content).']] * 2
    assert channel.told == [[(OWN, Reason.NO_CONTENT, True, 'Algebra')]]
    assert files_on_disk(workdir) == ['101', '102', '103']
    assert deleted_files(workdir) == []


@pytest.mark.parametrize(
    'services', [[], [Channel(wants_errors=False)], [Channel(fails=True)]], ids=['none', 'off', 'fails']
)
def test_what_no_channel_has_received_is_sent_later(run, site, services):
    site.refused[OWN] = BROKEN
    run(*services)
    channel = Channel()

    run(channel, *services)
    run(channel, *services)

    assert channel.told == [[(OWN, Reason.NO_CONTENT, True, 'Algebra')]]


def test_only_what_is_new_is_told(run, site):
    channel = Channel()
    site.refused[OWN] = BROKEN
    run(channel)
    site.hidden.add(PUBLIC)

    run(channel)

    assert [[reported[0] for reported in told] for told in channel.told] == [[OWN], [PUBLIC]]


@pytest.mark.parametrize('public_ids', [[], [PUBLIC]])
def test_if_every_course_with_an_own_one_is_refused_the_run_ends_with_its_error(run, site, workdir, public_ids):
    run(download_public_course_ids=public_ids)
    site.refused.update({OWN: BROKEN, OTHER: BROKEN, PUBLIC: NO_ACCESS})
    channel = Channel()

    with pytest.raises(RequestRejectedError, match='Invalid availability text'):
        run(channel, download_public_course_ids=public_ids)

    assert channel.told == []
    assert LeftOutCourseStore(str(workdir / 'moodle_state.db')).load_known_ids() == set()
    assert files_on_disk(workdir)[:2] == ['101', '102']


@pytest.mark.parametrize('function', ['core_course_get_courses_by_field', 'core_course_get_contents'])
def test_an_expired_login_says_nothing_about_single_courses(run, site, workdir, caplog, function):
    site.hidden.add(PUBLIC)
    site.expires_before = function
    channel = Channel()

    with pytest.raises(ExpiredLoginError):
        run(channel)

    assert channel.told == []
    assert 'left out' not in caplog.text
    assert LeftOutCourseStore(str(workdir / 'moodle_state.db')).load_known_ids() == set()


def test_a_login_that_expires_at_the_last_course_ends_the_run(run, site):
    "Moodle says so with the code that also stands for a refused function."

    def answer(form):
        if int(form['courseid']) == OTHER:
            site.expire_login()
            return moodle_error('accessexception', 'Invalid token - token expired')
        return site.course_contents[int(form['courseid'])]

    site.ws['core_course_get_contents'] = answer

    with pytest.raises(ExpiredLoginError):
        run()


def test_a_public_course_that_is_added_again_is_reported_when_it_vanishes(run, site, caplog):
    run()
    run(download_public_course_ids=[])
    assert [record.getMessage() for record in caplog.records if 'not in the list' in record.getMessage()] == []

    run()
    site.hidden.add(PUBLIC)

    [warning] = run()
    assert 'Moodle does not show' in warning and NAMES[PUBLIC] in warning


def test_maintenance_ends_the_run(run, site, workdir):
    run()
    site.refused[OWN] = moodle_error('sitemaintenance', 'The site is undergoing maintenance')

    with pytest.raises(RequestRejectedError, match='maintenance'):
        run()

    assert LeftOutCourseStore(str(workdir / 'moodle_state.db')).load_known_ids() == set()


@pytest.mark.parametrize('mode', ['blacklist', 'whitelist'])
def test_a_course_in_both_lists_is_loaded_once_and_counts_as_an_own_one(run, site, workdir, mode):
    options = {
        'course_filter_mode': mode,
        'download_course_ids': [OWN, OTHER],
        'download_public_course_ids': [OWN, PUBLIC, PUBLIC],
    }
    run(**options)

    assert files_on_disk(workdir) == ['101', '102', '103']
    assert sorted(call['courseid'] for call in site.calls_of('core_course_get_contents')) == ['101', '102', '103']
    assert [call['value'] for call in site.calls_of('core_course_get_courses_by_field')] == ['103']

    channel = Channel()
    site.refused[OWN] = NO_ACCESS
    [warning] = run(channel, **options)
    assert channel.told == [[(OWN, Reason.NO_CONTENT, True, 'Algebra')]]
    assert 'public' not in warning
    assert deleted_files(workdir) == []


def test_an_own_course_that_is_only_ticked_as_a_public_one_still_arrives(run, workdir):
    run(course_filter_mode='whitelist', download_course_ids=[OTHER], download_public_course_ids=[OWN])

    assert files_on_disk(workdir) == ['101', '102']


def test_a_course_that_the_user_has_unticked_is_not_asked_for_and_not_told(run, site, workdir):
    site.hidden.add(PUBLIC)
    channel = Channel()

    reported = run(channel, dont_download_course_ids=[OWN, PUBLIC], download_public_course_ids=[OWN, PUBLIC])

    assert (reported, channel.told) == ([], [])
    assert site.calls_of('core_course_get_courses_by_field') == []
    assert files_on_disk(workdir) == ['102']


def test_an_archive_with_the_files_twice_stays_as_it_is(run, site, workdir):
    "As an older version left it, which loaded a course in both lists twice."
    options = {'download_public_course_ids': [OWN]}
    run(**options)
    [path] = workdir.rglob('101.pdf')
    copy = path.with_name('101_01.pdf')
    shutil.copy(path, copy)
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        connection.row_factory = sqlite3.Row
        row = dict(connection.execute('SELECT * FROM files WHERE content_filename = ?', ('101.pdf',)).fetchone())
        row |= {'file_id': None, 'saved_to': str(copy)}
        connection.execute(f'INSERT INTO files VALUES ({", ".join("?" * len(row))})', list(row.values()))
    site.downloads.clear()

    run(**options)
    run(**options)

    assert files_on_disk(workdir) == ['101', '101_01', '102']
    assert site.downloads == []
    assert deleted_files(workdir) == []

    content = site.course_contents[OWN][0]['modules'][0]['contents'][0]
    content.update(timemodified=2, filesize=8)
    [new_file] = [file for path, file in site.files.items() if path.endswith('/101.pdf')]
    new_file.content = b'%PDF new'
    # An older version also needs two runs for this.
    run(**options)
    run(**options)
    site.downloads.clear()
    run(**options)

    assert site.downloads == []
    assert (path.read_bytes(), copy.read_bytes()) == (b'%PDF new', b'%PDF new')
    assert b'%PDF' in [old_version.read_bytes() for old_version in path.parent.glob('*_old*.pdf')]
    assert deleted_files(workdir) == []


@pytest.mark.parametrize('ending', ['works', 'unticked', 'not listed'])
def test_a_course_is_forgotten_when_it_does_not_fail_any_more(run, site, workdir, ending):
    site.refused[OWN] = BROKEN
    run()
    options = {}
    if ending == 'works':
        site.refused.clear()
    elif ending == 'unticked':
        options = {'dont_download_course_ids': [OWN]}
    else:
        site.ws['core_enrol_get_users_courses'].pop(0)

    assert run(**options) == []

    assert saved_rows(workdir) == []


@pytest.mark.parametrize(
    ('options', 'name'),
    [
        ({'original_name': 'History of Mathematics', 'overwrite_name_with': 'Maths'}, 'Maths'),
        ({'original_name': 'History of Mathematics', 'overwrite_name_with': None}, 'History of Mathematics'),
        ({'original_name': 7}, ''),
    ],
)
def test_the_name_of_a_course_that_moodle_does_not_show(run, site, options, name):
    site.hidden.add(PUBLIC)
    channel = Channel()

    run(channel, options_of_courses={str(PUBLIC): options})

    assert channel.told[0][0][3] == name


def test_public_courses_need_a_newer_moodle(run, site):
    site.site_version = '2016052300'

    [warning] = run()

    assert warning.endswith('Public courses need Moodle 3.2 or later.')
    assert site.calls_of('core_course_get_courses_by_field') == []


def test_a_run_without_a_left_out_course_does_not_touch_the_database(run, workdir):
    run()

    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        tables = {name for (name,) in connection.execute('SELECT name FROM sqlite_master')}
        version = connection.execute('PRAGMA user_version').fetchone()

    assert 'left_out_courses' not in tables
    assert version == (CURRENT_VERSION,)


def test_the_new_table_needs_no_new_version_of_the_database(run, site, workdir):
    site.refused[OWN] = BROKEN
    run()
    run()

    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        assert connection.execute('PRAGMA user_version').fetchone() == (CURRENT_VERSION,)
    content = (workdir / 'moodle_state.db').read_bytes()
    bring_up_to_date(str(workdir / 'moodle_state.db'))
    assert (workdir / 'moodle_state.db').read_bytes() == content


def test_a_table_that_can_not_be_used_only_repeats_the_message(run, site, workdir):
    run()
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        connection.execute('CREATE TABLE left_out_courses (something text)')
    site.refused[OWN] = BROKEN
    channel = Channel()

    run(channel)
    run(channel)

    assert len(channel.told) == 2
    assert files_on_disk(workdir) == ['101', '102', '103']


def test_a_damaged_answer_with_the_content_deletes_nothing(workdir, site):
    config, opts = load_configured(workdir, site)
    sync(config, opts)
    site.refused[OWN] = {'sections': 'none'}

    changes, failed = sync(config, opts)

    assert (changes, failed) == ([], [])
    assert deleted_files(workdir) == []


def contents_calls(site, course_id):
    return [call for call in site.calls_of('core_course_get_contents') if call['courseid'] == str(course_id)]


@each_passing_fault
@pytest.mark.parametrize('course_id', [OWN, PUBLIC])
def test_a_fault_of_the_server_at_one_course_is_only_in_the_log(run, site, workdir, caplog, fault, course_id):
    run()
    channel = Channel()
    for _ in range(2):
        site.refused[course_id] = fault
        assert run(channel) == []
        assert f'only this run leaves them out: "{NAMES[course_id]}" (ID {course_id}).' in caplog.text
        assert 'is not in the list of courses of this run' not in caplog.text
        site.refused.clear()
        assert run(channel) == []

    assert channel.told == []
    assert files_on_disk(workdir) == ['101', '102', '103']
    assert deleted_files(workdir) == []


def test_a_course_is_asked_for_again_after_a_fault_of_the_server(run, site, workdir, caplog):
    answers = [Response('Error', 500)]
    site.ws['core_course_get_contents'] = lambda form: (
        answers.pop() if form['courseid'] == str(OWN) and answers else site.course_contents[int(form['courseid'])]
    )

    run()

    assert 'The server has failed' not in caplog.text
    assert files_on_disk(workdir) == ['101', '102', '103']


MANY = range(200, 398)


@pytest.fixture
def many_courses(site):
    "Together with the own ones 200"
    for course_id in MANY:
        site.add_course(course_id, f'Course {course_id}', [])
    return {'download_public_course_ids': []}


def test_a_server_that_wants_fewer_requests_is_not_asked_for_the_other_courses(run, site, many_courses, caplog):
    site.refused.update(dict.fromkeys(MANY, PASSING_FAULTS['limit']))

    run(**many_courses)

    # Ten run at the same time, and the client tries each of them five times.
    assert len(site.calls_of('core_course_get_contents')) <= 2 + 2 * 10 * 5
    assert '"Course 397" (ID 397)' in caplog.text


def test_a_server_that_fails_at_many_courses_is_left_alone(run, site, many_courses):
    site.refused.update(dict.fromkeys(MANY, PASSING_FAULTS['error']))

    run(**many_courses)

    assert len(site.calls_of('core_course_get_contents')) == 200 + 1


def test_a_server_that_fails_at_every_course_is_asked_only_once_more(run, site, many_courses):
    site.ws['core_course_get_contents'] = lambda _form: PASSING_FAULTS['error']

    with pytest.raises(BadStatusError):
        run(**many_courses)

    assert len(site.calls_of('core_course_get_contents')) == 200 + 1


@pytest.mark.parametrize('has_a_course', [False, True])
def test_a_slow_server_is_given_up_after_some_minutes_without_any_course(
    run, site, many_courses, monkeypatch, has_a_course
):
    def contents_requests():
        return len(site.calls_of('core_course_get_contents'))

    site.refused.update(dict.fromkeys([*([] if has_a_course else [OWN]), OTHER, *MANY], PASSING_FAULTS['error']))
    # The time is over after 100 requests. The good course is the first one, so it has arrived long before.
    monkeypatch.setattr('moodle_dl.moodle.core_handler.monotonic', lambda: 301 if contents_requests() >= 100 else 0)

    with contextlib.nullcontext() if has_a_course else pytest.raises(BadStatusError):
        run(**many_courses)

    if has_a_course:
        assert contents_requests() == 200 + 1
    else:
        # Those that are on their way, and the second try
        assert 100 < contents_requests() <= 100 + 2 * 10 + 1


def test_each_course_gets_its_turn_at_a_server_that_limits_each_run(run, site, many_courses):
    arrived = set()

    def answer_until_the_limit(form):
        if len(site.calls_of('core_course_get_contents')) > 120:
            return PASSING_FAULTS['limit']
        arrived.add(int(form['courseid']))
        return site.course_contents[int(form['courseid'])]

    site.ws['core_course_get_contents'] = answer_until_the_limit
    for _ in range(2):
        site.calls.clear()
        run(**many_courses)

    assert arrived == {OWN, OTHER, *MANY}


def test_a_fault_of_the_server_is_the_reason_even_if_moodle_refuses_another_course(run, site):
    site.refused.update({OWN: BROKEN, OTHER: PASSING_FAULTS['error']})

    with pytest.raises(BadStatusError):
        run(download_public_course_ids=[])


@pytest.fixture
def answer_after_one_fault(site):
    """
    @return: Each given course fails once. What comes then is its content, or what the function gives for the form.
    """

    def set_up(course_ids, answer=None):
        waiting = {str(course_id) for course_id in course_ids}

        def give_content(form):
            if form['courseid'] in waiting:
                waiting.discard(form['courseid'])
                return PASSING_FAULTS['error']
            second = answer(form) if answer else None
            return second if second is not None else site.course_contents[int(form['courseid'])]

        site.ws['core_course_get_contents'] = give_content

    return set_up


@pytest.mark.parametrize('failing', [[OWN, OTHER], [OWN, OTHER, *MANY]], ids=['two courses', '200 courses'])
def test_faults_at_all_courses_that_pass_do_not_end_the_run(
    run, site, workdir, caplog, answer_after_one_fault, failing
):
    for course_id in failing[2:]:
        site.add_course(course_id, f'Course {course_id}', [])
    answer_after_one_fault(failing)

    run(download_public_course_ids=[])

    assert len(site.calls_of('core_course_get_contents')) == 2 * len(failing)
    assert 'The server has failed' not in caplog.text
    assert files_on_disk(workdir) == ['101', '102']


def test_a_connection_that_is_lost_in_the_second_try_keeps_what_has_arrived(
    run, site, workdir, caplog, answer_after_one_fault, monkeypatch
):
    load = CoreHandler._load_course_core
    tries = []

    async def lose_the_connection(self, course, *args):
        tries.append(course.id)
        if tries.count(course.id) == 2:
            raise ConnectionError('Connection error: gone')
        return await load(self, course, *args)

    monkeypatch.setattr(CoreHandler, '_load_course_core', lose_the_connection)
    answer_after_one_fault([OWN])

    run()

    assert files_on_disk(workdir) == ['102', '103']
    assert 'only this run leaves them out: "Algebra" (ID 101).' in caplog.text


def test_maintenance_that_begins_in_the_second_try_ends_the_run(run, answer_after_one_fault):
    maintenance = moodle_error('sitemaintenance', 'The site is undergoing maintenance')
    answer_after_one_fault([OWN], lambda form: maintenance if form['courseid'] == str(OWN) else None)

    with pytest.raises(RequestRejectedError, match='maintenance'):
        run()


def test_a_course_that_moodle_refuses_in_the_second_try_is_told(run, answer_after_one_fault):
    channel = Channel()
    answer_after_one_fault([OWN], lambda form: BROKEN if form['courseid'] == str(OWN) else None)

    run(channel)

    assert channel.told == [[(OWN, Reason.NO_CONTENT, True, 'Algebra')]]


def test_a_lock_in_moodle_at_one_course_costs_only_this_course(run, site, workdir, caplog):
    site.refused[OWN] = moodle_error('ex_unabletolock', 'Could not get a lock')

    run()

    assert files_on_disk(workdir) == ['102', '103']
    assert 'only this run leaves them out: "Algebra" (ID 101).' in caplog.text


def test_a_course_that_always_fails_takes_the_second_try_from_no_other(run, site, workdir, answer_after_one_fault):
    site.refused[OWN] = PASSING_FAULTS['error']
    run()
    answer_after_one_fault([OTHER], lambda form: site.refused.get(int(form['courseid'])))
    site.calls.clear()

    run()

    assert [len(contents_calls(site, course_id)) for course_id in (OWN, OTHER)] == [2, 2]


@pytest.fixture
def clock(monkeypatch):
    "In hours"
    now = [0]
    monkeypatch.setattr('moodle_dl.left_out_courses.time', lambda: 1_800_000_000 + now[0] * 3600)
    return now


@pytest.mark.parametrize('course_id', [OWN, PUBLIC])
def test_a_server_that_fails_for_more_than_a_day_is_told_once(run, site, workdir, caplog, clock, course_id):
    channel = Channel()
    run(channel)
    site.refused[course_id] = PASSING_FAULTS['error']
    for clock[0] in (0, 1, 24):
        assert run(channel) == []
    assert channel.told == []

    clock[0] = 25
    [warning] = run(channel)
    clock[0] = 26
    [still] = run(channel)

    kind, brief = ('course', '101 (') if course_id == OWN else ('public course', '103 (public, ')
    assert warning.startswith(
        f'The {kind} "{NAMES[course_id]}" (ID {course_id}) is left out: Moodle has had a problem with it for more than'
        ' a day. Its files stay as they are, and each run tries it again. Open it in your browser and tell the support'
        ' of your university. The server answered with the HTTP status 500.'
    )
    assert still == f'Courses that are still left out: {brief}server problem).'
    assert 'only this run leaves them out' not in caplog.text
    assert channel.told == [[(course_id, Reason.SERVER_FAILS, course_id == OWN, NAMES[course_id])]]
    assert files_on_disk(workdir) == ['101', '102', '103']
    assert deleted_files(workdir) == []

    site.refused.clear()
    run(channel)
    assert saved_rows(workdir) == []
    site.refused[course_id] = PASSING_FAULTS['error']
    assert run(channel) == []
    assert len(channel.told) == 1


def test_two_runs_are_too_few_to_tell_a_fault_of_the_server(run, site, clock):
    channel = Channel()
    site.refused[OWN] = PASSING_FAULTS['error']
    for clock[0] in (0, 100):
        run(channel)
    assert channel.told == []

    run(channel)

    assert len(channel.told) == 1


@pytest.mark.parametrize('between', [None, BROKEN], ids=['works', 'is refused'])
def test_an_answer_of_moodle_starts_the_count_anew(run, site, workdir, clock, between):
    channel = Channel()
    for clock[0], answer in enumerate([500, 500, between, 500, 500]):
        clock[0] *= 30
        site.refused.clear()
        if answer:
            site.refused[OWN] = PASSING_FAULTS['error'] if answer == 500 else answer
        run(channel)

    assert [told[0][1] for told in channel.told] == ([] if between is None else [Reason.NO_CONTENT])
    assert saved_rows(workdir) == [(OWN, None, 0, 0) if between is None else (OWN, 'no_content', 1, 0)]


def test_a_course_that_was_told_for_another_reason_is_not_told_again(run, site, workdir, clock):
    channel = Channel()
    site.refused[OWN] = BROKEN
    run(channel)
    site.refused[OWN] = PASSING_FAULTS['error']
    for clock[0] in (0, 30, 60):
        [*_, line] = run(channel) or ['']

    assert len(channel.told) == 1
    assert line == 'Courses that are still left out: 101 (server problem).'
    assert saved_rows(workdir) == [(OWN, 'no_content', 1, 0)]


def test_a_gone_course_whose_server_fails_for_days_does_not_take_the_others_with_it(run, site, workdir, clock):
    options = {'download_public_course_ids': [PUBLIC, SECOND_PUBLIC, THIRD_PUBLIC]}
    site.hidden.add(SECOND_PUBLIC)
    channel = Channel()
    run(channel, **options)
    list_public_courses = site.ws['core_course_get_courses_by_field']
    site.ws['core_course_get_courses_by_field'] = lambda form: (
        PASSING_FAULTS['error'] if '104' in form['value'] else list_public_courses(form)
    )

    for clock[0] in (0, 30, 60, 90, 120):
        site.calls.clear()
        lines = run(channel, **options)
        assert [len(contents_calls(site, course_id)) for course_id in (PUBLIC, THIRD_PUBLIC)] == [1, 1]

    assert lines == ['Courses that are still left out: 104 (public, server problem).']
    assert len(channel.told) == 1


def test_a_clock_that_was_wrong_does_not_hide_a_fault_for_years(run, site, clock):
    channel = Channel()
    site.refused[OWN] = PASSING_FAULTS['error']
    for clock[0] in (100_000, 0, 30):
        run(channel)

    assert len(channel.told) == 1


@pytest.mark.parametrize('answer', [BROKEN, PASSING_FAULTS['error']], ids=['left out', 'missed'])
def test_the_last_line_speaks_only_of_the_other_courses(run, site, caplog, answer):
    run()
    run()
    assert 'No changes found for the configured Moodle-Account.' in caplog.text
    site.refused[OWN] = answer

    run()

    assert 'No changes found in the other courses of the configured Moodle-Account.' in caplog.text
    assert 'No changes found for' not in caplog.text


def test_the_first_channel_that_has_received_it_counts_at_once(run, site, workdir):
    "The program can end while the next one hangs."
    marks = []

    class SecondChannel(Channel):
        def notify_about_left_out_courses(self, courses):
            marks.append(saved_rows(workdir))

    site.refused[OWN] = BROKEN

    run(Channel(), SecondChannel())

    assert marks == [[(OWN, 'no_content', 1, 0)]]


@each_passing_fault
@pytest.mark.parametrize('public_ids', [[], [PUBLIC]])
def test_a_fault_of_the_server_at_every_course_ends_the_run(run, site, workdir, fault, public_ids):
    run(download_public_course_ids=public_ids)
    site.refused.update({OWN: fault, OTHER: fault, PUBLIC: fault})
    channel = Channel()

    with pytest.raises((BadStatusError, NoWebServiceError, RequestRejectedError)):
        run(channel, download_public_course_ids=public_ids)

    assert channel.told == []
    assert deleted_files(workdir) == []


def test_a_fault_of_the_server_keeps_what_the_user_was_told(run, site, workdir):
    channel = Channel()
    for answer in (BROKEN, PASSING_FAULTS['error'], BROKEN):
        site.refused[OWN] = answer
        run(channel)

    assert len(channel.told) == 1
    assert saved_rows(workdir) == [(OWN, 'no_content', 1, 0)]


@each_passing_fault
def test_a_fault_of_the_server_at_the_list_of_public_courses_is_only_in_the_log(run, site, workdir, caplog, fault):
    public_ids = [PUBLIC, SECOND_PUBLIC, THIRD_PUBLIC]
    run(download_public_course_ids=public_ids)
    list_public_courses = site.ws['core_course_get_courses_by_field']
    site.ws['core_course_get_courses_by_field'] = lambda _form: fault
    site.calls.clear()
    channel = Channel()

    assert run(channel, download_public_course_ids=public_ids) == []

    wants_fewer_requests = fault is PASSING_FAULTS['limit']
    assert len(site.calls_of('core_course_get_courses_by_field')) == (1 if wants_fewer_requests else 2)
    assert '"History" (ID 103), "Python" (ID 104), "Logic" (ID 105).' in caplog.text
    assert channel.told == []
    assert files_on_disk(workdir) == ['101', '102', '103', '104', '105']
    assert deleted_files(workdir) == []

    site.ws['core_course_get_courses_by_field'] = list_public_courses
    assert run(channel, download_public_course_ids=public_ids) == []


def test_a_fault_of_the_server_ends_a_run_with_only_public_courses(run, site):
    site.ws['core_course_get_courses_by_field'] = lambda _form: PASSING_FAULTS['error']

    with pytest.raises(BadStatusError):
        run(dont_download_course_ids=[OWN, OTHER])


def refuse_to_list(site, answers):
    "@param answers: By course id. One of them takes the question about several with it."
    list_public_courses = site.ws['core_course_get_courses_by_field']

    def answer(form):
        refused = [course_id for course_id in answers if str(course_id) in form['value'].split(',')]
        if not refused:
            return list_public_courses(form)
        return answers[refused[0]] if form['field'] == 'id' else BROKEN

    site.ws['core_course_get_courses_by_field'] = answer


def test_a_public_course_that_is_refused_alone_is_not_told_as_gone(run, site, caplog):
    public_ids = [PUBLIC, SECOND_PUBLIC, THIRD_PUBLIC]
    refuse_to_list(site, {SECOND_PUBLIC: BROKEN})
    channel = Channel()

    [warning] = run(channel, download_public_course_ids=public_ids)

    assert channel.told == [[(SECOND_PUBLIC, Reason.NO_CONTENT, False, '')]]
    assert 'Moodle does not give its content.' in warning
    assert 'Invalid availability text' in warning

    site.calls.clear()
    run(channel, download_public_course_ids=public_ids)
    questions = [call['value'] for call in site.calls_of('core_course_get_courses_by_field')]
    assert questions == ['103,105', '104']
    assert len(channel.told) == 1


@each_passing_fault
def test_a_fault_of_the_server_at_one_public_course_is_not_told_as_gone(run, site, workdir, caplog, fault):
    refuse_to_list(site, {SECOND_PUBLIC: fault})
    channel = Channel()

    assert run(channel, download_public_course_ids=[PUBLIC, SECOND_PUBLIC, THIRD_PUBLIC]) == []

    assert channel.told == []
    assert 'only this run leaves them out: ID 104.' in caplog.text
    assert files_on_disk(workdir) == ['101', '102', '103', '105']


@pytest.mark.parametrize(('fault', 'questions'), [('error', 3 * 2), ('limit', 1)])
def test_a_server_that_fails_at_public_courses_is_left_alone(run, site, caplog, fault, questions):
    gone_ids = list(range(900, 910))
    run(download_public_course_ids=[PUBLIC, *gone_ids])
    refuse_to_list(site, dict.fromkeys(gone_ids, PASSING_FAULTS[fault]))
    site.calls.clear()

    run(download_public_course_ids=[PUBLIC, *gone_ids])

    assert len(site.calls_of('core_course_get_courses_by_field')) == 1 + questions
    assert 'ID 909.' in caplog.text


def test_broken_public_courses_at_the_start_do_not_hide_the_others(run, site, workdir):
    broken_ids = [201, 202, 203, 204, 205]
    refuse_to_list(site, dict.fromkeys(broken_ids, BROKEN))
    channel = Channel()

    run(channel, download_public_course_ids=[*broken_ids, PUBLIC])

    assert files_on_disk(workdir) == ['101', '102', '103']
    assert [reported[0] for reported in channel.told[0]] == broken_ids
