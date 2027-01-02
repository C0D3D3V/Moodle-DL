"""Writing config.json never loses what is saved, and the program never believes something that is not in the file."""

import errno
import json
import os
from pathlib import Path

import pytest

from moodle_dl import private_file
from moodle_dl.config import ConfigHelper
from moodle_dl.types import MoodleURL
from tests.conftest import make_opts

SAVED = {
    'token': 'a-token',
    'telegram': {'token': '1:fake', 'chat_id': '42'},
    'options_of_courses': {'1': {'original_name': 'One'}},
}

CHANGES = {
    'set': lambda config: config.set_property('language', 'de'),
    'remove': lambda config: config.remove_property('token'),
    'pause': lambda config: config.pause_notifications('telegram'),
    'delete': lambda config: config.delete_notification_config('telegram'),
    'save a channel': lambda config: config.update_notification_config('telegram', {'chat_id': '43'}),
    'chosen courses': lambda config: config.save_chosen_courses([1, 2], [1], 'whitelist'),
    'options of a course': lambda config: config.update_options_of_course(1, {'original_name': 'Two'}),
}


@pytest.fixture
def load_config(workdir):
    def load(content: dict) -> ConfigHelper:
        (workdir / 'config.json').write_text(json.dumps(content), encoding='utf-8')
        config = ConfigHelper(make_opts(workdir))
        config.load()
        return config

    return load


def everything_in(config: ConfigHelper, keys) -> dict:
    values = {key: config.get_property_or(key) for key in keys}
    return {key: value for key, value in values.items() if value is not None}


