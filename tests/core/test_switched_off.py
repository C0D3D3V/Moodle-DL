"""After a damaged config.json was replaced, a note in the new one says what is off, until the user hides it."""

import contextlib
import json
import logging
import os

import pytest

from moodle_dl import config_file, switched_off
from moodle_dl.cli.switched_off import tell_once_what_is_off
from moodle_dl.config import ConfigHelper
from moodle_dl.config_file import DamagedConfigError
from moodle_dl.config_kinds import Fields, Option, Risk, Switch
from moodle_dl.config_schema import CONFIG, COURSE_OPTIONS
from moodle_dl.core import moved_moodle
from moodle_dl.core.login import CheckedLogin, log_out, save_checked_login
from moodle_dl.core.moved_moodle import AddressChange, follow_moved_moodle
from moodle_dl.core.session import Session
from moodle_dl.switched_off import KEY_OF_THE_NOTE, OPEN_ATTEMPTS, SwitchedOff
from moodle_dl.types import MoodleURL
from tests.config_on_disk import edit, saved_in
from tests.conftest import make_opts

DAMAGED = b'{"token": "a-token",, "send_token_unencrypted_to": []}'
SAVED = {
    'moodle_domain': 'moodle.example',
    'moodle_path': '/',
    'token': 'a-token',
    'userid': 7,
    'version': 2024100700,
    'download_quizzes': True,
    'download_submissions': True,
    'download_lessons': False,
    'download_all_lesson_pages': True,
    'download_kalvidres_and_log_view': True,
    'download_lti_and_log_view': 'true',
    'skip_cert_verify': True,
    'use_all_ciphers': False,
    'send_token_unencrypted_to': ['files.example', 'media.example:8080'],
    'options_of_courses': {
        '1': {'original_name': 'One', 'download_open_quiz_attempts': True},
        '2': {'original_name': 'Two', 'download_open_quiz_attempts': False},
    },
}
LOST = SwitchedOff(
    options=('download_submissions', 'download_kalvidres_and_log_view', 'skip_cert_verify'),
    courses={OPEN_ATTEMPTS: (1,)},
    servers=('files.example', 'media.example:8080'),
    copy='config.json.broken',
)
LOGIN = CheckedLogin(MoodleURL(False, 'moodle.example', '/'), 'new', None, 7, 2024100700, is_account_confirmed=True)


@pytest.fixture(autouse=True)
def no_wait_for_an_editor(monkeypatch):
    monkeypatch.setattr(config_file, '_SECONDS_BETWEEN_READS', 0)


@pytest.fixture
def path(workdir):
    path = workdir / 'config.json'
    path.write_text(json.dumps(SAVED), encoding='utf-8')
    return path


@pytest.fixture
def open_program(workdir, path):
    def open_and_load() -> ConfigHelper:
        config = ConfigHelper(make_opts(workdir))
        config.load()
        return config

    return open_and_load


def save_twice(config: ConfigHelper) -> None:
    "As a page does it: the first try says why it failed."
    with pytest.raises(DamagedConfigError) as error:
        config.set_property('language', 'de')
    error.value.is_known_to_the_user = True
    config.set_property('language', 'de')


REPLACEMENTS = {
    'logout': lambda config: log_out(Session(config.opts, config)),
    'login': lambda config: save_checked_login(Session(config.opts, config), LOGIN),
    'second try of a page': save_twice,
}


@pytest.mark.parametrize('replace_file', REPLACEMENTS.values(), ids=REPLACEMENTS)
def test_the_note_names_exactly_what_had_an_effect(open_program, path, replace_file):
    config = open_program()
    path.write_bytes(DAMAGED)

    replace_file(config)

    assert config.get_switched_off() == LOST
    assert open_program().get_switched_off() == LOST
    assert path.with_name('config.json.broken').read_bytes() == DAMAGED


def test_the_note_switches_nothing_on(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)

    save_twice(config)

    restarted = open_program()
    assert not restarted.get_download_submissions()
    assert restarted.get_view_logging_mods() == []
    assert restarted.get_servers_allowed_without_encryption() == []
    assert not restarted.should_download_open_quiz_attempts_of(1)
    assert 'skip_cert_verify' not in saved_in(path)


@pytest.mark.parametrize(('entry', 'is_named'), [('sh backup.sh', True), (' ', False), (5, False)])
def test_the_command_after_a_download_is_off_until_it_is_entered_again(open_program, path, entry, is_named):
    edit(path, post_sync_command=entry)
    config = open_program()
    path.write_bytes(DAMAGED)

    save_twice(config)

    assert config.get_post_sync_command() is None
    assert config.get_switched_off().has_command is is_named
    edit(path, post_sync_command='sh new.sh')
    assert not open_program().get_switched_off().has_command


