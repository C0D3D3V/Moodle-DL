"""Public courses are found by what the user typed, checked and saved, in the window and on the command line alike."""

import base64
import json
import logging
import sqlite3
from contextlib import closing

import pytest
from werkzeug import Response

from moodle_dl.config import ConfigHelper
from moodle_dl.core.errors import LoginNeededError
from moodle_dl.core.public_courses import (
    AddressOfAnotherServerError,
    ChosenPublicCourse,
    CourseQuestion,
    CourseState,
    NoAddressOfACourseError,
    NothingTypedError,
    OldMoodleError,
    ProblemOfAChosenCourse,
    SearchRefusedError,
    check_public_course,
    fetch_chosen_public_courses,
    find_courses,
    find_more_courses,
    parse_question,
)
from moodle_dl.core.session import Session
from moodle_dl.left_out_courses import PublicCourseStore
from moodle_dl.types import MoodleURL
from tests.conftest import load_configured, run_cli, sync
from tests.fake_moodle import moodle_error, resource_module, section
from tests.fake_public_courses import OWN_ID, add_catalogue

SITE = MoodleURL(False, 'moodle.uni.example', '/m/')
TOKEN_IN_ADDRESS = '0123456789abcdef0123456789abcdef'
LOGIN_LINK = base64.b64encode(f'{"5" * 32}:::{TOKEN_IN_ADDRESS}:::{"Ab3dE6gH" * 8}'.encode()).decode()


@pytest.fixture
def site(fake_moodle):
    return add_catalogue(fake_moodle)


@pytest.fixture
def session(workdir, site):
    config, opts = load_configured(workdir, site)
    return Session(opts, config)


def find(session, text):
    return find_courses(session, parse_question(text, session.config.get_moodle_URL()))


def states_by_id(result):
    return {course.course_id: course.state for course in result.courses}


@pytest.mark.parametrize(
    ('text', 'question'),
    [
        ('103', CourseQuestion('id', '103', '103')),
        (' 007 ', CourseQuestion('id', '7', '007')),
        ('https://moodle.uni.example/m/course/view.php?id=103', CourseQuestion('id', '103')),
        ('http://moodle.uni.example/m/course/view.php?id=103&section=2#tab', CourseQuestion('id', '103')),
        ('HTTPS://user:pass@Moodle.Uni.Example:443/m/enrol/index.php?id=103', CourseQuestion('id', '103')),
        ('moodle.uni.example/m/course/info.php?id=103', CourseQuestion('id', '103')),
        (
            f'https://moodle.uni.example/m/course/view.php?token={TOKEN_IN_ADDRESS}&id=103',
            CourseQuestion('id', '103'),
        ),
        ('https://moodle.uni.example/m/course/view.php?name=Py+101', CourseQuestion('shortname', 'Py 101')),
        ('https://moodle.uni.example/m/course/view.php?idnumber=A%2F7', CourseQuestion('idnumber', 'A/7')),
        ('Calculus I/II', CourseQuestion(words='Calculus I/II')),
        ('AC/DC', CourseQuestion(words='AC/DC')),
        ('https://www.moodle.uni.example/m/course/view.php?id=103', CourseQuestion('id', '103')),
        ('www.moodle.uni.example./m/course/view.php?id=103', CourseQuestion('id', '103')),
        ('course/view.php?id=103', CourseQuestion('id', '103')),
        ('/enrol/index.php?id=103', CourseQuestion('id', '103')),
        ('Introduction.php', CourseQuestion(words='Introduction.php')),
        ('moodle.uni.examples', CourseQuestion(words='moodle.uni.examples')),
        ('Token economics', CourseQuestion(words='Token economics')),
        ('Rechtsschutzversicherungsgesellschaften', CourseQuestion(words='Rechtsschutzversicherungsgesellschaften')),
        ('/m/course/view.php?id=103', CourseQuestion('id', '103')),
        ('m/enrol/index.php?id=103', CourseQuestion('id', '103')),
        ('Arbeitsunfallversicherungsrecht2026', CourseQuestion(words='Arbeitsunfallversicherungsrecht2026')),
        (
            'SoftwareEngineeringProjektGruppe7WS2026',
            CourseQuestion(words='SoftwareEngineeringProjektGruppe7WS2026'),
        ),
        ('Datenstrukturen: key=value', CourseQuestion(words='Datenstrukturen: key=value')),
        ('Monkey=Business', CourseQuestion(words='Monkey=Business')),
        ('Summer 2024', CourseQuestion(words='Summer 2024')),
        ('9' * 30, CourseQuestion(words='9' * 30)),
    ],
)
def test_what_was_typed_is_recognised(text, question):
    assert parse_question(text, SITE) == question


