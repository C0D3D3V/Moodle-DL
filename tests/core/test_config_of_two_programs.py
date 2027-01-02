"""The window, the command line and an editor have the same config.json open. No save takes back a change of another."""

import errno
import itertools
import json
import logging
import os
import threading
import time
from types import SimpleNamespace

import pytest

from moodle_dl import config_file, file_lock
from moodle_dl.censoring import censor
from moodle_dl.config import ConfigHelper
from moodle_dl.config_file import ConfigFile
from moodle_dl.core.login import CheckedLogin, log_out, save_checked_login
from moodle_dl.core.session import Session
from moodle_dl.file_lock import FileLock
from moodle_dl.moodle.cookie_handler import CookieHandler
from moodle_dl.moodle.core_handler import CoreHandler
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import BadStatusError, RequestHelper
from moodle_dl.switched_off import KEY_OF_THE_NOTE, SwitchedOff, note_from
from moodle_dl.types import MoodleURL
from tests.config_on_disk import edit, saved_in
from tests.conftest import make_opts, sync
from tests.other_program import OtherProgram
from tests.waiting import LIMIT_SECONDS

LOGIN = {'token': 'a-token', 'privatetoken': 'a-private-token', 'userid': 7, 'version': 2024100700}
SAVED = {
    'moodle_domain': 'moodle.example',
    'moodle_path': '/',
    **LOGIN,
    'send_token_unencrypted_to': ['files.example'],
    'always_skip_files': ['1/a.pdf'],
    'telegram': {'token': '1:fake', 'chat_id': '42'},
    'options_of_courses': {'1': {'original_name': 'One'}},
}
SITE = MoodleURL(False, 'moodle.example', '/')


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


@pytest.fixture
def program(open_program):
    return open_program()


@pytest.fixture
def start(tmp_path):
    programs = []

    def start_program(code: str, *args: str) -> OtherProgram:
        programs.append(OtherProgram(tmp_path / f'signs{len(programs)}', code, *args))
        return programs[-1]

    yield start_program
    for other in programs:
        other.clean_up()


def files_beside(path) -> set[str]:
    return {file.name for file in path.parent.glob('config*')} - {path.name}


CHANGES = {
    'logout': lambda config: config.remove_login(),
    'new login': lambda config: config.save_login(SITE, 'new-token', 'new-private-token', 8, 2024100700),
    'withdrawn server': lambda config: config.withdraw_servers_allowed_without_encryption(),
    'skipped file': lambda config: config.set_property('always_skip_files', ['1/a.pdf', '1/b.pdf']),
    'setting': lambda config: config.set_property('download_forums', True),
    'paused channel': lambda config: config.pause_notifications('telegram'),
    'options of a course': lambda config: config.update_options_of_course(2, {'original_name': 'Two'}),
    'public course': lambda config: config.add_public_course(5, 'Five'),
}


@pytest.mark.parametrize('change', CHANGES.values(), ids=CHANGES)
def test_a_change_of_another_program_survives_the_next_save(open_program, path, change):
    window, command_line = open_program(), open_program()
    change(command_line)
    changed = saved_in(path)

    window.set_property('language', 'de')

    assert saved_in(path) == {**changed, 'language': 'de'}
    assert window.get_properties(changed) == changed


def test_parts_of_the_same_object_come_together(open_program, path):
    window, command_line = open_program(), open_program()

    command_line.update_options_of_course(1, {'overwrite_name_with': 'Mine'})
    command_line.update_notification_config('telegram', {'chat_id': '43'})
    window.update_options_of_course(1, {'excluded_sections': [3]})
    window.update_notification_config('telegram', {'send_error_msg': True})

    assert saved_in(path)['options_of_courses'] == {
        '1': {'original_name': 'One', 'overwrite_name_with': 'Mine', 'excluded_sections': [3]}
    }
    assert saved_in(path)['telegram'] == {'token': '1:fake', 'chat_id': '43', 'send_error_msg': True}


def test_the_same_login_is_saved_again_after_a_logout_elsewhere(open_program, path):
    window, command_line = open_program(), open_program()
    command_line.remove_login()

    window.save_login(SITE, LOGIN['token'], LOGIN['privatetoken'], LOGIN['userid'], LOGIN['version'])

    assert saved_in(path).items() >= LOGIN.items()


