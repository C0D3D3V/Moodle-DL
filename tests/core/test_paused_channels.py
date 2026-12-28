"""A paused notification channel keeps its settings, and nothing is sent there."""

import json
import logging

import pytest

from moodle_dl.censoring import censor
from moodle_dl.cli.notifications_wizard import NotificationsWizard
from moodle_dl.cli.prompts import Cutie
from moodle_dl.config import ConfigHelper
from moodle_dl.notifications import ChannelState, get_channel_state, get_remote_notify_services
from tests.conftest import make_opts

TELEGRAM = {'token': '1:fake', 'chat_id': '42', 'send_error_msg': True, 'some_future_key': 1}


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


def configured_channels(config: ConfigHelper) -> list[str]:
    return [service.CHANNEL for service in get_remote_notify_services(config) if service.is_configured()]


def test_a_paused_channel_leaves_its_place_and_comes_back_unchanged(load_config, workdir):
    config = load_config(token='t', telegram=TELEGRAM, ntfy={'topic': 'moodle'})

    config.pause_notifications('telegram')
    while_paused = saved_config(workdir)
    channels_while_paused = configured_channels(config)
    state_while_paused = get_channel_state(config, 'telegram')
    config.resume_notifications('telegram')

    # An older version looks only for the key "telegram", so it sends nothing either.
    assert while_paused == {'token': 't', 'ntfy': {'topic': 'moodle'}, 'paused_notifications': {'telegram': TELEGRAM}}
    assert channels_while_paused == ['ntfy']
    assert state_while_paused == ChannelState.PAUSED
    assert saved_config(workdir) == {'token': 't', 'telegram': TELEGRAM, 'ntfy': {'topic': 'moodle'}}
    assert get_channel_state(config, 'telegram') == ChannelState.ON


def test_pausing_and_resuming_write_the_file_once(load_config, workdir, monkeypatch):
    config = load_config(telegram=TELEGRAM)
    written = []
    save = ConfigHelper._save

    def save_and_look(self, *arguments):
        save(self, *arguments)
        written.append(saved_config(workdir))

    monkeypatch.setattr(ConfigHelper, '_save', save_and_look)

    config.pause_notifications('telegram')
    config.resume_notifications('telegram')

    # Never without the settings, whatever happens after a write.
    assert written == [{'paused_notifications': {'telegram': TELEGRAM}}, {'telegram': TELEGRAM}]


def test_saving_keeps_a_channel_paused_and_the_keys_it_does_not_know(load_config, workdir):
    config = load_config(paused_notifications={'telegram': TELEGRAM, 'some_future_channel': {'a': 1}})

    config.update_notification_config('telegram', {'chat_id': '43'})

    assert saved_config(workdir) == {
        'paused_notifications': {'telegram': {**TELEGRAM, 'chat_id': '43'}, 'some_future_channel': {'a': 1}}
    }


def test_deleting_removes_the_settings_of_a_channel_everywhere(load_config, workdir):
    config = load_config(telegram=TELEGRAM, paused_notifications={'telegram': TELEGRAM, 'ntfy': {'topic': 'moodle'}})

    config.delete_notification_config('telegram')
    config.delete_notification_config('ntfy')

    assert saved_config(workdir) == {}
    assert get_channel_state(config, 'telegram') == ChannelState.OFF


def test_a_channel_that_is_also_set_up_is_on(load_config, workdir):
    config = load_config(telegram=TELEGRAM, paused_notifications={'telegram': {'token': 'old', 'chat_id': '1'}})

    state = get_channel_state(config, 'telegram')
    config.resume_notifications('telegram')
    after_resuming = saved_config(workdir)['telegram']
    config.pause_notifications('telegram')

    assert state == ChannelState.ON
    assert after_resuming == TELEGRAM
    assert saved_config(workdir) == {'paused_notifications': {'telegram': TELEGRAM}}


@pytest.mark.parametrize('value', [None, 'text', ['telegram'], {'telegram': None}, {'telegram': 'text'}, {}])
def test_a_damaged_list_of_paused_channels_counts_as_empty(load_config, value):
    config = load_config(paused_notifications=value)

    assert config.get_paused_notification_config('telegram') == {}
    assert get_channel_state(config, 'telegram') == ChannelState.OFF