@pytest.mark.parametrize(
    ('domain', 'text'),
    [
        ('www.uni.example', 'https://uni.example/course/view.php?id=3'),
        ('m\u00fcnchen.example', 'https://xn--mnchen-3ya.example/course/view.php?id=3'),
        ('xn--mnchen-3ya.example', 'm\u00fcnchen.example/course/view.php?id=3'),
        ('moodle', 'moodle/course/view.php?id=3'),
        ('moodle:8080', 'http://moodle:8080/course/view.php?id=3'),
    ],
)
def test_each_spelling_of_the_own_server_is_known(domain, text):
    assert parse_question(text, MoodleURL(':' in domain, domain, '/')) == CourseQuestion('id', '3')


@pytest.mark.parametrize('text', ['course/view.php?id=3', '/course/view.php?id=3', '/course/course/view.php?id=3'])
def test_the_folder_of_the_moodle_can_have_the_name_of_a_page(text):
    assert parse_question(text, MoodleURL(False, 'uni.example', '/course/')) == CourseQuestion('id', '3')


def test_a_name_that_begins_like_a_short_host_is_a_name():
    question = parse_question('Moodle-Einf\u00fchrung', MoodleURL(False, 'moodle', '/'))

    assert question == CourseQuestion(words='Moodle-Einf\u00fchrung')


@pytest.mark.parametrize(
    'text',
    [
        'https://moodle.uni.example/m/mod/resource/view.php?id=7',
        'https://moodle.uni.example/m/course/section.php?id=7',
        'https://moodle.uni.example/m/course/view.php',
        'https://moodle.uni.example/m/course/view.php?id=x',
        'https://moodle.uni.example/m/enrol/index.php?name=Py',
        'moodle.uni.example',
        f'moodledlmobile://token={TOKEN_IN_ADDRESS}',
        f'https://{TOKEN_IN_ADDRESS}/course/view.php?id=1',
        'https://user:pa/ss@moodle.uni.example/m/course/view.php?id=1',
        'https://user:12/ss@moodle.uni.example/m/course/view.php?id=1',
        'https://[broken/course/view.php?id=1',
        TOKEN_IN_ADDRESS,
        f'wstoken {TOKEN_IN_ADDRESS}',
        f'privatetoken={"Ab3dE6gH" * 8}',
        LOGIN_LINK,
        f'token={LOGIN_LINK}',
        f'wstoken%3D{TOKEN_IN_ADDRESS}',
        'other.example/course?key=secret',
        'other.example/course?a=1&key=secret',
        'other.example/course?a=1&amp;key=secret',
        'other.example/course#key=secret',
        'other.example/course?password=secret',
        'other.example/course?userprivateaccesskey=secret',
        'see other.example/course?key=secret',
        'other.example/login?token=abc123',
        'sesskey=Ab3dE6gH1j',
        'mod/quiz/view.php?id=1',
    ],
)
def test_an_address_of_no_course_is_refused_without_repeating_it(text):
    with pytest.raises(NoAddressOfACourseError) as caught:
        parse_question(text, SITE)

    assert str(caught.value) == 'This is not the address of a course.'