def test_a_private_token_of_another_login_does_not_stay(open_program, path):
    window, command_line = open_program(), open_program()
    command_line.save_login(SITE, 'new-token', 'new-private-token', 8, 2024100700)

    window.save_login(SITE, LOGIN['token'], None, LOGIN['userid'], LOGIN['version'])

    assert saved_in(path)['token'] == LOGIN['token']
    assert 'privatetoken' not in saved_in(path)


def test_an_editor_that_saves_in_the_middle_of_a_save_loses_nothing(program, path):
    with program.in_one_write():
        program.set_property('language', 'de')
        program.remove_property('always_skip_files')
        edit(path, download_forums=True, token=None)

    saved = saved_in(path)
    assert (saved['language'], saved['download_forums']) == ('de', True)
    assert not {'token', 'always_skip_files'} & set(saved)
    assert program.get_property_or('token') is None


def test_what_a_save_takes_over_is_a_change_for_the_next_load(program, path):
    edit(path, token='new-token')
    program.set_property('language', 'de')

    assert [program.load(), program.load()] == [True, False]


def test_an_own_save_is_no_change_for_the_next_load(program):
    program.set_property('language', 'de')

    assert not program.load()


def test_a_token_of_another_program_is_censored(program, path):
    edit(path, token='token-of-somebody-else')

    program.set_property('language', 'de')

    assert 'token-of-somebody-else' not in censor('https://moodle.example/?token=token-of-somebody-else')


DAMAGED = b'{"token": "a-token", "download_forums": true,,}'


@pytest.mark.parametrize('content', [DAMAGED, b'[]', b'\xff', b'[' * 100_000], ids=['typo', 'list', 'bytes', 'nested'])
def test_a_file_that_was_damaged_in_the_meantime_stays_as_it_is(program, path, monkeypatch, content):
    monkeypatch.setattr(config_file, '_SECONDS_BETWEEN_READS', 0)
    path.write_bytes(content)

    for change in CHANGES.values():
        with pytest.raises(OSError, match='could not be loaded') as error:
            change(program)
        assert 'a-token' not in str(error.value)

    assert path.read_bytes() == content
    assert files_beside(path) == set()
    assert program.get_properties(SAVED) == SAVED


def test_a_save_goes_on_after_the_file_was_repaired(program, path):
    path.write_bytes(DAMAGED)
    with pytest.raises(OSError, match='could not be loaded'):
        program.set_property('language', 'de')
    path.write_text('{"a": 1}', encoding='utf-8')

    program.set_property('language', 'de')

    assert saved_in(path) == {'a': 1, 'language': 'de'}


def damage_and_scan(program, path) -> None:
    path.write_bytes(DAMAGED)
    with pytest.raises(ConfigHelper.NoConfigError):
        program.load()


def test_a_damaged_file_that_a_scan_has_reported_stays_as_it_is(program, path):
    damage_and_scan(program, path)

    for change in CHANGES.values():
        with pytest.raises(OSError, match='could not be loaded'):
            change(program)

    assert path.read_bytes() == DAMAGED
    assert files_beside(path) == set()


NEW_LOGIN = CheckedLogin(SITE, 'new-token', 'new-private-token', 7, 2024100700, is_account_confirmed=True)
LOGIN_CHANGES = {'logout': log_out, 'login': lambda session: save_checked_login(session, NEW_LOGIN)}
PERMISSIONS = {
    'send_token_unencrypted_to': ['files.example'],
    'skip_cert_verify': True,
    'download_lessons': True,
    'download_lti_and_log_view': True,
    'download_open_quiz_attempts': True,
}


@pytest.mark.parametrize('change', LOGIN_CHANGES.values(), ids=LOGIN_CHANGES)
@pytest.mark.parametrize('moment', ['before', 'during the save'])
def test_a_logout_and_a_login_replace_a_damaged_file_without_old_permissions(
    open_program, workdir, path, monkeypatch, caplog, change, moment
):
    "The window advises to log out and in again. Nobody can read which permissions are withdrawn in the damaged file."
    attempts = {'original_name': 'One', 'download_open_quiz_attempts': True}
    edit(
        path,
        download_quizzes=True,
        **PERMISSIONS,
        options_of_courses={'1': attempts, '2': {'download_open_quiz_attempts': False}},
    )
    program = open_program()
    if moment == 'before':
        damage_and_scan(program, path)
    else:
        read, reads = ConfigFile.read, []

        def damage_after_the_first_read(file):
            reads.append(path.write_bytes(DAMAGED) if reads else None)
            return read(file)

        monkeypatch.setattr(ConfigFile, 'read', damage_after_the_first_read)

    change(Session(make_opts(workdir), program))

    saved = saved_in(path)
    assert (path.parent / 'config.json.broken').read_bytes() == DAMAGED
    assert saved.get('token') == ('new-token' if change is LOGIN_CHANGES['login'] else None)
    assert not PERMISSIONS.keys() & saved.keys()
    assert saved['options_of_courses'] == {'1': {'original_name': 'One'}, '2': {'download_open_quiz_attempts': False}}
    assert saved['telegram'] == SAVED['telegram']
    assert 'skip_cert_verify' in caplog.text
    # It was on for all courses, so the log names no single one.
    assert 'download_open_quiz_attempts;' in caplog.text
    assert 'of the course' not in caplog.text