def test_open_attempts_of_all_courses_name_no_single_one_and_count_only_with_quizzes(open_program, path):
    edit(path, download_open_quiz_attempts=True)
    with_quizzes = open_program()
    edit(path, download_quizzes=False)
    without_quizzes = open_program()

    for config, is_named in ((with_quizzes, True), (without_quizzes, False)):
        path.write_bytes(DAMAGED)
        save_twice(config)

        found = config.get_switched_off()
        assert found.has_open_attempts_of_all_courses is is_named
        assert found.courses == {}


def test_a_damaged_file_is_replaced_only_after_the_user_has_heard_of_it(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)

    for _ in range(2):
        with pytest.raises(DamagedConfigError):
            config.set_property('language', 'de')

    assert path.read_bytes() == DAMAGED
    assert not path.with_name('config.json.broken').exists()


NO_SAVES_OF_THE_USER = {
    'hide the message': ConfigHelper.forget_switched_off,
    'a run has told it': ConfigHelper.note_that_a_run_told_what_is_off,
    'scan after a move of the Moodle': lambda config: follow_moved_moodle(Session(config.opts, config)),
    'language of the system': lambda config: config.remember_system_language('fr'),
}


@pytest.mark.parametrize('save', NO_SAVES_OF_THE_USER.values(), ids=NO_SAVES_OF_THE_USER)
def test_only_what_the_user_means_as_a_save_replaces_a_damaged_file(open_program, path, save):
    # Without a usable address, a scan takes it out.
    edit(path, moodle_moved_from='no address')
    config = open_program()
    path.write_bytes(DAMAGED)
    save_twice(config)
    damaged_again = DAMAGED + b' '
    path.write_bytes(damaged_again)
    with pytest.raises(DamagedConfigError) as error:
        config.set_property('language', 'en')
    error.value.is_known_to_the_user = True

    with contextlib.suppress(DamagedConfigError):
        save(config)

    assert path.read_bytes() == damaged_again
    assert not path.with_name('config.json.broken2').exists()
    # The yes of the user still counts for his own save.
    config.set_property('language', 'en')
    assert saved_in(path)['language'] == 'en'


def test_the_end_of_a_move_of_the_moodle_replaces_no_damaged_file(open_program, path, monkeypatch):
    config = open_program()
    path.write_bytes(DAMAGED)
    with pytest.raises(DamagedConfigError) as error:
        config.set_property('language', 'en')
    error.value.is_known_to_the_user = True
    # As if the file was damaged right after it was loaded
    monkeypatch.setattr(Session, 'load_config', lambda _session: False)
    old, new = MoodleURL(False, 'moodle.example', '/'), MoodleURL(False, 'new.example', '/')

    moved_moodle._finish(Session(config.opts, config), AddressChange(old, new))

    assert path.read_bytes() == DAMAGED


def test_a_file_that_was_damaged_in_another_way_since_then_is_told_first(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)
    with pytest.raises(DamagedConfigError) as error:
        config.set_property('language', 'de')
    error.value.is_known_to_the_user = True
    half_corrected = DAMAGED.replace(b',,', b', x')
    path.write_bytes(half_corrected)

    with pytest.raises(DamagedConfigError):
        config.set_property('language', 'de')

    assert path.read_bytes() == half_corrected


def test_a_file_that_was_repaired_since_then_is_used(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)
    with pytest.raises(DamagedConfigError) as error:
        config.set_property('language', 'de')
    error.value.is_known_to_the_user = True
    path.write_text(json.dumps({**SAVED, 'max_file_size': 5}), encoding='utf-8')

    config.set_property('language', 'de')

    assert saved_in(path) == {**SAVED, 'max_file_size': 5, 'language': 'de'}
    assert not path.with_name('config.json.broken').exists()


def test_the_error_names_the_place_but_nothing_of_the_content(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)

    with pytest.raises(DamagedConfigError) as error:
        config.set_property('language', 'de')

    assert 'line 1 column' in error.value.reason
    assert 'a-token' not in error.value.reason + str(error.value)


def test_what_the_user_allows_in_the_same_save_is_not_named(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)
    with pytest.raises(DamagedConfigError) as error:
        config.set_property('download_submissions', True)
    error.value.is_known_to_the_user = True

    config.set_property('download_submissions', True)

    assert config.get_download_submissions()
    assert 'download_submissions' not in config.get_switched_off().options