@pytest.mark.parametrize(
    ('text', 'host', 'own_host'),
    [
        (
            f'https://me:secret@other.example:8443/course/view.php?id=1&token={TOKEN_IN_ADDRESS}',
            'other.example:8443',
            'moodle.uni.example',
        ),
        (
            'https://moodle.uni.example/old/course/view.php?id=1',
            'moodle.uni.example/old',
            'moodle.uni.example/m',
        ),
    ],
)
def test_an_address_of_another_moodle_names_only_the_two_places(text, host, own_host):
    with pytest.raises(AddressOfAnotherServerError) as caught:
        parse_question(text, SITE)

    assert (caught.value.host, caught.value.own_host) == (host, own_host)
    assert 'secret' not in str(caught.value) and TOKEN_IN_ADDRESS not in str(caught.value)


@pytest.mark.parametrize('text', ['', ' \n '])
def test_nothing_typed_is_no_question(text):
    with pytest.raises(NothingTypedError):
        parse_question(text, SITE)


def test_a_search_by_name_says_what_can_be_done_with_each_course(session):
    session.config.add_public_course(118, 'History of Mathematics')

    result = find(session, 'introduction')

    assert states_by_id(result) == {
        103: CourseState.CAN_BE_ADDED,
        118: CourseState.ADDED,
        120: CourseState.NO_ACCESS,
        OWN_ID: CourseState.OWN,
    }
    assert (result.total, result.has_more) == (4, False)
    assert (result.courses[0].name, result.courses[0].category) == ('Introduction to Python', 'Computer Science')


def test_a_pasted_address_is_not_requested_and_not_sent(session, site):
    result = find(session, f'{site.base_url}course/view.php?id=103&key={TOKEN_IN_ADDRESS}')

    assert [course.course_id for course in result.courses] == [103]
    assert not any('course/view.php' in request for request in site.requests)
    assert TOKEN_IN_ADDRESS not in str(site.calls) + str(site.requests)
    assert not site.calls_of('core_course_search_courses')


@pytest.mark.parametrize('name', ['name=Int-103', 'idnumber=Int-103'])
def test_an_address_with_the_short_name_finds_the_course(session, site, name):
    result = find(session, f'{site.base_url}course/view.php?{name}')

    assert states_by_id(result) == {103: CourseState.CAN_BE_ADDED}


def test_a_number_finds_its_course_first_and_then_names(session, site):
    site.add_to_catalogue(2024, 'Zoology', 'Biology')
    site.add_to_catalogue(130, 'Exams 2024', 'Law')

    result = find(session, '2024')

    assert [course.course_id for course in result.courses] == [2024, 130]
    assert result.total == 2


def test_a_number_works_although_the_search_is_refused(session, site):
    del site.ws['core_course_search_courses']

    assert states_by_id(find(session, '103')) == {103: CourseState.CAN_BE_ADDED}
    with pytest.raises(SearchRefusedError):
        find(session, 'introduction')


def test_a_number_works_although_the_search_fails(session, site):
    site.ws['core_course_search_courses'] = Response('', status=500)

    assert states_by_id(find(session, '103')) == {103: CourseState.CAN_BE_ADDED}


def test_the_category_is_shown_without_marks_and_signs_that_nobody_sees(session, site):
    site.add_to_catalogue(140, 'Drawing', 'Kunst &amp; Design\x1b[31m\n')

    assert find(session, 'drawing').courses[0].category == 'Kunst & Design[31m'


def test_an_unknown_number_finds_nothing(session):
    assert find(session, '4711').courses == ()


def test_more_courses_follow_page_by_page_and_none_twice(session, site):
    for number in range(500, 545):
        site.add_to_catalogue(number, f'Seminar {number}', 'Law')

    first = find(session, 'seminar')
    second = find_more_courses(session, first)
    third = find_more_courses(session, second)

    assert [len(result.courses) for result in (first, second, third)] == [20, 40, 45]
    assert [result.has_more for result in (first, second, third)] == [True, True, False]
    assert len({course.course_id for course in third.courses}) == 45
    assert third.total == 45


