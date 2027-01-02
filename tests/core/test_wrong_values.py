"""
A wrong value in config.json is read if its meaning is clear. Otherwise it is named, and its default counts, its course
is left out or the run ends before a download. It stays in the file.
"""

import asyncio
import json
import logging
import sqlite3
from contextlib import closing

import pytest

from moodle_dl.censoring import censor
from moodle_dl.config import ConfigHelper, UnreadableChoiceError
from moodle_dl.config_kinds import Fields, ListOf, MapOf, Text
from moodle_dl.config_reading import UnreadableSettingError
from moodle_dl.config_schema import CHANNELS, CONFIG, COURSE_OPTIONS
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import download, plan_sync
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.failures import RunFailureKind, classify_failed_run
from moodle_dl.left_out_courses import LeftOutCourse, LeftOutCourseStore, Reason
from moodle_dl.notifications import get_service_class
from tests.conftest import load_configured, make_opts, run_cli, sync, write_config
from tests.fake_moodle import resource_module, section

SECRET = 'do-not-tell-7391'
ODD_VALUES = [
    None,
    True,
    False,
    0,
    1,
    -1,
    2.5,
    1e300,
    '',
    SECRET,
    'false',
    '10',
    [],
    [None],
    [SECRET, 3, {}],
    [[SECRET]],
    {},
    {SECRET: SECRET},
    {'5': [SECRET]},
    {'5': {'excluded_sections': {SECRET: 1}, 'overwrite_name_with': [SECRET]}},
]
KEYS_THAT_END_A_RUN = {
    'download_domains_whitelist': [5],
    'download_domains_blacklist': {'files.invalid': True},
    'exclude_file_extensions': {'pdf': True},
    'max_file_size': -1,
    'always_skip_files': [1, 2],
    'download_path': 5,
    'misc_files_path': ['folder'],
    'restricted_filenames': 'perhaps',
    'options_of_courses': [{'101': {}}],
}
ALGEBRA, DATABASES, PUBLIC = 101, 102, 103


@pytest.fixture
def site(fake_moodle):
    "Two own courses and a public one with one file each"
    for course_id, name in ((ALGEBRA, 'Algebra'), (DATABASES, 'Databases'), (PUBLIC, 'History')):
        url = fake_moodle.add_file(f'{course_id}/mod_resource/content/1/{course_id}.pdf', b'%PDF')
        module = resource_module(course_id * 10, 'File', url, f'{course_id}.pdf', 4, 1)
        contents = [section(course_id, 'Week 1', [module])]
        if course_id == PUBLIC:
            fake_moodle.course_contents[course_id] = contents
        else:
            fake_moodle.add_course(course_id, name, contents)
    fake_moodle.ws['core_course_get_courses_by_field'] = {
        'courses': [{'id': PUBLIC, 'fullname': 'History', 'visible': 1}]
    }
    return fake_moodle


@pytest.fixture
def run(workdir, site, caplog):
    "@return: Runs a whole sync and gives what the log says"
    caplog.set_level(logging.INFO)

    def run_with(**settings) -> str:
        caplog.clear()
        config, opts = load_configured(workdir, site, **settings)
        run_sync(Session(opts, config), RunControl(), [])
        return caplog.text

    return run_with


def load(workdir, **settings) -> ConfigHelper:
    (workdir / 'config.json').write_text(json.dumps(settings), encoding='utf-8')
    config = ConfigHelper(make_opts(workdir))
    config.load()
    return config


def saved_files(workdir) -> set[str]:
    return {path.name for path in workdir.rglob('*.pdf')}


@pytest.mark.parametrize('key', [option.key for option in CONFIG.options])
def test_no_value_breaks_a_getter_or_gets_into_the_log_or_an_error(workdir, caplog, key):
    option = CONFIG[key]
    for value in ODD_VALUES:
        config = load(workdir, **{key: value})
        content = (workdir / 'config.json').read_bytes()

        meaning = config.get_option(key)
        assert meaning is None or option.kind.accepts(meaning) or isinstance(option.kind, ListOf | MapOf | Fields)
        config.get_option_of_course(5, 'overwrite_name_with')
        config.get_saved_name_of_course(5)
        config.get_servers_allowed_without_encryption()
        config.get_language()
        errors = []
        for look in (config.check_settings_of_a_run, config.get_moodle_URL, config.get_token):
            try:
                look()
            except ValueError as error:
                errors.append(str(error))

        assert not any(SECRET in error for error in errors)
        assert (workdir / 'config.json').read_bytes() == content
    # An unknown key of an object can be a typing mistake, and the language is no secret.
    told = [record.getMessage() for record in caplog.records if 'does not know' not in record.getMessage()]
    hosts = [f'{key}.{SECRET} ', f'{key}.5 ']
    told = [text for text in told if not text.startswith(tuple(hosts)) and 'speak the language' not in text]
    assert not any(SECRET in text for text in told)