@pytest.mark.parametrize('change', LOGIN_CHANGES.values(), ids=LOGIN_CHANGES)
@pytest.mark.parametrize('is_damaged', [True, False])
@pytest.mark.parametrize('flags', [[], ['--skip-cert-verify']])
def test_a_withdrawn_permission_counts_at_once_after_a_logout_and_a_login(workdir, path, change, is_damaged, flags):
    edit(path, skip_cert_verify=True, allow_insecure_ssl=True)
    opts = make_opts(workdir, *flags)
    session = Session(opts, ConfigHelper(opts))
    session.load_config()
    assert opts.skip_cert_verify and opts.allow_insecure_ssl
    if is_damaged:
        path.write_bytes(DAMAGED)
    else:
        edit(path, skip_cert_verify=False, allow_insecure_ssl=None)

    change(session)

    assert opts.skip_cert_verify is bool(flags)
    assert opts.allow_insecure_ssl is False


def test_a_logout_without_a_login_leaves_a_damaged_file_and_the_permissions(workdir, path, caplog):
    edit(path, token=None)
    opts = make_opts(workdir)
    session = Session(opts, ConfigHelper(opts))
    session.load_config()
    path.write_bytes(DAMAGED)

    assert not log_out(session)

    assert path.read_bytes() == DAMAGED
    assert session.config.get_property('send_token_unencrypted_to') == ['files.example']
    # So the log names it as soon as it is really off.
    save_checked_login(session, NEW_LOGIN)
    assert 'send_token_unencrypted_to' in caplog.text


@pytest.mark.parametrize('change', LOGIN_CHANGES.values(), ids=LOGIN_CHANGES)
def test_a_file_that_can_not_be_opened_is_never_replaced(workdir, path, program, monkeypatch, change):
    "A virus scanner on Windows can hold a healthy one."
    monkeypatch.setattr(config_file, '_SECONDS_BETWEEN_READS', 0)
    before = path.read_bytes()

    def refuse(_file):
        raise PermissionError(errno.EACCES, 'Permission denied')

    with monkeypatch.context() as patch:
        patch.setattr(ConfigFile, '_read_once', refuse)
        with pytest.raises(OSError, match='could not be loaded'):
            change(Session(make_opts(workdir), program))

    assert path.read_bytes() == before
    assert files_beside(path) == set()


def test_a_program_that_could_never_read_the_file_replaces_it_and_keeps_a_copy(workdir, path):
    config = ConfigHelper(make_opts(workdir))
    damage_and_scan(config, path)

    config.set_property('language', 'de')

    note = note_from(SwitchedOff(copy='config.json.broken'), None)
    assert saved_in(path) == {'language': 'de', KEY_OF_THE_NOTE: note}
    assert (path.parent / 'config.json.broken').read_bytes() == DAMAGED


def test_after_a_repair_the_next_damage_is_not_replaced(workdir, path):
    config = ConfigHelper(make_opts(workdir))
    damage_and_scan(config, path)
    path.write_text(json.dumps(SAVED), encoding='utf-8')
    with config.in_one_write():
        pass
    path.write_bytes(DAMAGED)

    with pytest.raises(OSError, match='could not be loaded'):
        config.set_property('language', 'de')

    assert path.read_bytes() == DAMAGED


def test_a_file_that_is_damaged_after_the_first_look_at_it_is_not_replaced(workdir, path):
    config = ConfigHelper(make_opts(workdir))

    with pytest.raises(OSError, match='could not be loaded'), config.in_one_write():
        config.set_property('language', 'de')
        path.write_bytes(DAMAGED)

    assert path.read_bytes() == DAMAGED