def test_the_note_shrinks_and_does_not_grow_again_when_the_user_switches_something_off(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)
    save_twice(config)

    config.set_property('download_submissions', True)
    config.allow_servers_without_encryption(['files.example'])
    config.update_options_of_course(1, {'download_open_quiz_attempts': True})
    config.set_property('download_submissions', False)

    switched_off = open_program().get_switched_off()
    assert switched_off.options == ('download_kalvidres_and_log_view', 'skip_cert_verify')
    assert switched_off.servers == ('media.example:8080',)
    assert switched_off.courses == {}
    for key in switched_off.options:
        config.set_property(key, True)
    config.allow_servers_without_encryption(['media.example:8080'])
    assert config.get_switched_off() == SwitchedOff(copy='config.json.broken')


def test_a_second_damaged_file_joins_both_lists_and_names_the_newer_copy(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)
    save_twice(config)
    config.set_property('use_all_ciphers', True)
    path.write_bytes(DAMAGED + b' ')

    save_twice(config)

    switched_off = config.get_switched_off()
    assert switched_off.options == (*LOST.options, 'use_all_ciphers')
    assert (switched_off.courses, switched_off.servers) == (LOST.courses, LOST.servers)
    assert switched_off.copy == 'config.json.broken2'


def test_an_older_copy_with_the_same_content_is_named(open_program, path):
    path.with_name('config.json.broken').write_bytes(b'something else')
    path.with_name('config.json.broken2').write_bytes(DAMAGED)
    config = open_program()
    path.write_bytes(DAMAGED)

    log_out(Session(config.opts, config))

    assert config.get_switched_off().copy == 'config.json.broken2'
    assert not path.with_name('config.json.broken3').exists()


def test_a_program_that_never_read_the_settings_only_names_the_copy(workdir, path):
    path.write_bytes(DAMAGED)
    config = ConfigHelper(make_opts(workdir))

    save_checked_login(Session(config.opts, config), LOGIN)

    assert config.get_switched_off() == SwitchedOff(copy='config.json.broken')


def test_a_copy_that_somebody_has_deleted_is_not_named(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)
    save_twice(config)

    path.with_name('config.json.broken').unlink()

    assert config.get_switched_off().copy == ''


def test_hiding_the_note_is_for_good_and_no_changed_setting(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)
    save_twice(config)
    other_program = open_program()
    config.load()

    config.forget_switched_off()

    assert KEY_OF_THE_NOTE not in saved_in(path)
    assert config.get_switched_off() is None
    assert config.load() is False
    assert other_program.load() is False
    config.set_property('language', 'en')
    assert open_program().get_switched_off() is None


def test_hiding_keeps_what_another_program_has_noted_since_then(open_program, path):
    config = open_program()
    path.write_bytes(DAMAGED)
    save_twice(config)
    other_program = open_program()
    other_program.set_property('use_all_ciphers', True)
    path.write_bytes(DAMAGED + b' ')
    save_twice(other_program)

    config.forget_switched_off()

    assert 'use_all_ciphers' in config.get_switched_off().options


@pytest.mark.parametrize(
    'note',
    [
        5,
        'x',
        [],
        {},
        {'options': 7, 'courses': 7, 'servers': 'files.example', 'copy': ['x']},
        {'options': [[], None, 'token'], 'servers': [None, '/', 'x' * 100_000]},
        {'courses': {OPEN_ATTEMPTS: [True, -1, '1', 1.5], 'token': [1], 'new': 5}},
        {'courses': {OPEN_ATTEMPTS: {'1': 2}}},
        {'copy': '../../secret', 'is_told_by_a_run': 'yes'},
        {'copy': 'config.json.broken\n'},
    ],
)
def test_a_broken_note_breaks_nothing(open_program, path, note):
    edit(path, **{KEY_OF_THE_NOTE: note})

    config = open_program()
    config.set_property('language', 'de')

    assert config.get_switched_off() == (SwitchedOff() if note and isinstance(note, dict) else None)
    assert open_program().get_property('language') == 'de'