@pytest.mark.parametrize(
    ('value', 'text'),
    [
        ('max_parallel_downloads', 'a whole number above 0. Its default counts: 10.'),
        ('download_forums', 'true or false. Its default counts: false.'),
        ('write_link', 'true or false. Its default counts: true.'),
        ('download_submissions', 'true or false. It is off.'),
        ('skip_cert_verify', 'true or false. It is off.'),
        ('userid', 'a whole number. It is ignored.'),
    ],
)
def test_the_log_says_once_what_counts_in_place_of_a_wrong_value(workdir, caplog, value, text):
    config = load(workdir, **{value: [SECRET]})
    config.load()

    assert [record.getMessage() for record in caplog.records] == [f'{value} in config.json must be {text}']


def test_a_clear_value_is_used_and_named(workdir, caplog):
    config = load(workdir, download_forums='Yes', write_link='false', max_file_size='10')

    assert (config.get_download_forums(), config.get_option('write_link'), config.get_max_file_size()) == (
        True,
        False,
        10,
    )
    assert caplog.text.count('Its meaning is clear, so it is used anyway.') == 3


def test_an_unknown_key_is_named_once_and_stays(workdir, caplog):
    config = load(
        workdir, download_fourms=SECRET, telegram_token=SECRET, options_of_courses={'5': {'exclude_sections': [1]}}
    )
    config.load()
    config.set_property('download_books', True)

    named = [record.getMessage() for record in caplog.records if 'does not know' in record.getMessage()]
    assert [text.split(' in config.json')[0] for text in named] == [
        'Moodle-DL does not know download_fourms',
        'Moodle-DL does not know options_of_courses.5.exclude_sections',
    ]
    assert SECRET not in caplog.text
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['download_fourms'] == SECRET


@pytest.mark.parametrize('key', KEYS_THAT_END_A_RUN)
def test_a_setting_that_leaves_something_out_or_names_a_folder_ends_the_run(workdir, site, messenger, key):
    telegram = {'token': '1:fake', 'chat_id': '42', 'send_error_msg': True}
    settings = {key: KEYS_THAT_END_A_RUN[key], 'download_linked_files': True}
    write_config(workdir, site, telegram=telegram, language='en', **settings)
    content = (workdir / 'config.json').read_bytes()

    result = run_cli('--path', str(workdir), prepare=messenger.redirect_telegram)

    assert result.returncode == 1
    assert f'Exception: {key}' in result.stdout + result.stderr
    assert 'Nothing was downloaded. Correct it' in result.stdout + result.stderr
    assert site.requests == []
    assert (workdir / 'config.json').read_bytes() == content
    [(_path, body)] = messenger.received
    assert 'can not read a setting' in body['text']
    assert f'{key}' in body['text']


def test_all_settings_that_end_a_run_are_named_together(workdir):
    config = load(workdir, **KEYS_THAT_END_A_RUN, download_linked_files=True)

    with pytest.raises(UnreadableSettingError) as raised:
        config.check_settings_of_a_run()

    assert set(raised.value.keys) == {*KEYS_THAT_END_A_RUN}
    assert classify_failed_run(raised.value) is RunFailureKind.SETTING


@pytest.mark.parametrize('command', [[], ['--logout']])
def test_an_unreadable_folder_never_leads_to_a_second_database(workdir, site, command):
    write_config(workdir, site, misc_files_path=5)

    result = run_cli('--path', str(workdir), *command)

    assert result.returncode == 1
    assert 'misc_files_path in config.json must be a text' in result.stdout + result.stderr
    assert [path.name for path in workdir.iterdir()] == ['config.json']