@pytest.mark.parametrize('moment', ['before', 'during the save'])
def test_a_file_that_is_missing_for_a_moment_is_not_replaced_with_old_settings(program, path, monkeypatch, moment):
    "Many editors take the old file away before the new one is there."
    edit(path, token=None, send_token_unencrypted_to=None)
    new_content = path.read_bytes()

    def bring_the_file_back(_seconds):
        path.write_bytes(new_content)

    monkeypatch.setattr(config_file, 'time', SimpleNamespace(monotonic=time.monotonic, sleep=bring_the_file_back))
    if moment == 'before':
        path.unlink()
        program.set_property('language', 'de')
    else:
        with program.in_one_write():
            program.set_property('language', 'de')
            path.unlink()

    assert saved_in(path) == {**json.loads(new_content), 'language': 'de'}


def test_a_file_that_is_deleted_during_a_save_brings_no_login_back(program, path):
    edit(path, token=None, send_token_unencrypted_to=None)
    expected = {**saved_in(path), 'language': 'de'}

    with program.in_one_write():
        program.set_property('language', 'de')
        path.unlink()

    assert saved_in(path) == expected


def test_a_file_that_is_written_at_the_moment_is_read_once_more(program, path, monkeypatch):
    path.write_bytes(DAMAGED)

    def finish_the_file(_seconds):
        path.write_text('{"a": 1}', encoding='utf-8')

    monkeypatch.setattr(config_file, 'time', SimpleNamespace(monotonic=time.monotonic, sleep=finish_the_file))

    program.set_property('language', 'de')

    assert saved_in(path) == {'a': 1, 'language': 'de'}


def test_a_deleted_file_comes_back_with_all_settings(program, path):
    path.unlink()

    program.set_property('language', 'de')

    assert saved_in(path) == {**SAVED, 'language': 'de'}


def test_a_new_beginning_keeps_nothing_of_the_old_file(workdir, path):
    config = ConfigHelper(make_opts(workdir))
    config.begin_anew()

    config.set_property('language', 'de')
    edit(path, a=1)
    config.set_property('verbose', True)

    assert saved_in(path) == {'language': 'de', 'a': 1, 'verbose': True}


def test_a_block_without_a_change_writes_nothing(program, path, monkeypatch):
    monkeypatch.setattr(ConfigFile, 'replace', lambda *_: pytest.fail('nothing has changed'))
    edit(path, language='de')

    with program.in_one_write():
        pass

    assert program.get_property('language') == 'de'


SAVE_OFTEN = """
from moodle_dl import config_file
from moodle_dl.config import ConfigHelper
from moodle_dl.main import get_parser, post_process_opts
from moodle_dl.types import MoodleDlOpts
folder, key, number = sys.argv[1:]
config = ConfigHelper(post_process_opts(MoodleDlOpts(**vars(get_parser().parse_args(['--path', folder])))))
config.load()
# The lock has no order, so one program can wait for most saves of the others.
config_file._LONGEST_WAIT_SECONDS = 30
say_ready()
wait_for_the_end()
for _ in range(int(number)):
    with config.in_one_write():
        config.set_property(key, config.get_property_or(key, 0) + 1)
        config.set_property('all', config.get_property_or('all', 0) + 1)
"""
SAVES_OF_EACH = 15


def test_all_saves_of_three_programs_arrive(start, workdir, path):
    programs = [start(SAVE_OFTEN, str(workdir), key, str(SAVES_OF_EACH)) for key in 'abc']
    for program in programs:
        # They wait for it only to begin together.
        program.allow_the_end()

    for program in programs:
        program.let_it_end()

    saved = saved_in(path)
    assert [saved.get(key) for key in ('a', 'b', 'c', 'all')] == [SAVES_OF_EACH] * 3 + [3 * SAVES_OF_EACH]
    assert saved.items() >= SAVED.items()
    assert files_beside(path) == set()