def test_a_next_page_without_courses_is_the_last_one(session, site):
    for number in range(500, 521):
        site.add_to_catalogue(number, f'Seminar {number}', 'Law')
    first = find(session, 'seminar')
    site.ws['core_course_search_courses'] = {'total': 21, 'courses': [], 'warnings': []}

    assert not find_more_courses(session, first).has_more


@pytest.mark.parametrize('answer', [moodle_error('codingerror', 'Broken'), Response('', status=503)])
def test_without_an_answer_about_access_each_course_can_be_tried(session, site, answer):
    site.ws['core_course_get_courses_by_field'] = answer

    states = states_by_id(find(session, 'introduction'))

    assert states[103] is states[120] is CourseState.UNKNOWN
    assert states[OWN_ID] is CourseState.OWN


def test_a_public_course_that_no_run_downloads_can_be_added_again(workdir, site):
    config, opts = load_configured(workdir, site, download_public_course_ids=[103], dont_download_course_ids=[103])

    assert states_by_id(find(Session(opts, config), '103')) == {103: CourseState.CAN_BE_ADDED}


def test_an_old_moodle_and_an_expired_login_are_told_apart(workdir, site, session):
    site.expire_login()
    with pytest.raises(LoginNeededError):
        find(session, 'introduction')

    site.accepted_tokens.add(session.config.get_token())
    site.site_version = '2016052300'
    with pytest.raises(OldMoodleError):
        find(Session(session.opts, session.config), 'introduction')


def test_a_login_that_expires_during_the_search_is_no_refused_search(session, site):
    site.expires_before = 'core_course_search_courses'

    with pytest.raises(LoginNeededError):
        find(session, 'introduction')


def test_only_the_content_decides_whether_a_course_can_be_added(session, site):
    course = find(session, '103').courses[0]
    assert check_public_course(session, course).state is CourseState.CAN_BE_ADDED

    site.openable_ids.discard(103)

    assert course.state is CourseState.CAN_BE_ADDED
    assert check_public_course(session, course).state is CourseState.NO_ACCESS
    assert not site.requests_that_log_a_view


def test_an_own_course_is_never_checked_as_a_public_one(session):
    with pytest.raises(ValueError, match='enrolled'):
        check_public_course(session, find(session, str(OWN_ID)).courses[0])


def test_adding_and_removing_keep_everything_else(workdir, fake_moodle):
    own_options = {'overwrite_name_with': 'Hist', 'excluded_sections': [3]}
    config, _ = load_configured(
        workdir,
        fake_moodle,
        download_public_course_ids=[5, '118', 9],
        options_of_courses={'118': own_options},
        unknown_key={'a': 1},
    )
    before = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))

    place = config.remove_public_course(118)
    removed = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    config.restore_public_course(118, place)
    undone = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))

    assert removed == {**before, 'download_public_course_ids': [5, 9]}
    assert undone == {**before, 'download_public_course_ids': [5, 118, 9]}


def test_undo_leaves_an_unticked_own_course_unticked(workdir, fake_moodle):
    chosen = {'download_public_course_ids': [OWN_ID, 5], 'dont_download_course_ids': [OWN_ID]}
    config, _ = load_configured(workdir, fake_moodle, options_of_courses={}, **chosen)
    before = (workdir / 'config.json').read_bytes()

    config.restore_public_course(OWN_ID, config.remove_public_course(OWN_ID))

    assert json.loads((workdir / 'config.json').read_bytes()) == json.loads(before)


