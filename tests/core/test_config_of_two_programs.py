"""The window, the command line and an editor have the same config.json open. No save takes back a change of another."""

import errno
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
from moodle_dl.file_lock import FileLock
from moodle_dl.types import MoodleURL
from tests.conftest import make_opts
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


def saved_in(path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def edit(path, **changes) -> None:
    "By hand. None removes a key."
    settings = {**saved_in(path), **changes}
    path.write_text(json.dumps({key: value for key, value in settings.items() if value is not None}), encoding='utf-8')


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


def test_a_damaged_file_that_was_reported_is_copied_before_it_is_replaced(program, path):
    "The window then advises to log out and in again."
    path.write_bytes(DAMAGED)
    with pytest.raises(ConfigHelper.NoConfigError):
        program.load()

    program.remove_login()

    assert (path.parent / 'config.json.broken').read_bytes() == DAMAGED
    assert saved_in(path) == {key: value for key, value in SAVED.items() if key not in LOGIN}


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
    monkeypatch.setattr(ConfigHelper, '_write', lambda *_: pytest.fail('nothing has changed'))
    edit(path, language='de')

    with program.in_one_write():
        pass

    assert program.get_property('language') == 'de'


SAVE_OFTEN = """
from moodle_dl.config import ConfigHelper
from moodle_dl.main import get_parser, post_process_opts
from moodle_dl.types import MoodleDlOpts
folder, key, number = sys.argv[1:]
config = ConfigHelper(post_process_opts(MoodleDlOpts(**vars(get_parser().parse_args(['--path', folder])))))
config.load()
say_ready()
wait_for_the_end()
for _ in range(int(number)):
    with config.in_one_write():
        config.set_property(key, config.get_property_or(key, 0) + 1)
        config.set_property('all', config.get_property_or('all', 0) + 1)
"""
SAVES_OF_EACH = 40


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


def test_all_saves_of_threads_arrive(open_program, path):
    "Two of them share one object, as the pages and the workers of the window do."
    shared = open_program()
    errors = []

    def save_often(config: ConfigHelper, key: str) -> None:
        try:
            for number in range(SAVES_OF_EACH):
                config.set_property(key, number)
        except BaseException as error:
            errors.append(error)

    threads = [
        threading.Thread(target=save_often, args=(config, key), daemon=True)
        for config, key in ((shared, 'a'), (shared, 'b'), (open_program(), 'c'))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(LIMIT_SECONDS)

    assert not errors
    assert [saved_in(path).get(key) for key in 'abc'] == [SAVES_OF_EACH - 1] * 3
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


def test_a_killed_program_blocks_no_save(start, program, path, short_wait):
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

    program.set_property('language', 'de')

    assert saved_in(path)['language'] == 'de'
    assert files_beside(path) == set()


def test_a_lock_file_that_nobody_may_delete_stops_no_save(
    program, path, drive_without_locks, short_wait, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    path.with_name('config.json.lock').touch()

    def refuse(_leftover):
        raise PermissionError(errno.EACCES, 'Permission denied')

    monkeypatch.setattr(file_lock.LeftoverFile, 'remove', refuse)

    program.set_property('language', 'de')

    assert saved_in(path)['language'] == 'de'
    assert 'a-token' not in caplog.text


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
