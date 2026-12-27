"""Notifications of a real `moodle-dl` run, against a local stand in for Telegram and Discord."""

import pytest

from tests.conftest import run_cli, write_config
from tests.fake_moodle import resource_module, section

PDF = b'%PDF-1.4 notes\n'
TELEGRAM_TOKEN = '110201543:AAfaketokenfaketoken'
WEBHOOK_SECRET = 'webhooks/123/fakewebhooktoken'
UNREACHABLE = 'http://127.0.0.1:1'
TELEGRAM_IS_DOWN = (
    'from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter;'
    f'TelegramShooter.API_URL = {UNREACHABLE!r}'
)


@pytest.fixture
def run_with_channels(fake_moodle, workdir):
    url = fake_moodle.add_file('77/mod_resource/content/3/notes.pdf', PDF)
    fake_moodle.add_course(
        202, 'Analysis I', [section(21, 'Notes', [resource_module(601, 'Notes', url, 'notes.pdf', len(PDF), 1)])]
    )

    def run(*args, prepare='', **channels):
        write_config(workdir, fake_moodle, **channels)
        return run_cli('--path', str(workdir), *args, prepare=prepare)

    return run


def telegram() -> dict:
    return {'token': TELEGRAM_TOKEN, 'chat_id': '42'}


@pytest.mark.parametrize('flags', [[], ['--verbose']])
def test_secrets_of_unreachable_channels_are_not_logged(run_with_channels, workdir, flags):
    result = run_with_channels(
        *flags,
        '--log-to-file',
        prepare=TELEGRAM_IS_DOWN,
        telegram=telegram(),
        discord={'webhook_urls': [f'{UNREACHABLE}/api/{WEBHOOK_SECRET}']},
    )

    output = result.stdout + result.stderr + (workdir / 'MoodleDL.log').read_text(encoding='utf-8')
    assert 'Telegram is not reachable' in output
    assert 'Discord webhook is not reachable' in output
    assert TELEGRAM_TOKEN not in output
    assert WEBHOOK_SECRET not in output


def test_secrets_of_working_channels_are_censored_in_the_verbose_log(run_with_channels, messenger):
    result = run_with_channels(
        '--verbose',
        prepare=messenger.redirect_telegram,
        telegram=telegram(),
        discord={'webhook_urls': [f'{messenger.url}/api/{WEBHOOK_SECRET}']},
    )

    assert len(messenger.received) == 2
    assert 'POST /bot[censored]/sendMessage' in result.stderr
    assert TELEGRAM_TOKEN not in result.stderr
    assert WEBHOOK_SECRET not in result.stderr


def test_a_dead_channel_does_not_stop_the_others_or_repeat_their_messages(run_with_channels, messenger):
    channels = {'telegram': telegram(), 'discord': {'webhook_urls': [f'{messenger.url}/hook']}}

    first = run_with_channels(prepare=TELEGRAM_IS_DOWN, **channels)
    second = run_with_channels(prepare=TELEGRAM_IS_DOWN, **channels)

    assert first.returncode == 0, first.stderr
    assert 'TelegramService failed' in first.stderr
    assert second.returncode == 0, second.stderr
    assert [path for path, _body in messenger.received] == ['/hook']


def test_changes_are_sent_again_if_the_only_channel_was_dead(run_with_channels, messenger):
    first = run_with_channels(prepare=TELEGRAM_IS_DOWN, telegram=telegram())
    run_with_channels(prepare=messenger.redirect_telegram, telegram=telegram())
    run_with_channels(prepare=messenger.redirect_telegram, telegram=telegram())

    assert 'sent again on the next run' in first.stderr
    assert len(messenger.received) == 1
    assert 'notes.pdf' in messenger.received[0][1]['text']


def test_an_incomplete_channel_is_reported_and_the_run_goes_on(run_with_channels, workdir):
    result = run_with_channels(telegram={'send_error_msg': True})

    assert result.returncode == 0, result.stderr
    assert 'Missing: token, chat_id' in result.stderr
    assert (workdir / 'Analysis I' / 'Notes' / 'notes.pdf').exists()