@pytest.fixture
def warnings_of_a_run(workdir, site, caplog):
    """
    @return: Runs with these public courses, like a new start of the program, and gives the warnings about vanished
        courses. Course 103 has a file, and `is_own` says whether the user is enrolled in it.
    """
    url = site.add_file('9/mod_resource/content/1/python.pdf', b'%PDF-1.4 python\n')
    site.course_contents[103] = [section(90, 'Week 1', [resource_module(900, 'Script', url, 'python.pdf', 16, 1)])]
    own_courses = list(site.ws['core_enrol_get_users_courses'])

    def run_with(*public_ids, is_own=False):
        enrolment = [{'id': 103, 'fullname': 'Introduction to Python'}] if is_own else []
        site.ws['core_enrol_get_users_courses'] = own_courses + enrolment
        caplog.clear()
        sync(*load_configured(workdir, site, download_public_course_ids=list(public_ids)))
        assert list(workdir.rglob('python.pdf'))
        return [
            (record.levelno, record.args)
            for record in caplog.records
            if 'is not in the list of courses of this run' in record.getMessage()
        ]

    return run_with


VANISHED = [(logging.WARNING, (103,))]


def test_a_vanished_own_course_is_a_warning_in_each_run(warnings_of_a_run):
    assert warnings_of_a_run(is_own=True) == []

    assert warnings_of_a_run() == warnings_of_a_run() == VANISHED


def test_a_removed_public_course_is_no_warning_until_it_was_an_own_one(warnings_of_a_run):
    assert warnings_of_a_run(103) == []
    assert warnings_of_a_run() == warnings_of_a_run() == []

    assert warnings_of_a_run(is_own=True) == []
    assert warnings_of_a_run() == VANISHED

    assert warnings_of_a_run(103) == []
    assert warnings_of_a_run() == []


def test_an_own_course_that_is_also_chosen_as_a_public_one_is_missed(warnings_of_a_run):
    warnings_of_a_run(103, is_own=True)

    assert warnings_of_a_run() == VANISHED


def test_a_run_after_a_removal_keeps_newer_settings_of_another_program(workdir, site):
    config, opts = load_configured(workdir, site, download_public_course_ids=[103, OWN_ID])
    sync(config, opts)
    config.remove_public_course(103)
    config.remove_public_course(OWN_ID)
    other = ConfigHelper(opts)
    other.load()
    other.set_property('token', 'f' * 32)
    other.add_public_course(118)
    newer = (workdir / 'config.json').read_bytes()

    sync(config, opts)

    assert (workdir / 'config.json').read_bytes() == newer


def test_a_run_goes_on_if_the_public_courses_can_not_be_remembered(workdir, warnings_of_a_run):
    warnings_of_a_run(103)
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        connection.executescript('DROP TABLE public_courses; CREATE TABLE public_courses (something text);')

    assert warnings_of_a_run(103) == []
    assert warnings_of_a_run() == VANISHED


def test_a_number_that_no_database_can_hold_is_not_remembered(workdir):
    store = PublicCourseStore(str(workdir / 'moodle_state.db'))

    store.update([2**70, 103], [])

    assert store.update([2**70], []) == {103}


@pytest.fixture
def state_database(workdir):
    with closing(sqlite3.connect(workdir / 'moodle_state.db', isolation_level=None)) as connection:
        yield connection


def test_a_removed_course_is_no_warning_if_the_database_can_only_be_read(warnings_of_a_run, state_database, caplog):
    warnings_of_a_run(103)
    state_database.execute(
        "CREATE TRIGGER full BEFORE INSERT ON public_courses BEGIN SELECT RAISE(ABORT, 'disk is full'); END;"
    )

    assert warnings_of_a_run(118) == []
    assert 'The database can not keep which courses are public ones: disk is full' in caplog.text


def test_a_removed_course_is_known_while_another_program_writes(workdir, state_database):
    store = PublicCourseStore(str(workdir / 'moodle_state.db'))
    store.update([103, 118], [OWN_ID])
    state_database.execute('BEGIN IMMEDIATE;')

    assert store.update([118], [OWN_ID]) == {103}


def test_without_public_courses_there_is_no_table_of_them(workdir, site, state_database):
    sync(*load_configured(workdir, site))

    assert state_database.execute("SELECT name FROM sqlite_master WHERE name = 'public_courses'").fetchall() == []


