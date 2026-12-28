"""Writing config.json never loses what is saved, and the program never believes something that is not in the file."""

import json
import os

import pytest

from moodle_dl.config import ConfigHelper
from tests.conftest import make_opts

SAVED = {'token': 'a-token', 'telegram': {'token': '1:fake', 'chat_id': '42'}, 'options_of_courses': {'1': {'a': 1}}}

CHANGES = {
    'set': lambda config: config.set_property('language', 'de'),
    'remove': lambda config: config.remove_property('token'),
    'pause': lambda config: config.pause_notifications('telegram'),
    'delete': lambda config: config.delete_notification_config('telegram'),
    'save a channel': lambda config: config.update_notification_config('telegram', {'chat_id': '43'}),
    'options of a course': lambda config: config.update_options_of_course(1, {'a': 2}),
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


@pytest.fixture
def full_disk(monkeypatch):
    "The first write ends after some bytes, as on a full disk. The next one works."
    write = ConfigHelper._write
    calls = []

    def write_a_part(self, content):
        calls.append(content)
        if len(calls) == 1:
            write(self, content[:5])
            raise OSError(28, 'No space left on device')
        write(self, content)

    monkeypatch.setattr(ConfigHelper, '_write', write_a_part)


@pytest.mark.parametrize('change', CHANGES.values(), ids=CHANGES)
def test_after_a_failed_write_file_and_program_have_the_old_options(load_config, workdir, full_disk, change):
    config = load_config(SAVED)

    with pytest.raises(OSError, match='No space left'):
        change(config)

    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8')) == SAVED
    assert everything_in(config, [*SAVED, 'language', 'paused_notifications']) == SAVED


@pytest.mark.skipif(os.name == 'nt' or getattr(os, 'geteuid', lambda: 0)() == 0, reason='The file can be written')
def test_a_write_protected_file_changes_nothing(load_config, workdir):
    config = load_config(SAVED)
    (workdir / 'config.json').chmod(0o400)

    with pytest.raises(PermissionError):
        config.pause_notifications('telegram')

    assert config.get_notification_config('telegram') == SAVED['telegram']


@pytest.mark.parametrize('damaged', [[{'1': {'a': 1}}], {'1': 'text'}])
def test_damaged_options_of_courses_are_kept_before_they_are_replaced(load_config, workdir, damaged):
    config = load_config({'options_of_courses': damaged})

    config.update_options_of_course(1, {'a': 2})

    copy = json.loads((workdir / 'config.json.broken').read_text(encoding='utf-8'))
    assert copy == {'options_of_courses': damaged}
    assert config.get_options_of_course(1) == {'a': 2}