def test_all_saves_of_threads_arrive(open_program, path, monkeypatch):
    "Two of them share one object, as the pages and the workers of the window do."
    monkeypatch.setattr(config_file, '_LONGEST_WAIT_SECONDS', LIMIT_SECONDS)
    shared = open_program()
    keys = ('max_file_size', 'userid', 'version')
    errors = []

    def save_often(config: ConfigHelper, key: str) -> None:
        try:
            for number in range(SAVES_OF_EACH):
                config.set_property(key, number)
        except BaseException as error:
            errors.append(error)

    threads = [
        threading.Thread(target=save_often, args=(config, key), daemon=True)
        for config, key in zip((shared, shared, open_program()), keys, strict=True)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(LIMIT_SECONDS)

    assert not errors
    assert [saved_in(path).get(key) for key in keys] == [SAVES_OF_EACH - 1] * 3
    assert files_beside(path) == set()


HOLD_THE_LOCK = """
from moodle_dl.config_file import ConfigFile
with ConfigFile(Path(sys.argv[1])).reserved_for_a_save():
    say_ready()
    wait_for_the_end()
"""


@pytest.fixture
def short_wait(monkeypatch):
    monkeypatch.setattr(config_file, '_LONGEST_WAIT_SECONDS', 0.05)


def test_a_program_that_saves_for_too_long_is_an_error(start, program, path, short_wait):
    start(HOLD_THE_LOCK, str(path))
    before = path.read_bytes()

    with pytest.raises(OSError) as error:
        program.set_property('language', 'de')

    assert error.value.errno == errno.EBUSY
    assert path.read_bytes() == before
    assert program.get_property_or('language') is None


def test_a_killed_program_blocks_no_save(start, program, path, monkeypatch):
    # Windows gives the lock back a moment after the end of the program.
    monkeypatch.setattr(config_file, '_LONGEST_WAIT_SECONDS', LIMIT_SECONDS)
    start(HOLD_THE_LOCK, str(path)).kill()

    program.set_property('language', 'de')

    assert saved_in(path)['language'] == 'de'
    assert files_beside(path) == set()


def test_a_save_after_an_error_finds_the_lock_free(program, path, short_wait):
    with pytest.raises(RuntimeError), program.in_one_write():
        raise RuntimeError

    program.set_property('language', 'de')

    assert saved_in(path)['language'] == 'de'


@pytest.mark.parametrize('number', [errno.EROFS, errno.EACCES, errno.ENOSPC, errno.EIO])
def test_a_save_works_where_no_lock_is_possible(program, path, monkeypatch, number):
    def refuse(_lock):
        raise OSError(number, os.strerror(number))

    monkeypatch.setattr(FileLock, 'try_acquire', refuse)
    monkeypatch.setattr(config_file, '_LONGEST_REFUSAL_SECONDS', 0)
    edit(path, download_forums=True)

    program.set_property('language', 'de')

    assert saved_in(path) == {**SAVED, 'download_forums': True, 'language': 'de'}


def test_a_lock_file_that_is_just_being_deleted_is_no_sign_of_a_protected_folder(program, monkeypatch):
    "Windows refuses it for a moment, also late in the wait for other programs."
    answers = iter([False, False, PermissionError(errno.EACCES, 'Permission denied'), True])
    times = iter(range(0, 100, 2))

    def answer(_lock) -> bool:
        result = next(answers)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(config_file, '_LONGEST_WAIT_SECONDS', 100)
    monkeypatch.setattr(config_file, '_LONGEST_REFUSAL_SECONDS', 1)
    clock = SimpleNamespace(monotonic=lambda: next(times), sleep=lambda _seconds: None)
    monkeypatch.setattr(config_file, 'time', clock)
    monkeypatch.setattr(FileLock, 'try_acquire', answer)

    program.set_property('language', 'de')

    assert next(answers, None) is None


@pytest.fixture
def drive_without_locks(monkeypatch):
    monkeypatch.setattr(file_lock, '_try_to_lock', lambda _descriptor: file_lock._Result.NOT_SUPPORTED)


def test_a_lock_file_left_behind_on_a_drive_without_locks_goes(program, path, drive_without_locks, short_wait):
    lock_path = path.with_name('config.json.lock')
    lock_path.touch()

    with program.in_one_write():
        program.set_property('language', 'de')
        # The other programs wait for this save.
        assert lock_path.exists()

    assert saved_in(path)['language'] == 'de'
    assert files_beside(path) == set()


@pytest.mark.parametrize('moment', ['before the end of the wait', 'during the removal'])
def test_a_save_waits_for_a_program_that_was_faster_to_take_over_a_lock_file(
    program, path, drive_without_locks, short_wait, monkeypatch, moment
):
    lock_path = path.with_name('config.json.lock')
    lock_path.touch()
    is_other_program_saving = False

    def let_the_other_program_take_over(*_) -> bool:
        nonlocal is_other_program_saving
        # A new file can get the number of the old one, so only its time is sure to be another one.
        os.utime(lock_path, ns=(1, 1))
        is_other_program_saving = True
        return False

    def sleep(_seconds):
        if is_other_program_saving:
            edit(path, download_forums=True)
            lock_path.unlink(missing_ok=True)
        elif moment == 'before the end of the wait':
            let_the_other_program_take_over()
            next(times)

    times = itertools.count(step=0.04)
    monkeypatch.setattr(config_file, 'time', SimpleNamespace(monotonic=lambda: next(times), sleep=sleep))
    monkeypatch.setattr(file_lock.LeftoverFile, 'remove', let_the_other_program_take_over)

    program.set_property('language', 'de')

    assert saved_in(path) == {**SAVED, 'download_forums': True, 'language': 'de'}


def test_a_lock_file_that_nobody_may_delete_stops_no_save(
    program, path, drive_without_locks, short_wait, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    lock_path = path.with_name('config.json.lock')
    lock_path.touch()

    def refuse(_leftover):
        raise PermissionError(errno.EACCES, 'Permission denied')

    monkeypatch.setattr(file_lock.LeftoverFile, 'remove', refuse)

    program.set_property('language', 'de')

    assert saved_in(path)['language'] == 'de'
    assert 'a-token' not in caplog.text
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert str(lock_path) in warnings[0].getMessage()

    # Who has waited for this file once does not wait for it again.
    monkeypatch.setattr(config_file, '_LONGEST_WAIT_SECONDS', LIMIT_SECONDS)
    monkeypatch.setattr(config_file, 'time', SimpleNamespace(monotonic=time.monotonic, sleep=pytest.fail))
    program.set_property('language', 'fr')
    assert saved_in(path)['language'] == 'fr'
    assert len([record for record in caplog.records if record.levelno == logging.WARNING]) == 1


def test_a_new_lock_file_is_waited_for_again(program, path, drive_without_locks, short_wait, monkeypatch):
    lock_path = path.with_name('config.json.lock')
    lock_path.touch()
    monkeypatch.setattr(file_lock.LeftoverFile, 'remove', lambda _leftover: False)
    program.set_property('language', 'de')
    os.utime(lock_path, ns=(1, 1))
    waits = []
    times = itertools.count(step=0.02)
    monkeypatch.setattr(config_file, 'time', SimpleNamespace(monotonic=lambda: next(times), sleep=waits.append))

    program.set_property('language', 'fr')

    assert waits


def test_the_lock_file_holds_nothing(program, path):
    with program.in_one_write():
        program.set_property('token', 'new-token')
        content = path.with_name('config.json.lock').stat().st_size

    assert content == 0


@pytest.mark.skipif(os.name == 'nt', reason='Links need a right there')
def test_programs_that_use_a_link_wait_for_the_same_lock(start, tmp_path, path, short_wait):
    folder = tmp_path / 'with link'
    folder.mkdir()
    (folder / 'config.json').symlink_to(path)
    config = ConfigHelper(make_opts(folder))
    config.load()
    start(HOLD_THE_LOCK, str(path))

    with pytest.raises(OSError, match=r'config\.json\.lock'):
        config.set_property('language', 'de')


def test_a_public_course_that_another_program_removed_is_removed(open_program, path):
    edit(path, download_public_course_ids=[5, 6, 7])
    window, command_line = open_program(), open_program()
    command_line.remove_public_course(6)

    place = window.remove_public_course(6)

    assert saved_in(path)['download_public_course_ids'] == [5, 7]
    window.restore_public_course(6, place)
    assert saved_in(path)['download_public_course_ids'] == [5, 6, 7]


# What a page saves: only what the user changed in it


def test_a_page_writes_no_field_that_only_another_program_changed(program, path):
    shown = {'download_forums': False, 'verbose': False, 'language': 'en'}
    page = program.note_what_a_page_shows(shown)
    edit(path, download_forums=True, language='fr')

    program.save_settings_of_a_page({**shown, 'verbose': True, 'language': 'de'}, page)

    saved = saved_in(path)
    assert (saved['download_forums'], saved['verbose'], saved['language']) == (True, True, 'de')


CHOICES = {
    'another course': (
        {'course_filter_mode': 'whitelist', 'download_course_ids': [1, 2]},
        {1: True, 2: False, 3: True},
        'whitelist',
        {'course_filter_mode': 'whitelist', 'download_course_ids': [1, 2, 3]},
    ),
    'another mode': (
        {'course_filter_mode': 'blacklist', 'dont_download_course_ids': [2]},
        {1: False, 2: False, 3: False},
        'whitelist',
        {'course_filter_mode': 'blacklist', 'dont_download_course_ids': [1, 2]},
    ),
    'the mode was changed here': (
        {'course_filter_mode': 'whitelist', 'download_course_ids': [1, 2]},
        {1: True, 2: False, 3: False},
        'blacklist',
        {'course_filter_mode': 'blacklist', 'dont_download_course_ids': [3]},
    ),
}


@pytest.mark.parametrize(('by_others', 'ticks', 'mode', 'expected'), CHOICES.values(), ids=CHOICES)
def test_ticks_of_the_user_join_the_choice_of_another_program(program, path, by_others, ticks, mode, expected):
    shown_ticks = {1: True, 2: False, 3: False}
    edit(path, **by_others)

    program.save_changed_choice_of_courses(ticks, shown_ticks, mode, 'whitelist')

    saved = saved_in(path)
    assert {key: value for key, value in saved.items() if key not in SAVED} == expected


def test_old_ticks_do_not_replace_a_choice_that_nobody_can_read(program, path):
    edit(path, course_filter_mode='Whitelist', download_course_ids=[1])
    ticks = {1: True, 2: True}

    program.save_changed_choice_of_courses(ticks, ticks, 'blacklist', 'blacklist')

    assert saved_in(path)['course_filter_mode'] == 'Whitelist'


def test_a_withdrawn_server_stays_withdrawn_if_the_user_adds_another_one(program, path):
    shown = program.get_servers_allowed_without_encryption()
    edit(path, send_token_unencrypted_to=['third.example'])

    program.set_servers_allowed_without_encryption([*shown, 'new.example'], shown)

    assert saved_in(path)['send_token_unencrypted_to'] == ['third.example', 'new.example']


def test_the_fields_of_a_login_are_written_all_or_not_at_all(program):
    shown = program.note_what_a_page_shows({'moodle_domain': 'a.example', 'token': 'a', 'verbose': False})
    of_others = {'moodle_domain': 'b.example', 'token': 'b', 'verbose': True}

    def save(**changes) -> dict:
        login = {'moodle_domain', 'token'}
        return shown.leave_out_changes_of_others({**shown.values, **changes}, of_others, belonging_together=login)

    assert save() == {}
    assert save(token='new') == {'moodle_domain': 'a.example', 'token': 'new'}


def test_an_old_private_token_is_not_given_out_after_a_new_login(program):
    assert program.get_private_token_of('a-token') == 'a-private-token'

    program.save_login(SITE, 'new-token', 'new-private-token', 8, 2024100700)

    assert program.get_private_token_of('a-token') is None


def test_a_scan_never_uses_the_private_token_of_a_login_that_came_later(configured, monkeypatch):
    "A save in the window takes over the new login while the scan still uses the old one."
    config, opts = configured
    config.set_property('download_also_with_cookie', True)
    used = []
    find_account = MoodleService.get_user_id_and_version

    def log_in_elsewhere(service, core_handler):
        account = find_account(service, core_handler)
        config.save_login(MoodleURL(False, 'other.example', '/'), 'new-token', 'new-private-token', 8, 2024100700)
        return account

    monkeypatch.setattr(MoodleService, 'get_user_id_and_version', log_in_elsewhere)
    monkeypatch.setattr(
        CookieHandler, 'check_and_fetch_cookies', lambda _handler, private_token, _user_id: used.append(private_token)
    )

    sync(config, opts)

    assert used == [None]


def test_a_scan_never_uses_the_user_id_of_a_login_that_came_later(configured, fake_moodle, monkeypatch):
    "The Moodle does not tell the user id, and meanwhile somebody else logs in."
    config, opts = configured
    site, token = config.get_login()
    config.save_login(site, token, None, 7, 2024100700)
    service = MoodleService(config, opts)

    def refuse(_core_handler):
        raise BadStatusError(500, 'https://moodle.example')

    monkeypatch.setattr(CoreHandler, 'fetch_userid_and_version', refuse)
    _, user_id = service.connect()
    assert user_id == 7
    client = CoreHandler(RequestHelper(config, opts, site, token))
    config.save_login(site, 'new-token', None, 8, 2024100700)

    with pytest.raises(BadStatusError):
        service.get_user_id_and_version(client)