class Disk:
    "Lets chosen writes fail in their middle, as on a full disk."

    def __init__(self, monkeypatch):
        self.failing_writes: set[int] = set()
        self.number_of_writes = 0
        write = private_file._write_to_disk

        def write_or_fail(file, content):
            self.number_of_writes += 1
            if self.number_of_writes in self.failing_writes:
                file.write(content[: len(content) // 2])
                file.flush()
                raise OSError(errno.ENOSPC, 'No space left on device')
            write(file, content)

        monkeypatch.setattr(private_file, '_write_to_disk', write_or_fail)


@pytest.fixture
def disk(monkeypatch) -> Disk:
    return Disk(monkeypatch)


@pytest.fixture(params=[True, False], ids=['replaced', 'written over'])
def way(request, monkeypatch):
    "Docker can mount the file alone, and then it can not be replaced."
    if not request.param:
        monkeypatch.setattr(private_file, '_try_to_replace', lambda *_: False)
    return request.param


def files_in(workdir) -> set[str]:
    return {path.name for path in workdir.glob('config*')}


@pytest.mark.parametrize('change', CHANGES.values(), ids=CHANGES)
def test_after_a_failed_write_file_and_program_have_the_old_options(load_config, workdir, disk, way, change):
    config = load_config(SAVED)
    # The copy beside the file, and the file itself if it is written over.
    for failing_write in (1,) if way else (1, 2):
        disk.number_of_writes, disk.failing_writes = 0, {failing_write}

        with pytest.raises(OSError, match='No space left'):
            change(config)

        assert json.loads((workdir / 'config.json').read_text(encoding='utf-8')) == SAVED
        assert everything_in(config, [*SAVED, 'language', 'paused_notifications']) == SAVED
        assert files_in(workdir) == {'config.json'}


@pytest.mark.parametrize('new', [{'download_path': 'a'}, {'download_path': 'long' * 5000}], ids=['shorter', 'longer'])
def test_a_file_that_is_written_over_has_exactly_the_new_content(load_config, workdir, monkeypatch, new):
    monkeypatch.setattr(private_file, '_try_to_replace', lambda *_: False)
    config = load_config(SAVED)

    with config.in_one_write():
        for key in SAVED:
            config.remove_property(key)
        config.set_property('download_path', new['download_path'])

    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8')) == new
    assert files_in(workdir) == {'config.json'}


def test_a_save_that_worked_is_no_failure_if_the_file_beside_it_stays(load_config, workdir, monkeypatch, caplog):
    "A virus scanner of Windows can hold it open."
    monkeypatch.setattr(private_file, '_try_to_replace', lambda *_: False)
    config = load_config(SAVED)
    unlink = Path.unlink

    def refuse(path, **options):
        if path.suffix == '.tmp' and path.exists():
            raise PermissionError(errno.EACCES, 'In use')
        unlink(path, **options)

    monkeypatch.setattr(Path, 'unlink', refuse)

    config.set_property('language', 'de')

    assert config.get_property('language') == 'de'
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8')) == {**SAVED, 'language': 'de'}
    assert 'could not be deleted' in caplog.text


def test_nothing_stays_of_a_first_file_that_could_not_be_written(workdir, disk):
    config = ConfigHelper(make_opts(workdir))
    disk.failing_writes = {1}

    with pytest.raises(OSError, match='No space left'):
        config.set_property('token', 'a-token')

    assert files_in(workdir) == set()


posix_only = pytest.mark.skipif(os.name == 'nt', reason='Windows has no such rights')


@posix_only
def test_a_new_file_belongs_only_to_its_owner_and_an_old_one_keeps_its_rights(workdir, way):
    path = workdir / 'config.json'
    config = ConfigHelper(make_opts(workdir))

    config.set_property('token', 'a-token')
    mode_of_a_new_file = path.stat().st_mode & 0o777
    path.chmod(0o640)
    config.set_property('token', 'another-token')

    assert mode_of_a_new_file == 0o600
    assert path.stat().st_mode & 0o777 == 0o640


@posix_only
@pytest.mark.parametrize('may_give_away', [True, False])
def test_the_file_keeps_its_group(load_config, workdir, monkeypatch, may_give_away):
    path = workdir / 'config.json'
    config = load_config(SAVED)
    path.chmod(0o640)
    modes_of_the_file_beside_it = []
    other_groups = [group for group in os.getgroups() if group != path.stat().st_gid]
    if not other_groups:
        pytest.skip('The user has only one group')
    os.chown(path, -1, other_groups[0])
    chown, overwrite = os.chown, private_file._overwrite

    def modes() -> list[int]:
        return [beside.stat().st_mode & 0o777 for beside in workdir.glob('*.tmp')]

    def look_at_chown(*arguments):
        modes_of_the_file_beside_it.extend(modes())
        if not may_give_away:
            raise PermissionError(errno.EPERM, 'Operation not permitted')
        chown(*arguments)

    def look_at_overwrite(*arguments):
        modes_of_the_file_beside_it.extend(modes())
        overwrite(*arguments)

    monkeypatch.setattr(private_file.os, 'chown', look_at_chown)
    monkeypatch.setattr(private_file, '_overwrite', look_at_overwrite)

    config.set_property('language', 'de')

    assert modes_of_the_file_beside_it == [0o600]
    assert path.stat().st_gid == other_groups[0]
    assert path.stat().st_mode & 0o777 == 0o640
    assert json.loads(path.read_text(encoding='utf-8'))['language'] == 'de'
    assert files_in(workdir) == {'config.json'}


@posix_only
def test_a_link_to_the_file_stays_a_link(load_config, workdir, tmp_path):
    config = load_config(SAVED)
    real_path = tmp_path / 'real.json'
    (workdir / 'config.json').rename(real_path)
    (workdir / 'config.json').symlink_to(real_path)

    config.set_property('language', 'de')

    assert (workdir / 'config.json').is_symlink()
    assert json.loads(real_path.read_text(encoding='utf-8'))['language'] == 'de'


@pytest.mark.skipif(os.name == 'nt' or getattr(os, 'geteuid', lambda: 0)() == 0, reason='The folder can be written')
def test_a_file_in_a_write_protected_folder_can_still_be_changed(load_config, workdir):
    config = load_config(SAVED)
    workdir.chmod(0o500)
    try:
        config.set_property('language', 'de')
    finally:
        workdir.chmod(0o700)

    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8')) == {**SAVED, 'language': 'de'}


DAMAGED = {**SAVED, 'paused_notifications': ['text']}


@posix_only
def test_a_copy_of_a_damaged_file_is_readable_only_for_its_owner_from_the_start(load_config, workdir, monkeypatch):
    config = load_config(DAMAGED)
    modes = []
    write = private_file._write_to_disk

    def look_and_write(file, content):
        modes.append(os.fstat(file.fileno()).st_mode & 0o777)
        write(file, content)

    monkeypatch.setattr(private_file, '_write_to_disk', look_and_write)

    config.pause_notifications('telegram')

    assert files_in(workdir) == {'config.json', 'config.json.broken'}
    assert modes == [0o600, 0o600]


def test_failed_saves_leave_no_copies(load_config, workdir, disk):
    config = load_config(DAMAGED)
    # The copy fails, then only the save after it.
    for failing_writes in ({1}, {2}, {2}):
        disk.number_of_writes, disk.failing_writes = 0, failing_writes
        with pytest.raises(OSError, match='No space left'):
            config.pause_notifications('telegram')

    assert files_in(workdir) == {'config.json'}


def test_an_older_copy_stays_and_the_same_content_is_kept_once(load_config, workdir, disk):
    older = workdir / 'config.json.broken'
    older.write_text('{"token": "valuable"', encoding='utf-8')
    config = load_config(DAMAGED)
    content = (workdir / 'config.json').read_bytes()
    (workdir / 'config.json.broken2').write_bytes(content)
    disk.failing_writes = {1}
    with pytest.raises(OSError, match='No space left'):
        config.pause_notifications('telegram')

    config.pause_notifications('telegram')

    assert files_in(workdir) == {'config.json', 'config.json.broken', 'config.json.broken2'}
    assert older.read_text(encoding='utf-8') == '{"token": "valuable"'
    assert (workdir / 'config.json.broken2').read_bytes() == content


@pytest.mark.skipif(os.name == 'nt' or getattr(os, 'geteuid', lambda: 0)() == 0, reason='The copy can be read')
def test_a_copy_that_can_not_be_read_stops_no_save(load_config, workdir):
    config = load_config(DAMAGED)
    foreign_copy = workdir / 'config.json.broken'
    foreign_copy.write_text('{}', encoding='utf-8')
    foreign_copy.chmod(0)

    config.pause_notifications('telegram')

    assert files_in(workdir) == {'config.json', 'config.json.broken', 'config.json.broken2'}


@posix_only
def test_an_older_copy_that_others_could_read_gets_private(load_config, workdir):
    config = load_config(DAMAGED)
    copy_path = workdir / 'config.json.broken'
    copy_path.write_bytes((workdir / 'config.json').read_bytes())
    copy_path.chmod(0o644)

    config.pause_notifications('telegram')

    assert copy_path.stat().st_mode & 0o777 == 0o600


def test_a_damaged_file_that_the_user_deleted_does_not_stop_a_login(workdir):
    path = workdir / 'config.json'
    path.write_text('{', encoding='utf-8')
    config = ConfigHelper(make_opts(workdir))
    with pytest.raises(ConfigHelper.NoConfigError):
        config.load()
    path.unlink()

    config.save_login(MoodleURL(False, 'moodle.example', '/'), 'a-token', None, 7, 2024100700)

    assert json.loads(path.read_text(encoding='utf-8'))['token'] == 'a-token'
    assert files_in(workdir) == {'config.json'}


def test_a_block_of_changes_is_written_once_or_not_at_all(load_config, workdir, disk):
    config = load_config(SAVED)
    disk.failing_writes = {1}

    def change():
        with config.in_one_write():
            config.set_property('language', 'de')
            config.remove_property('token')
            config.set_property('max_file_size', 1)

    with pytest.raises(OSError, match='No space left'):
        change()
    after_the_error = everything_in(config, [*SAVED, 'language', 'max_file_size'])
    change()

    assert after_the_error == SAVED
    assert disk.number_of_writes == 2
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved == {key: value for key, value in SAVED.items() if key != 'token'} | {
        'language': 'de',
        'max_file_size': 1,
    }


def test_an_error_between_two_changes_saves_none_of_them(load_config, workdir):
    config = load_config(SAVED)

    with pytest.raises(RuntimeError), config.in_one_write():
        config.set_property('language', 'de')
        raise RuntimeError

    config.set_property('max_file_size', 1)
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8')) == {**SAVED, 'max_file_size': 1}


@pytest.mark.skipif(os.name == 'nt' or getattr(os, 'geteuid', lambda: 0)() == 0, reason='The file can be written')
def test_a_write_protected_file_changes_nothing(load_config, workdir):
    config = load_config(SAVED)
    (workdir / 'config.json').chmod(0o400)

    with pytest.raises(PermissionError):
        config.pause_notifications('telegram')

    assert config.get_notification_config('telegram') == SAVED['telegram']


@pytest.mark.parametrize('damaged', [[{'1': {'original_name': 'One'}}], {'1': 'text'}])
def test_damaged_options_of_courses_are_kept_before_they_are_replaced(load_config, workdir, damaged):
    config = load_config({'options_of_courses': damaged})

    config.update_options_of_course(1, {'original_name': 'Two'})

    copy = json.loads((workdir / 'config.json.broken').read_text(encoding='utf-8'))
    assert copy == {'options_of_courses': damaged}
    assert config.get_options_of_course(1) == {'original_name': 'Two'}