def test_an_added_course_gets_the_usual_options_only_if_it_has_none(configured):
    config, _ = configured
    config.update_options_of_course(118, {'overwrite_name_with': 'Hist'})

    for course_id in (103, 118):
        config.add_public_course(course_id, 'From Moodle')

    assert config.get_options_of_course(103)['original_name'] == 'From Moodle'
    assert config.get_options_of_course(118) == {'overwrite_name_with': 'Hist'}


def test_adding_replaces_an_unreadable_list_and_keeps_a_copy(workdir, fake_moodle):
    config, _ = load_configured(workdir, fake_moodle, download_public_course_ids=[118, 'x'])
    damaged = (workdir / 'config.json').read_bytes()

    config.add_public_course(103, 'Python')

    assert config.get_download_public_course_ids() == [103]
    assert (workdir / 'config.json.broken').read_bytes() == damaged


@pytest.mark.parametrize('course_id', [0, -1, True, '103'])
def test_only_a_number_of_a_course_can_be_added(configured, course_id):
    with pytest.raises(ValueError, match='course_id'):
        configured[0].add_public_course(course_id)


def test_the_chosen_courses_say_how_they_are_doing(workdir, session, site):
    for course_id in (103, 120, 4711, OWN_ID):
        session.config.add_public_course(course_id)
    session.config.update_options_of_course(4711, {'original_name': 'Gone'})

    chosen = fetch_chosen_public_courses(session, {OWN_ID: 'Databases'})

    assert chosen.are_checked
    assert chosen.courses == (
        ChosenPublicCourse(103, 'Introduction to Python'),
        ChosenPublicCourse(120, 'Introduction to Law', ProblemOfAChosenCourse.NO_ACCESS),
        ChosenPublicCourse(4711, 'Gone', ProblemOfAChosenCourse.NOT_SHOWN),
        ChosenPublicCourse(OWN_ID, 'Databases', ProblemOfAChosenCourse.OWN),
    )
    assert not site.calls_of('core_course_get_contents')


@pytest.mark.parametrize('answer', [moodle_error('codingerror', 'Broken'), {'courses': None}])
def test_chosen_courses_stay_without_a_state_if_moodle_does_not_answer(session, site, answer):
    site.ws['core_course_get_courses_by_field'] = answer
    session.config.add_public_course(103, 'Python')

    chosen = fetch_chosen_public_courses(session, {})

    assert chosen.courses == (ChosenPublicCourse(103, 'Python'),)
    assert not chosen.are_checked


def test_an_old_moodle_never_says_how_the_chosen_courses_are_doing(session, site):
    site.site_version = '2016052300'
    session.config.add_public_course(103, 'Python')

    chosen = fetch_chosen_public_courses(session, {})

    assert chosen.is_moodle_too_old and not chosen.are_checked


@pytest.mark.parametrize('course_id', [4711, 2**70])
def test_a_damaged_database_costs_only_the_name(workdir, session, site, course_id):
    (workdir / 'moodle_state.db').write_bytes(b'not a database' * 100)
    session.config.add_public_course(103)
    session.config.add_public_course(course_id)

    chosen = fetch_chosen_public_courses(session, {})

    assert chosen.are_checked
    assert [(course.course_id, course.name) for course in chosen.courses] == [
        (103, 'Introduction to Python'),
        (course_id, ''),
    ]


def test_a_number_that_no_database_can_hold_has_no_name(workdir, session, site):
    session.open_database()
    session.config.add_public_course(2**70)

    assert fetch_chosen_public_courses(session, {}).courses[0].name == ''