def test_a_damaged_list_is_reported_once_and_without_its_content(load_config, caplog):
    with caplog.at_level(logging.ERROR):
        config = load_config(paused_notifications='secret text')
        for _ in range(2):
            config.get_paused_notification_config('telegram')

    assert caplog.text.count('paused_notifications in config.json must be an object') == 1
    assert 'secret text' not in caplog.text


@pytest.mark.parametrize('damaged', [[{'telegram': TELEGRAM}], '{"telegram": {}}', 5])
def test_a_damaged_list_of_paused_channels_is_never_lost(load_config, workdir, damaged):
    config = load_config(paused_notifications=damaged, ntfy={'topic': 'moodle'}, discord={'webhook_urls': ['a']})

    config.delete_notification_config('discord')
    after_deleting = saved_config(workdir)
    config.pause_notifications('ntfy')

    assert after_deleting == {'paused_notifications': damaged, 'ntfy': {'topic': 'moodle'}}
    assert saved_config(workdir) == {'paused_notifications': {'ntfy': {'topic': 'moodle'}}}
    assert json.loads((workdir / 'config.json.broken').read_text(encoding='utf-8')) == after_deleting


def test_damaged_settings_of_one_channel_are_kept_before_they_are_replaced(load_config, workdir):
    config = load_config(paused_notifications={'telegram': 'text'}, telegram=TELEGRAM, ntfy=['topic'])

    config.pause_notifications('telegram')
    config.update_notification_config('ntfy', {'topic': 'moodle'})

    first, second = (
        (workdir / name).read_text(encoding='utf-8') for name in ('config.json.broken', 'config.json.broken2')
    )
    assert json.loads(first)['paused_notifications'] == {'telegram': 'text'}
    assert json.loads(second)['ntfy'] == ['topic']


@pytest.mark.parametrize('change', ['resume', 'save'])
def test_a_damaged_value_of_a_paused_channel_is_kept_too(load_config, workdir, change):
    config = load_config(telegram='old text', paused_notifications={'telegram': TELEGRAM})

    if change == 'resume':
        config.resume_notifications('telegram')
    else:
        config.update_notification_config('telegram', {'chat_id': '43'})

    copy = json.loads((workdir / 'config.json.broken').read_text(encoding='utf-8'))
    assert copy['telegram'] == 'old text'


def test_deleting_on_purpose_makes_no_copy(load_config, workdir):
    config = load_config(telegram='old text')

    config.delete_notification_config('telegram')

    assert [path.name for path in workdir.glob('config*')] == ['config.json']


def test_a_readable_file_gets_no_copy(load_config, workdir):
    config = load_config(telegram=TELEGRAM)

    config.pause_notifications('telegram')
    config.update_notification_config('telegram', {'chat_id': '43'})
    config.resume_notifications('telegram')
    config.delete_notification_config('telegram')

    assert [path.name for path in workdir.glob('config*')] == ['config.json']


def test_damaged_settings_of_a_channel_are_reported_once(load_config, caplog):
    config = load_config(telegram='text')

    with caplog.at_level(logging.ERROR):
        for _ in range(3):
            get_channel_state(config, 'telegram')

    assert caplog.text.count('telegram in config.json must be an object') == 1


@pytest.mark.parametrize('place', ['telegram', 'paused_notifications'])
def test_incomplete_settings_count_as_off(load_config, place):
    incomplete = {'token': '1:fake'}
    config = load_config(**{place: incomplete if place == 'telegram' else {'telegram': incomplete}})

    assert get_channel_state(config, 'telegram') == ChannelState.OFF


@pytest.mark.parametrize('is_paused', [False, True], ids=['on', 'paused'])
def test_tokens_and_webhooks_of_every_saved_channel_are_censored(load_config, is_paused):
    number = '1' if is_paused else '2'
    channels = {
        'telegram': {'token': f'{number}:telegramtoken', 'chat_id': '42'},
        'discord': {'webhook_urls': [f'https://discord.invalid/api/webhooks/{number}/hooksecret?thread_id=5#a', None]},
    }

    load_config(**({'paused_notifications': channels} if is_paused else channels))

    text = censor(f'{number}:telegramtoken https://discord.invalid/api/webhooks/{number}/hooksecret')
    assert 'secret' not in text
    assert 'telegramtoken' not in text


