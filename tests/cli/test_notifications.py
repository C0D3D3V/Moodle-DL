"""Notifications of a real `moodle-dl` run, against a local stand in for Telegram and Discord."""

import json

import pytest

from moodle_dl.notifications.discord.discord_shooter import DiscordShooter
from moodle_dl.notifications.ntfy.ntfy_shooter import NtfyShooter
from moodle_dl.notifications.telegram.telegram_service import TelegramService
from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter
from moodle_dl.notifications.xmpp.xmpp_service import XmppService
from moodle_dl.notifications.xmpp.xmpp_shooter import XmppShooter
from tests.conftest import run_cli, write_config
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN, file_error, moodle_error, resource_module, section

PDF = b'%PDF-1.4 notes\n'
TELEGRAM_TOKEN = '110201543:AAfaketokenfaketoken'
WEBHOOK_SECRET = 'webhooks/123/fakewebhooktoken'
UNREACHABLE = 'http://127.0.0.1:1'
TELEGRAM_IS_DOWN = (
    'from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter;'
    f'TelegramShooter.API_URL = {UNREACHABLE!r}'
)

SENTRY_DSN = 'http://public@sentry.invalid/1'
PRINT_SENTRY_EVENTS = (
    'import sentry_sdk.transport\n'
    'sentry_sdk.transport.HttpTransport.capture_envelope = '
    'lambda self, envelope: print(envelope.serialize().decode())\n'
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


def test_a_refused_course_of_the_user_is_told_once(run_with_channels, messenger, fake_moodle, workdir):
    fake_moodle.add_course(203, 'Algebra', [])
    refusal = moodle_error('codingerror', 'Invalid availability text')
    fake_moodle.ws['core_course_get_contents'] = lambda form: (
        refusal if form['courseid'] == '203' else fake_moodle.course_contents[202]
    )
    channels = {'telegram': {**telegram(), 'send_error_msg': True}}

    runs = [run_with_channels(prepare=messenger.redirect_telegram, **channels) for _ in range(3)]

    assert [run.returncode for run in runs] == [0, 0, 0]
    assert [run.stderr.count('The course "Algebra" (ID 203) is left out') for run in runs] == [1, 0, 0]
    assert [run.stderr.count('Courses that are still left out: 203 (no content).') for run in runs] == [0, 1, 1]
    assert 'Traceback' not in ''.join(run.stderr for run in runs)
    assert (workdir / 'Analysis I' / 'Notes' / 'notes.pdf').exists()
    [changes, left_out] = [body['text'] for _path, body in messenger.received]
    assert 'notes.pdf' in changes
    assert 'Course left out: Algebra' in left_out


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
    assert 'Traceback' not in result.stderr


@pytest.mark.parametrize('dead_first', [True, False])
def test_a_dead_webhook_neither_blocks_nor_repeats_the_working_one(run_with_channels, messenger, dead_first):
    webhook_urls = [f'{messenger.url}/hook', f'{UNREACHABLE}/hook']
    if dead_first:
        webhook_urls.reverse()

    for _run in range(2):
        result = run_with_channels(discord={'webhook_urls': webhook_urls})
        assert result.returncode == 0, result.stderr

    assert [path for path, _body in messenger.received] == ['/hook']


def test_a_rejected_message_does_not_repeat_the_delivered_ones(configured, caplog):
    config, _opts = configured
    config.set_property('telegram', telegram())
    service = TelegramService(config)
    sent = []

    def send(message):
        if message == 'rejected':
            raise RuntimeError('rejected by Telegram')
        sent.append(message)

    service._send_each(send, ['first', 'rejected', 'last'])

    assert sent == ['first', 'last']
    assert '1 of 3 messages were not delivered' in caplog.text
    with pytest.raises(RuntimeError, match='rejected by Telegram'):
        service._send_each(send, ['rejected'])


def test_messages_that_were_never_tried_are_reported_as_lost(configured, caplog):
    config, _opts = configured
    config.set_property('telegram', telegram())
    attempts = []

    def send_until_the_network_drops(message):
        attempts.append(message)
        if len(attempts) > 1:
            raise ConnectionError('Telegram is not reachable')

    TelegramService(config)._send_each(send_until_the_network_drops, [1, 2, 3, 4, 5])

    assert attempts == [1, 2]
    assert '4 of 5 messages were not delivered and are not sent again' in caplog.text


def test_an_unreachable_xmpp_server_is_tried_once(configured, monkeypatch):
    config, _opts = configured
    config.set_property('xmpp', {'sender': 'bot@example.org', 'password': 'fake', 'target': 'me@example.org'})
    connects = []
    monkeypatch.setattr('xmpp.Client.connect', lambda _client, **_options: connects.append(1) or '')

    with pytest.raises(ConnectionError, match='XMPP server is not reachable'):
        XmppService(config).deliver(['first', 'second'])

    assert len(connects) == 1


def test_ntfy_errors_do_not_contain_the_server_url(messenger):
    with pytest.raises(ConnectionError, match='ntfy is not reachable') as unreachable:
        NtfyShooter('moodle', f'{UNREACHABLE}/?auth=fakesecret').send('', 'text')
    messenger.status = 403
    with pytest.raises(RuntimeError, match='403') as rejected:
        NtfyShooter('moodle', f'{messenger.url}/?auth=fakesecret').send('', 'text')

    assert 'fakesecret' not in str(unreachable.value) + str(rejected.value)


def test_a_dead_channel_is_reported_in_one_line(run_with_channels):
    result = run_with_channels(prepare=TELEGRAM_IS_DOWN, telegram=telegram())

    assert result.stderr.count('Telegram is not reachable') == 1
    assert 'Traceback' not in result.stderr


def test_a_token_with_a_trailing_space_works_and_is_censored(run_with_channels, messenger):
    result = run_with_channels(
        '--verbose', prepare=messenger.redirect_telegram, telegram={'token': TELEGRAM_TOKEN + ' ', 'chat_id': '42'}
    )

    assert messenger.received[0][0] == f'/bot{TELEGRAM_TOKEN}/sendMessage'
    assert TELEGRAM_TOKEN not in result.stderr


def test_webhook_urls_that_are_no_list_are_reported(run_with_channels):
    result = run_with_channels(discord={'webhook_urls': 5})

    assert result.returncode == 0, result.stderr
    assert 'discord.webhook_urls in config.json must be a list of addresses' in result.stderr


def test_one_webhook_without_the_brackets_of_a_list_gets_the_messages(run_with_channels, messenger):
    run_with_channels(discord={'webhook_urls': f'{messenger.url}/hook'})

    assert [path for path, _body in messenger.received] == ['/hook']


def test_an_invalid_webhook_does_not_disable_the_valid_one(run_with_channels, messenger):
    result = run_with_channels(discord={'webhook_urls': [None, f'{messenger.url}/hook']})

    assert 'discord.webhook_urls[0] in config.json must be a text. It is ignored.' in result.stderr
    assert [path for path, _body in messenger.received] == ['/hook']


def test_sentry_events_contain_no_secrets(run_with_channels, messenger):
    reject_every_message = (
        'from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter\n'
        f'TelegramShooter.API_URL = {messenger.url!r}\n'
        'def reject(self, response): raise RuntimeError("rejected")\n'
        'TelegramShooter._check_errors = reject\n'
    )

    result = run_with_channels(
        prepare=PRINT_SENTRY_EVENTS + reject_every_message, telegram=telegram(), sentry_dsn=SENTRY_DSN
    )

    assert '/bot[censored]/sendMessage' in result.stdout
    for secret in (TELEGRAM_TOKEN, TOKEN, PRIVATE_TOKEN):
        assert secret not in result.stdout


def test_sentry_events_contain_no_autologin_key(run_with_channels, fake_moodle):
    fake_moodle.enable_web_login()
    crash_with_the_key_in_local_variables = (
        'from moodle_dl.moodle.request_helper import RequestHelper\n'
        'def crash(self, url, data, cookie_jar_path): raise RuntimeError("unexpected")\n'
        'RequestHelper.post_URL = crash\n'
    )

    result = run_with_channels(
        prepare=PRINT_SENTRY_EVENTS + crash_with_the_key_in_local_variables,
        download_also_with_cookie=True,
        sentry_dsn=SENTRY_DSN,
    )

    assert fake_moodle.calls_of('tool_mobile_get_autologin_key')
    assert '"exception"' in result.stdout
    assert 'fakeautologinkey' not in result.stdout


def test_an_unreachable_autologin_does_not_stop_the_run_or_log_its_key(run_with_channels, fake_moodle, workdir):
    fake_moodle.enable_web_login()
    break_the_autologin = (
        'import requests\n'
        'post = requests.Session.post\n'
        'def fail(self, url, **options):\n'
        '    if "autologin.php" in url: raise requests.ConnectionError("Connection refused")\n'
        '    return post(self, url, **options)\n'
        'requests.Session.post = fail\n'
    )

    result = run_with_channels('--verbose', prepare=break_the_autologin, download_also_with_cookie=True)

    assert result.returncode == 0
    assert list(workdir.rglob('notes.pdf'))
    assert 'The Moodle cookie could not be checked or fetched' in result.stderr
    assert 'fakeautologinkey' not in result.stdout + result.stderr


@pytest.mark.parametrize('dsn', [42, True, {'dsn': 'value'}, 'no dsn'])
def test_an_unusable_sentry_dsn_is_reported_and_the_run_goes_on(run_with_channels, dsn):
    result = run_with_channels(sentry_dsn=dsn)

    assert result.returncode == 0, result.stderr
    assert 'The option "sentry_dsn" in config.json' in result.stderr


def test_skipped_cookie_lines_reach_neither_the_log_nor_sentry(run_with_channels, fake_moodle, workdir):
    fake_moodle.files.clear()
    (workdir / 'Cookies.txt').write_text(
        '# Netscape HTTP Cookie File\nexample.org\tFALSE\t/\tMissingFields\tfakecookievalue\n'
        'example.org\tFALSE\t/\tTRUE\tfakecookievalue\tInvalidDate\tfakecookievalue\n'
    )

    result = run_with_channels('--verbose', prepare=PRINT_SENTRY_EVENTS, sentry_dsn=SENTRY_DSN)

    assert 'Error while trying to download file' in result.stdout
    assert 'Skipping line 2 of the cookie file' in result.stdout
    assert 'Skipping line 3 of the cookie file' in result.stderr
    assert 'fakecookievalue' not in result.stdout + result.stderr


def test_the_xmpp_library_never_prints_what_it_sends(monkeypatch):
    monkeypatch.setattr('sys.argv', ['moodle-dl', '--verbose'])

    shooter = XmppShooter('bot@example.org', 'a password', 'me@example.org')

    assert not shooter.connection._DEBUG.is_active('socket')


def test_a_message_that_discord_refuses_is_sent_again_in_the_next_run(run_with_channels, messenger):
    discord = {'webhook_urls': [f'{messenger.url}/hook']}
    messenger.status = 400

    refused = run_with_channels(discord=discord)
    messenger.status = 204
    run_with_channels(discord=discord)
    run_with_channels(discord=discord)

    assert refused.returncode == 0, refused.stderr
    assert 'Status code: 400' in refused.stderr
    assert 'sent again on the next run' in refused.stderr
    assert len(messenger.received) == 2
    assert 'notes.pdf' in messenger.received[1][1]['content']


SEND_TO_A_CHAT = {
    'telegram': lambda url: TelegramShooter(TELEGRAM_TOKEN, '42').send('text'),
    'discord': lambda url: DiscordShooter(f'{url}/hook').send({'content': 'text'}),
    'ntfy': lambda url: NtfyShooter('moodle', url).send('', 'text'),
}


@pytest.fixture(params=SEND_TO_A_CHAT)
def send_to_a_chat(request, messenger, monkeypatch):
    monkeypatch.setattr(TelegramShooter, 'API_URL', messenger.url)
    return lambda: SEND_TO_A_CHAT[request.param](messenger.url)


@pytest.fixture
def waited(monkeypatch):
    "How many seconds the program waited each time, without waiting"
    seconds = []
    monkeypatch.setattr('moodle_dl.notifications.patient_request.time.sleep', seconds.append)
    return seconds


@pytest.mark.parametrize(
    ('header', 'answer', 'seconds'),
    [('0.5', None, 0.5), (None, 30, 30), (None, None, 5), ('nan', None, 5), ('soon', None, 5), ('-3', None, 0)],
)
def test_a_chat_that_was_too_busy_gets_the_message_again(send_to_a_chat, messenger, waited, header, answer, seconds):
    messenger.retry_after_header, messenger.retry_after_answer = header, answer
    messenger.first_statuses = [429, 429]

    send_to_a_chat()

    assert waited == [seconds, seconds]
    assert len(messenger.received) == 3


@pytest.mark.parametrize(('wanted_break', 'tries'), [('1', 3), ('3600', 1)])
def test_a_chat_that_stays_too_busy_is_an_error(send_to_a_chat, messenger, waited, wanted_break, tries):
    messenger.status = 429
    messenger.retry_after_header = wanted_break

    with pytest.raises(ConnectionError, match='Too many messages'):
        send_to_a_chat()

    assert len(messenger.received) == tries


def test_all_messages_together_wait_only_for_a_limited_time(messenger, waited, monkeypatch):
    monkeypatch.setattr(TelegramShooter, 'API_URL', messenger.url)
    messenger.retry_after_header = '60'
    shooter = TelegramShooter(TELEGRAM_TOKEN, '42')

    with pytest.raises(ConnectionError, match='Too many messages'):
        for _ in range(20):
            messenger.first_statuses = [429]
            shooter.send('text')

    assert sum(waited) == 600


def test_names_never_notify_other_members_of_a_discord_server(messenger):
    DiscordShooter(f'{messenger.url}/hook').send({'content': '@everyone'})

    assert messenger.received[0][1]['allowed_mentions'] == {'parse': []}


@pytest.mark.parametrize(('language', 'title'), [('en', 'New in Analysis I'), ('de', 'Neu in Analysis I')])
def test_a_run_writes_in_the_language_of_the_config(run_with_channels, messenger, language, title):
    run_with_channels(prepare=messenger.redirect_telegram, telegram=telegram(), language=language)

    assert title in messenger.received[0][1]['text']


def test_an_error_that_ends_the_run_says_what_to_do(run_with_channels, messenger):
    result = run_with_channels(prepare=messenger.redirect_telegram, telegram=telegram(), token='old', language='de')

    assert result.returncode == 1
    assert 'Bitte melde dich neu an' in messenger.received[0][1]['text']
    assert 'moodle-dl --new-token' in messenger.received[0][1]['text']


@pytest.mark.parametrize('error', ['KeyboardInterrupt', 'BrokenPipeError'])
def test_a_run_that_the_user_stops_sends_no_message(run_with_channels, messenger, error):
    stop = f'from moodle_dl.moodle.moodle_service import MoodleService\ndef stop(*_): raise {error}\n'

    run_with_channels(
        prepare=f'{messenger.redirect_telegram}\n{stop}MoodleService.fetch_state = stop', telegram=telegram()
    )

    assert messenger.received == []


def test_the_wizard_sends_a_test_message_and_asks_for_error_reports(run_with_channels, messenger, workdir):
    answers = [f'{messenger.url}/hook', '', 'maybe', 'y']
    prepare = (
        f'answers = iter({answers!r})\n'
        'import builtins, moodle_dl.cli.prompts\n'
        'builtins.input = lambda *_: next(answers)\n'
        'moodle_dl.cli.prompts.Cutie.prompt_yes_or_no = lambda *_: True\n'
        'import moodle_dl.cli.notifications_wizard as wizard\n'
        'wizard.language_of_environment = lambda: "de"\n'
    )

    result = run_with_channels('--change-notification-discord', prepare=prepare)

    assert result.returncode == 0, result.stderr
    assert 'Moodle-DL' in messenger.received[0][1]['content']
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['discord'] == {'webhook_urls': [f'{messenger.url}/hook'], 'send_error_msg': True}
    assert saved['system_language'] == 'de'


def test_a_paused_channel_gets_no_news_and_no_error_reports(run_with_channels, fake_moodle, messenger, workdir):
    fake_moodle.file_errors[''] = file_error('nopermissions')
    paused = {'telegram': {**telegram(), 'send_error_msg': True}}

    failing = run_with_channels(prepare=messenger.redirect_telegram, paused_notifications=paused)
    fake_moodle.file_errors.clear()
    working = run_with_channels(prepare=messenger.redirect_telegram, paused_notifications=paused)

    assert (failing.returncode, working.returncode) == (0, 0)
    assert list(workdir.rglob('notes.pdf'))
    assert messenger.received == []


@pytest.mark.parametrize('others', ['all are paused', 'another one is on'])
def test_what_was_new_during_a_pause_is_not_sent_later(run_with_channels, messenger, others):
    discord = {'webhook_urls': [f'{messenger.url}/api/{WEBHOOK_SECRET}']}
    is_other_on = others == 'another one is on'
    other = {'discord': discord} if is_other_on else {}

    run_with_channels(prepare=messenger.redirect_telegram, paused_notifications={'telegram': telegram()}, **other)
    during_the_pause = len(messenger.received)
    run_with_channels(prepare=messenger.redirect_telegram, telegram=telegram(), **other)

    assert during_the_pause == (1 if is_other_on else 0)
    assert len(messenger.received) == during_the_pause


def test_log_responses_only_reads(run_with_channels, messenger, fake_moodle, workdir):
    result = run_with_channels('--log-responses', prepare=messenger.redirect_telegram, telegram=telegram())

    assert result.returncode == 0, result.stderr
    assert 'core_course_get_contents' in (workdir / 'responses.log').read_text(encoding='utf-8')
    assert fake_moodle.downloads == []
    assert not (workdir / 'Analysis I').exists()
    assert messenger.received == []
    next_result = run_with_channels(prepare=messenger.redirect_telegram, telegram=telegram())
    assert next_result.returncode == 0, next_result.stderr
    assert len(fake_moodle.downloads) == len(messenger.received) == 1
