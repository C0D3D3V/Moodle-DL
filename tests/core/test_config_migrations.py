import json
import logging

import pytest

from moodle_dl.config import ConfigHelper
from moodle_dl.switched_off import KEY_OF_THE_NOTE, SwitchedOff, note_from
from tests.conftest import make_opts

FLAT_TELEGRAM = {'telegram_token': '1:fake', 'telegram_chatid': '42', 'telegram_send_error_reports': False}
FLAT_DISCORD = {'discord_webhook_urls': ['https://discord.invalid/a', 'https://discord.invalid/b']}


@pytest.fixture
def load_config(workdir):
    def load(**content) -> ConfigHelper:
        (workdir / 'config.json').write_text(json.dumps(content), encoding='utf-8')
        config = ConfigHelper(make_opts(workdir))
        config.load()
        return config

    return load


def saved_config(workdir) -> dict:
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8'))


def test_flat_keys_become_nested_objects_and_other_keys_stay(load_config, workdir):
    config = load_config(token='t', some_future_key={'a': 1}, **FLAT_TELEGRAM, **FLAT_DISCORD)

    config.set_property('download_forums', True)

    assert saved_config(workdir) == {
        'token': 't',
        'some_future_key': {'a': 1},
        'telegram': {'token': '1:fake', 'chat_id': '42', 'send_error_msg': False},
        'discord': {'webhook_urls': FLAT_DISCORD['discord_webhook_urls']},
        'download_forums': True,
    }


def test_loading_does_not_write_the_config_file(load_config, workdir):
    load_config(**FLAT_TELEGRAM)

    assert saved_config(workdir) == FLAT_TELEGRAM


def test_flat_keys_of_disabled_channels_configure_nothing(load_config, unknown_config_keys):
    config = load_config(
        telegram_token='', telegram_chatid='', telegram_send_error_reports=False, discord_webhook_urls=[]
    )

    assert config.get_notification_config('telegram') == {}
    assert config.get_notification_config('discord') == {}
    assert config.get_property_or('telegram_token') is None
    assert unknown_config_keys == ['telegram_token']
    unknown_config_keys.clear()


def test_existing_nested_object_wins_and_the_warning_shows_no_secret(load_config, caplog):
    nested = {'token': '2:wizard', 'chat_id': '7', 'send_error_msg': True}

    with caplog.at_level(logging.WARNING):
        config = load_config(telegram=nested, **FLAT_TELEGRAM)

    assert config.get_notification_config('telegram') == nested
    assert 'telegram_token' in caplog.text
    assert '1:fake' not in caplog.text
    assert '2:wizard' not in caplog.text
    assert 'removed the next time a setting is saved' in caplog.text


def test_incomplete_or_malformed_flat_keys_are_kept_and_reported(load_config, caplog, unknown_config_keys):
    config = load_config(telegram_token='1:fake', discord_webhook_urls='https://discord.invalid/a')

    assert 'telegram_chatid' in caplog.text
    assert config.get_property('telegram_token') == '1:fake'
    assert config.get_property('discord_webhook_urls') == 'https://discord.invalid/a'
    assert config.get_notification_config('telegram') == {}
    assert unknown_config_keys == ['telegram_token', 'discord_webhook_urls']
    unknown_config_keys.clear()


@pytest.mark.parametrize('content', ['[]', '"text"', '{"token": '])
def test_a_file_without_a_json_object_is_a_config_error(workdir, content):
    (workdir / 'config.json').write_text(content, encoding='utf-8')

    with pytest.raises(ConfigHelper.NoConfigError, match=r'config\.json'):
        ConfigHelper(make_opts(workdir)).load()


def test_disabled_channel_does_not_come_back_after_a_reload(load_config):
    config = load_config(**FLAT_TELEGRAM)

    config.remove_property('telegram')
    config.load()

    assert config.get_notification_config('telegram') == {}


@pytest.mark.parametrize('value', [{}, None, 'text', ['list']])
def test_empty_or_malformed_channel_counts_as_not_configured(load_config, value):
    assert load_config(mail=value).get_notification_config('mail') == {}


def test_saving_over_an_unreadable_file_keeps_a_copy(workdir):
    config_path = workdir / 'config.json'
    for content in ('{"token": "old",', '{"token": "older",'):
        config = ConfigHelper(make_opts(workdir))
        config_path.write_text(content, encoding='utf-8')
        with pytest.raises(ConfigHelper.NoConfigError):
            config.load()
        config.set_property('token', 'new')
        config.set_property('userid', 7)

    note = note_from(SwitchedOff(copy='config.json.broken2'), None)
    assert saved_config(workdir) == {'token': 'new', 'userid': 7, KEY_OF_THE_NOTE: note}
    assert (workdir / 'config.json.broken').read_text(encoding='utf-8') == '{"token": "old",'
    assert (workdir / 'config.json.broken2').read_text(encoding='utf-8') == '{"token": "older",'


def test_an_old_form_is_reported_once_and_not_at_every_save(load_config, caplog):
    config = load_config(telegram_token='1:fake')

    config.set_property('language', 'de')
    config.load()

    assert caplog.text.count('only work together') == 1