@pytest.mark.parametrize('password', ['a', '1234', 'moodle', 'Documents'])
def test_a_password_is_censored_in_its_field_and_a_normal_word_stays_readable(load_config, workdir, password):
    mail = {'sender': 'a@example.org', 'password': password}
    config = load_config(paused_notifications={'mail': mail})
    log_line = f'Saved /home/robin/Documents/moodle/{password}.pdf from https://moodle.example/1234'

    config.update_notification_config('mail', {'target': 'b@example.org'})

    assert censor(log_line) == log_line
    assert f"'{password}'" not in censor(f'The settings are {mail}')
    # Only what is logged is censored, not what is saved or used.
    assert saved_config(workdir)['paused_notifications']['mail']['password'] == password
    assert config.get_paused_notification_config('mail')['password'] == password


@pytest.fixture
def answer(monkeypatch):
    "Lets the wizard get these answers to its questions, and returns the questions."
    questions = []

    def prepare(*answers):
        remaining = list(answers)

        def choose(question, *_args, **_kwargs):
            questions.append(question)
            return remaining.pop(0)

        monkeypatch.setattr(Cutie, 'prompt_yes_or_no', choose)
        return questions

    return prepare


@pytest.mark.parametrize(
    ('answers', 'expected', 'last_line'),
    [
        ([True], {'telegram': TELEGRAM}, 'Telegram is on again.'),
        ([False, False, False], {'paused_notifications': {'telegram': TELEGRAM}}, 'Telegram is paused.'),
        ([False, False, True], {}, 'The settings are deleted. Telegram is off.'),
    ],
    ids=['turn on again', 'leave paused', 'delete'],
)
def test_the_wizard_offers_a_paused_channel_again(load_config, workdir, answer, capsys, answers, expected, last_line):
    config = load_config(paused_notifications={'telegram': TELEGRAM})
    questions = answer(*answers)

    NotificationsWizard(config, config.opts).interactively_configure_telegram()

    assert saved_config(workdir) == expected
    assert len(questions) == len(answers)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith('Notifications via Telegram are paused.')
    assert lines[-1].startswith(last_line)


@pytest.mark.parametrize(
    ('is_deleted', 'expected'), [(False, {'paused_notifications': {'telegram': TELEGRAM}}), (True, {})]
)
def test_the_wizard_asks_before_it_deletes_the_settings(load_config, workdir, answer, capsys, is_deleted, expected):
    config = load_config(telegram=TELEGRAM)
    answer(False, is_deleted)

    NotificationsWizard(config, config.opts).interactively_configure_telegram()

    assert saved_config(workdir) == expected
    assert ('Telegram is off.' if is_deleted else 'Telegram is paused.') in capsys.readouterr().out


@pytest.mark.parametrize('is_paused', [False, True], ids=['on', 'paused'])
@pytest.mark.parametrize('is_deleted', [False, True], ids=['keep', 'delete'])
def test_the_wizard_neither_pauses_nor_turns_on_incomplete_settings(
    load_config, workdir, answer, capsys, is_paused, is_deleted
):
    incomplete = {'telegram': {'token': '1:fake'}}
    before = {'paused_notifications': incomplete} if is_paused else incomplete
    config = load_config(**before)
    questions = answer(False, is_deleted)

    NotificationsWizard(config, config.opts).interactively_configure_telegram()

    assert saved_config(workdir) == ({} if is_deleted else before)
    assert 'not complete' in questions[1]
    assert capsys.readouterr().out.endswith('Telegram is off.\n')


def test_setting_up_a_paused_channel_in_the_wizard_turns_it_on(load_config, workdir, answer, monkeypatch):
    config = load_config(paused_notifications={'telegram': TELEGRAM})
    answer(False, True)
    typed = iter(['2:new', '43', 'n'])
    monkeypatch.setattr('builtins.input', lambda _question='': next(typed))
    monkeypatch.setattr(NotificationsWizard, '_is_test_message_delivered', lambda *_args: True)

    NotificationsWizard(config, config.opts).interactively_configure_telegram()

    saved = saved_config(workdir)
    assert saved['telegram'] == {**TELEGRAM, 'token': '2:new', 'chat_id': '43', 'send_error_msg': False}
    assert 'paused_notifications' not in saved


def test_without_a_saved_channel_the_wizard_asks_one_question(load_config, answer):
    questions = answer(False)

    NotificationsWizard(load_config(token='t'), None).interactively_configure_telegram()

    assert questions == ['Do you want to activate Notifications via Telegram?']