def test_a_list_of_websites_only_counts_with_linked_files(run, workdir):
    log = run(download_domains_blacklist=[5])

    assert saved_files(workdir) == {'101.pdf', '102.pdf'}
    assert 'download_domains_blacklist[0] in config.json must be a text. It is only needed for linked files' in log


def test_a_setting_that_was_damaged_after_the_scan_stops_the_download(workdir, site):
    config, opts = load_configured(workdir, site)
    session = Session(opts, config)
    plan = asyncio.run(plan_sync(session, RunControl()))
    config.set_property('max_file_size', 'big')

    with pytest.raises(UnreadableSettingError):
        asyncio.run(download(session, plan, RunControl()))

    assert saved_files(workdir) == set()


@pytest.mark.parametrize(
    ('options', 'wrong'),
    [
        ({'excluded_sections': {'12': True}}, 'options_of_courses.101.excluded_sections'),
        ({'excluded_sections': [12, 'Week 1']}, 'options_of_courses.101.excluded_sections[1]'),
        ({'overwrite_name_with': ['Mine']}, 'options_of_courses.101.overwrite_name_with'),
        ({'create_directory_structure': 'perhaps'}, 'options_of_courses.101.create_directory_structure'),
        ([{'excluded_sections': [12]}], 'options_of_courses.101'),
    ],
)
def test_unreadable_options_of_a_course_cost_only_this_course(run, workdir, caplog, options, wrong):
    log = run(options_of_courses={'101': options})

    assert saved_files(workdir) == {'102.pdf'}
    assert f'The course "Algebra" (ID 101) is left out: {wrong} in config.json must be' in log

    assert 'Courses that are still left out: 101 (unreadable options).' in run(options_of_courses={'101': options})


def test_the_files_of_a_course_with_unreadable_options_never_count_as_deleted(run, workdir):
    run()
    run(options_of_courses={'101': {'excluded_sections': 'Week 1'}})

    assert saved_files(workdir) == {'101.pdf', '102.pdf'}
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection:
        assert connection.execute('SELECT count(*) FROM files WHERE deleted = 1').fetchone() == (0,)


@pytest.mark.parametrize('excluded', ['101', 101, ['101'], [101.0], '7, 101'], ids=str)
def test_sections_whose_ids_are_clear_are_left_out(run, workdir, excluded):
    run(options_of_courses={'101': {'excluded_sections': excluded}})

    assert saved_files(workdir) == {'102.pdf'}


@pytest.mark.parametrize(
    ('options', 'folder'),
    [
        ({'overwrite_name_with': 2024}, '2024'),
        ({'overwrite_name_with': '  '}, 'Algebra'),
        ({'overwrite_name_with': ''}, 'Algebra'),
        ([], 'Algebra'),
        (None, 'Algebra'),
    ],
)
def test_the_folder_of_a_course_has_a_name(run, workdir, options, folder):
    run(options_of_courses={'101': options})

    assert (workdir / folder / 'Week 1' / '101.pdf').is_file()


def test_sections_outside_of_the_course_page_can_be_left_out(workdir):
    config = load(workdir, options_of_courses={'101': {'excluded_sections': [-1, -3]}})

    assert config.find_unreadable_options_of_course(101) == ()


def test_a_public_course_with_unreadable_options_is_left_out(run, workdir, site):
    log = run(download_public_course_ids=[PUBLIC], options_of_courses={'103': {'excluded_sections': True}})

    assert saved_files(workdir) == {'101.pdf', '102.pdf'}
    assert 'The public course with the ID 103 is left out: options_of_courses.103.excluded_sections' in log


def test_a_run_of_which_all_courses_are_left_out_does_not_say_that_nothing_is_new(run):
    wrong = {'excluded_sections': True}
    log = run(options_of_courses={'101': wrong, '102': wrong})

    assert 'No course was scanned.' in log
    assert 'No changes found' not in log


def test_an_unreadable_list_of_public_courses_costs_only_these(run, workdir):
    run(download_public_course_ids=[PUBLIC])
    log = run(download_public_course_ids='History')

    assert saved_files(workdir) == {'101.pdf', '102.pdf', '103.pdf'}
    assert 'The public courses are left out: download_public_course_ids in config.json must be' in log