def test_what_a_newer_version_has_noted_stays(open_program, path):
    note_of_a_newer_version = {'options': ['download_submissions', 'new'], 'courses': {'new': [5]}, 'more': 1}
    edit(path, download_submissions=False, **{KEY_OF_THE_NOTE: note_of_a_newer_version})
    config = open_program()

    config.set_property('download_submissions', True)
    config.note_that_a_run_told_what_is_off()
    path.write_bytes(DAMAGED)
    save_twice(config)

    note = saved_in(path)[KEY_OF_THE_NOTE]
    assert note['options'] == [*LOST.options, 'new']
    assert note['courses'] == {OPEN_ATTEMPTS: [1], 'new': [5]}
    assert note['more'] == 1


INVENTED = Option('download_invented', Switch(), 'A text', False, needs_permission=Risk.SEEN_BY_TEACHERS)


@pytest.mark.parametrize('option', [INVENTED, CONFIG['download_submissions']], ids=lambda option: option.key)
def test_one_entry_in_the_schema_is_enough_for_a_new_permission_of_a_course(
    open_program, path, monkeypatch, caplog, option
):
    monkeypatch.setattr(switched_off, 'COURSE_OPTIONS', Fields((*COURSE_OPTIONS.options, option)))
    courses = {'1': {option.key: True, 'excluded_sections': [3]}, '2': {option.key: False}, '3': {option.key: True}}
    edit(path, download_submissions=False, options_of_courses=courses)
    config = open_program()
    path.write_bytes(DAMAGED)

    save_twice(config)

    assert saved_in(path)['options_of_courses'] == {'1': {'excluded_sections': [3]}, '2': {option.key: False}, '3': {}}
    assert config.get_switched_off().courses == {option.key: (1, 3)}
    caplog.clear()
    tell_once_what_is_off(config)
    assert f'{option.key} of the course 1; {option.key} of the course 3' in warnings_of(caplog)
    config.set_property('options_of_courses', {'1': {option.key: True}, '2': {}, '3': {}})
    assert config.get_switched_off().courses == {option.key: (3,)}


def test_one_entry_in_the_schema_is_enough_for_a_new_permission_of_all_courses(open_program, path, monkeypatch):
    dependent = Option(
        'download_more', Switch(), 'A text', False, needs_permission=Risk.SEEN_BY_TEACHERS, only_with=INVENTED.key
    )
    monkeypatch.setattr(switched_off, 'CONFIG', Fields((*CONFIG.options, INVENTED, dependent)))
    edit(path, download_invented=True, download_more=True)
    with_both = open_program()
    edit(path, download_invented=False)
    without_effect = open_program()

    for config, named in ((with_both, {'download_invented', 'download_more'}), (without_effect, set())):
        path.write_bytes(DAMAGED)
        save_twice(config)

        assert not saved_in(path).get('download_more')
        assert {*config.get_switched_off().options} - {*LOST.options} == named


def test_a_switch_of_the_course_counts_for_the_option_that_needs_it(open_program, path, monkeypatch):
    monkeypatch.setattr(
        switched_off,
        'COURSE_OPTIONS',
        Fields((*COURSE_OPTIONS.options, Option('download_quizzes', Switch(), 'A text'))),
    )
    courses = {
        '1': {OPEN_ATTEMPTS: True},
        '2': {OPEN_ATTEMPTS: True, 'download_quizzes': True},
        '3': {OPEN_ATTEMPTS: True, 'download_quizzes': False},
    }
    edit(path, options_of_courses=courses)
    with_quizzes = open_program()
    edit(path, download_quizzes=False)
    without_quizzes = open_program()

    for config, named in ((with_quizzes, (1, 2)), (without_quizzes, (2,))):
        path.write_bytes(DAMAGED)
        save_twice(config)

        assert config.get_switched_off().courses == {OPEN_ATTEMPTS: named}


@pytest.mark.parametrize(
    ('courses', 'is_named'),
    [
        ({'5': {'download_quizzes': True}}, True),
        ({'5': {'download_quizzes': True, OPEN_ATTEMPTS: False}}, False),
        ({'5': {'download_quizzes': False}, '6': {}}, False),
    ],
)
def test_an_option_for_all_courses_counts_if_one_course_switches_on_what_it_needs(
    open_program, path, monkeypatch, courses, is_named
):
    quizzes = Option('download_quizzes', Switch(), 'A text')
    monkeypatch.setattr(switched_off, 'COURSE_OPTIONS', Fields((*COURSE_OPTIONS.options, quizzes)))
    edit(path, download_quizzes=False, download_open_quiz_attempts=True, options_of_courses=courses)
    config = open_program()
    path.write_bytes(DAMAGED)

    save_twice(config)

    assert config.get_switched_off().has_open_attempts_of_all_courses is is_named