@pytest.mark.parametrize('mode', ['blacklist', 'whitelist'])
def test_an_added_course_is_downloaded_once_and_its_files_stay_after_removing(workdir, site, mode, caplog):
    url = site.add_file('9/mod_resource/content/1/python.pdf', b'%PDF-1.4 python\n')
    module = resource_module(900, 'Script', url, 'python.pdf', 16, 1)
    site.course_contents[103] = [section(90, 'Week 1', [module])]
    left_out = {'dont_download_course_ids': [103]} if mode == 'blacklist' else {}
    config, opts = load_configured(workdir, site, course_filter_mode=mode, **left_out)
    session = Session(opts, config)
    config.add_public_course(103, check_public_course(session, find(session, '103').courses[0]).name)

    sync(config, opts)
    [saved] = workdir.glob('Introduction to Python/**/python.pdf')
    again, _ = sync(config, opts)
    assert again == []

    settings = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    config.remove_public_course(103)
    caplog.clear()
    after_removing, _ = sync(config, opts)
    assert after_removing == []
    assert saved.is_file()
    assert [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING] == []
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8')) == {
        **settings,
        'download_public_course_ids': [],
    }

    config.add_public_course(103)
    assert sync(config, opts)[0] == []


EVERY_OPTION = dict.fromkeys(
    (
        'download_submissions',
        'download_descriptions',
        'download_links_in_descriptions',
        'download_databases',
        'download_forums',
        'download_quizzes',
        'download_lessons',
        'download_workshops',
        'download_books',
        'download_ims_packages',
        'download_calendars',
    ),
    True,
)


@pytest.mark.parametrize('are_all_refused', [False, True])
def test_without_a_course_to_read_no_activity_is_asked_for(workdir, site, are_all_refused):
    config, opts = load_configured(workdir, site, dont_download_course_ids=[OWN_ID], **EVERY_OPTION)
    if are_all_refused:
        config.add_public_course(120)

    sync(config, opts)

    asked_about_courses = {'core_course_get_courses_by_field', 'core_course_get_contents'} if are_all_refused else set()
    assert {call['wsfunction'] for call in site.calls} == {
        'core_webservice_get_site_info',
        'core_enrol_get_users_courses',
        *asked_about_courses,
    }


def saved_ids(workdir):
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8')).get('download_public_course_ids')


def run(workdir, *args):
    result = run_cli('--path', str(workdir), *args)
    return result.returncode, result.stdout + result.stderr


def test_the_command_line_adds_what_it_can_and_explains_the_rest(workdir, session, site):
    other_server = f'https://a.example/?k={"b" * 32}'
    wanted = ('103', 'mathematics', '120', str(OWN_ID), '4711', 'introduction', 'xyz', other_server)

    code, output = run(workdir, *(part for text in wanted for part in ('--add-public-course', text)))

    assert code == 1
    assert saved_ids(workdir) == [103, 118]
    for line in (
        'Added: "Introduction to Python" (ID 103). The next run downloads it.',
        'Added: "Introduction to Mathematics" (ID 118). The next run downloads it.',
        'Moodle does not let you see the content of "Introduction to Law" (ID 120) without enrolling.',
        'You are enrolled in "Introduction to Databases" (ID 303), so it is no public course.',
        'Moodle shows no course with the number 4711. It does not exist, or you may not see it.',
        'Several courses fit to "introduction". Run the command again with the number of the right one:',
        '120  Introduction to Law (Law), no access',
        'Moodle found no course for "xyz".',
        'This address leads to a.example, but you are logged in to',
    ):
        assert line in output
    assert 'b' * 32 not in output


def test_the_command_line_never_takes_a_name_for_a_wrong_number(workdir, session, site):
    site.add_to_catalogue(130, 'Exams 2024', 'Law')

    code, output = run(workdir, '--add-public-course', '2024')

    assert (code, saved_ids(workdir)) == (1, None)
    assert 'Moodle shows no course with the number 2024.' in output
    assert '130  Exams 2024 (Law)' in output


def test_the_command_line_removes_public_courses(workdir, session):
    session.config.add_public_course(103, 'Introduction to Python')

    code, output = run(workdir, '--remove-public-course', '103', '--remove-public-course', '118')

    assert (code, saved_ids(workdir)) == (1, [])
    assert 'Removed: "Introduction to Python" (ID 103). Its files stay.' in output
    assert '118 is not among your public courses.' in output
    assert run(workdir, '--add-public-course', '103')[0] == 0