@pytest.mark.parametrize(
    ('before', 'now', 'is_told_again'),
    [
        (Reason.NO_CONTENT, Reason.UNREADABLE_OPTIONS, True),
        (Reason.UNREADABLE_OPTIONS, Reason.NO_CONTENT, True),
        (Reason.UNREADABLE_OPTIONS, Reason.UNREADABLE_OPTIONS, False),
        (Reason.NO_CONTENT, Reason.NO_ACCESS, False),
    ],
)
def test_the_user_hears_again_if_he_has_to_correct_something_else(tmp_path, before, now, is_told_again):
    store = LeftOutCourseStore(str(tmp_path / 'state.db'))
    store.update([LeftOutCourse(5, before)], [], [])
    store.mark_as_notified([5])
    store.mark_as_hidden([5])

    store.update([LeftOutCourse(5, now)], [], [])

    told = set() if is_told_again else {5}
    assert (store.load_notified_ids(), store.load_hidden_ids()) == (told, told)


@pytest.mark.parametrize('value', [1, 'true', 'yes', [True]], ids=str)
def test_only_true_gives_a_permission(workdir, value):
    for option in CONFIG.options:
        # Each text is a command.
        if option.needs_permission is not None and not isinstance(option.kind, Text):
            assert not load(workdir, **{option.key: value}).get_option(option.key), option.key
    config = load(workdir, download_quizzes=True, options_of_courses={'5': {'download_open_quiz_attempts': value}})
    assert not config.should_download_open_quiz_attempts_of(5)


def test_a_wrong_permission_of_a_course_does_not_follow_the_one_for_all_courses(workdir):
    config = load(
        workdir,
        download_quizzes=True,
        download_open_quiz_attempts=True,
        options_of_courses={'5': {'download_open_quiz_attempts': 'no'}},
    )

    assert not config.should_download_open_quiz_attempts_of(5)


def test_a_page_leaves_wrong_values_that_nobody_changed(workdir):
    config = load(workdir, download_forums='perhaps', write_link='false', verbose=[1])
    shown = config.note_what_a_page_shows({'download_forums': False, 'write_link': False, 'verbose': False})

    config.save_settings_of_a_page({'download_forums': False, 'write_link': False, 'verbose': True}, shown)

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved == {'download_forums': 'perhaps', 'write_link': 'false', 'verbose': True}


def test_an_unreadable_choice_of_courses_is_told_first(workdir):
    config = load(workdir, course_filter_mode='both', max_file_size='big')

    with pytest.raises(UnreadableChoiceError):
        config.check_settings_of_a_run()


def test_each_option_of_a_course_that_must_be_readable_can_be_named():
    assert [option.key for option in COURSE_OPTIONS.options if option.must_be_readable] == [
        'overwrite_name_with',
        'create_directory_structure',
        'excluded_sections',
    ]


@pytest.mark.parametrize('channel', CHANNELS)
def test_a_channel_with_a_value_that_nobody_can_read_sends_nothing(channel):
    settings = {
        'telegram': {'token': '1:fake', 'chat_id': '42'},
        'discord': {'webhook_urls': ['https://discord.invalid/hook']},
        'mail': {'sender': 'a', 'server_host': 'b', 'server_port': '587', 'target': 'c'},
        'ntfy': {'topic': 'a', 'server': None},
        'xmpp': {'sender': 'a', 'target': 'b'},
    }[channel]
    service = get_service_class(channel)
    assert service.can_use(settings)

    for key in settings:
        assert not service.can_use({**settings, key: {'a': 1}})
    assert not service.can_use({**settings, 'server': ['https://ntfy.invalid']}) or channel != 'ntfy'
    assert service.wants_error_reports({**settings, 'send_error_msg': 'false'}) is False


def test_a_webhook_that_stands_alone_is_a_secret_too(workdir, caplog):
    load(workdir, discord={'webhook_urls': f'https://discord.com/api/webhooks/1/{SECRET}'})

    assert SECRET not in censor(f'https://discord.com/api/webhooks/1/{SECRET} failed')


def test_sync_reads_numbers_written_as_text(workdir, site):
    config, opts = load_configured(workdir, site, max_file_size='3')

    sync(config, opts)

    assert saved_files(workdir) == set()