def test_what_is_off_for_all_courses_is_not_named_for_one_too(open_program, path):
    edit(path, download_open_quiz_attempts=True)
    config = open_program()
    path.write_bytes(DAMAGED)
    save_twice(config)
    config.update_options_of_course(1, {OPEN_ATTEMPTS: True})
    path.write_bytes(DAMAGED + b' ')

    save_twice(config)

    assert config.get_switched_off().has_open_attempts_of_all_courses
    assert config.get_switched_off().courses == {}


def test_a_course_without_a_possible_number_is_not_noted(open_program, path):
    options = {'download_open_quiz_attempts': True}
    edit(path, options_of_courses={'0': options, '1': options, '9' * 30: options})
    config = open_program()
    path.write_bytes(DAMAGED)

    save_twice(config)

    assert saved_in(path)[KEY_OF_THE_NOTE]['courses'] == {OPEN_ATTEMPTS: [1]}


def test_the_log_names_the_same_as_the_note(open_program, path, caplog):
    config = open_program()
    path.write_bytes(DAMAGED)

    save_twice(config)

    assert (
        'These settings are off now, because config.json was damaged: download_submissions;'
        ' download_kalvidres_and_log_view; skip_cert_verify; download_open_quiz_attempts of the course 1;'
        ' send_token_unencrypted_to for files.example, media.example:8080'
    ) in warnings_of(caplog).split('\n')


def warnings_of(caplog) -> str:
    return '\n'.join(record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING)


def test_a_run_without_a_window_says_it_once_and_the_window_still_has_it(open_program, path, caplog):
    config = open_program()
    path.write_bytes(DAMAGED)
    save_twice(config)
    caplog.clear()

    tell_once_what_is_off(open_program())
    first = warnings_of(caplog)
    caplog.clear()
    tell_once_what_is_off(open_program())

    for name in (*LOST.options, *LOST.servers, 'course 1', 'config.json.broken', 'The key to your account can'):
        assert name in first
    assert 'use_all_ciphers' not in first
    assert warnings_of(caplog) == ''
    assert open_program().get_switched_off().options == LOST.options


@pytest.mark.parametrize(
    ('note', 'advice', 'wrong_advice'),
    [
        (
            {'options': ['skip_cert_verify', 'use_all_ciphers']},
            '`--skip-cert-verify --use-all-ciphers`',
            ('--config', 'downloaded', '--send-token'),
        ),
        (
            {'servers': ['files.example']},
            '`--send-token-unencrypted-to SERVER`',
            ('--config', 'checks of the connection', '--skip-cert-verify'),
        ),
        ({'options': ['download_lessons']}, '`moodle-dl --config`', ('--skip-cert-verify', '--send-token')),
        (
            {'courses': {OPEN_ATTEMPTS: [1]}},
            'again in the window or in config.json',
            ('--config', '--skip-cert-verify', '--send-token'),
        ),
    ],
)
def test_a_run_only_advises_what_helps(workdir, open_program, path, caplog, note, advice, wrong_advice):
    path.write_text(json.dumps({KEY_OF_THE_NOTE: note}), encoding='utf-8')

    tell_once_what_is_off(open_program())

    said = warnings_of(caplog)
    assert advice in said
    assert not [text for text in wrong_advice if text in said]


def test_the_way_to_connect_again_stands_before_the_wizard_that_needs_a_connection(open_program, path, caplog):
    note = {'options': ['download_lessons', 'skip_cert_verify']}
    path.write_text(json.dumps({KEY_OF_THE_NOTE: note}), encoding='utf-8')

    tell_once_what_is_off(open_program())

    assert 0 < warnings_of(caplog).index('--skip-cert-verify') < warnings_of(caplog).index('--config')


def test_a_quiet_run_leaves_it_to_the_next_one(open_program, path, caplog):
    config = open_program()
    path.write_bytes(DAMAGED)
    save_twice(config)

    with caplog.at_level(logging.ERROR):
        tell_once_what_is_off(config)

    assert not config.get_switched_off().is_told_by_a_run


@pytest.mark.skipif(os.name == 'nt' or getattr(os, 'geteuid', lambda: 1)() == 0, reason='needs refused rights')
def test_a_file_that_may_not_be_opened_is_never_called_damaged(open_program, path):
    config = open_program()
    path.chmod(0)
    try:
        with pytest.raises(OSError) as error:
            config.set_property('language', 'de')
    finally:
        path.chmod(0o600)

    assert not isinstance(error.value, DamagedConfigError)
