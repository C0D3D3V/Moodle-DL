"""Servers without encryption that get the token, because the user allows them by name. Only files may go there."""

import json
import logging
from types import SimpleNamespace

import pytest
from requests.exceptions import InvalidURL

from moodle_dl.config import ConfigHelper
from moodle_dl.config_schema import view_logging_option
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.core.unencrypted_servers import NoServerError, read_unencrypted_server
from moodle_dl.failures import DownloadFailureKind, MovedMoodleError, classify_failed_download
from moodle_dl.moodle.login_guard import (
    AddressForSecrets,
    FileElsewhereError,
    RefusedFileError,
    TokenGuard,
    UnencryptedFileError,
    find_address_for_secrets,
)
from moodle_dl.moodle.request_helper import RequestHelper
from moodle_dl.notifications.console.console_service import ConsoleService
from moodle_dl.run_options import format_command_line_flags, leave_out_permissions
from tests.conftest import load_configured, make_opts
from tests.core.test_login_guard import CONTENT, HTTP, HTTPS, list_a_file, open_session
from tests.fake_moodle import SESSION_COOKIE, TOKEN, resource_module, section
from tests.moved_moodle import many_names, parse

KEY = 'send_token_unencrypted_to'
FILES = 'http://files.uni.example:{http_port}'
SITE = parse('https://moodle.uni.example')
TOKEN_OF_A_MOODLE = '0123456789abcdef' * 2


@pytest.fixture
def names(monkeypatch):
    with many_names(monkeypatch) as names:
        yield names


def server_of(address: str) -> str:
    return address.partition('://')[2]


@pytest.mark.parametrize(
    ('text', 'server'),
    [
        ('files.uni.example', 'files.uni.example'),
        (' HTTP://Files.Uni.Example/x/y.pdf?token=1#2 ', 'files.uni.example'),
        ('files.uni.example:80', 'files.uni.example'),
        ('files.uni.example:0080', 'files.uni.example'),
        ('files.uni.example:8080', 'files.uni.example:8080'),
        ('files.uni.example:443', 'files.uni.example:443'),
        ('www.files.uni.example', 'www.files.uni.example'),
        # The name system can look for a name without the dot in the local network first.
        ('files.uni.example.', 'files.uni.example.'),
        ('stra\u00dfe.example', 'xn--strae-oqa.example'),
        ('M\u00dcLLER.example', 'xn--mller-kva.example'),
        ('xn--mller-kva.example', 'xn--mller-kva.example'),
        # A Cyrillic letter that looks like a Latin one
        ('m\u0455.example', 'xn--m-dvb.example'),
        ('10.0.0.5:8080', '10.0.0.5:8080'),
        ('[::1]:8080', '[::1]:8080'),
        ('[2001:DB8:0:0:0:0:0:1]', '[2001:db8::1]'),
        (f'{"a" * 63}.example:8080', f'{"a" * 63}.example:8080'),
        (f'{TOKEN_OF_A_MOODLE}.example', f'{TOKEN_OF_A_MOODLE}.example'),
    ],
)
def test_the_name_of_a_server_is_read_in_one_form(text, server):
    assert read_unencrypted_server(text) == server
    assert read_unencrypted_server(server) == server


@pytest.mark.parametrize(
    'text',
    [
        '',
        f'user@{TOKEN}',
        'https://files.uni.example',
        'ftp://files.uni.example',
        'user@files.uni.example',
        'http://user:geheim@files.uni.example/x',
        'files.uni.example\\@evil.example',
        '\x1fhttp://files.uni.example',
        'files.uni.example, other.example',
        'files uni.example',
        '*.uni.example',
        '//files.uni.example',
        'http:files.uni.example',
        'files.uni.example:',
        'files.uni.example:0',
        'files.uni.example:99999',
        'files.uni.example:80:80',
        'files%2euni.example',
        '\uff46iles.uni.example',
        '::1',
        '[fe80::1%25eth0]',
        f'{"a" * 64}.example',
        f'{"a" * 64}.example:8080',
        '.'.join(['a' * 60] * 5) + ':8080',
        '\u00fc' * 60 + '.example:8080',
        TOKEN_OF_A_MOODLE,
        f'http://{TOKEN_OF_A_MOODLE.upper()}/x',
    ],
)
def test_what_is_no_plain_server_is_refused_without_repeating_it(text):
    with pytest.raises(NoServerError) as error:
        read_unencrypted_server(text)

    assert str(error.value) == 'This is not a server. Write it like files.uni.example'
    assert error.value.given == text


@pytest.mark.parametrize(
    ('listed', 'is_allowed'),
    [
        ('http://files.uni.example/x', True),
        ('HTTP://FILES.uni.example:80/x', True),
        ('http://files.uni.example:8080/x', False),
        ('http://www.files.uni.example/x', False),
        ('http://a.files.uni.example/x', False),
        ('http://uni.example/x', False),
        ('http://files.uni.example./x', False),
        ('http://files.uni.example.evil.example/x', False),
    ],
)
def test_a_permission_counts_only_for_exactly_this_server(listed, is_allowed):
    allowed = {read_unencrypted_server('files.uni.example')}
    if is_allowed:
        assert find_address_for_secrets(listed, SITE, allowed) == AddressForSecrets(listed, 'files.uni.example')
    else:
        with pytest.raises(UnencryptedFileError) as error:
            find_address_for_secrets(listed, SITE, allowed)
        # What the user would have to allow
        assert find_address_for_secrets(listed, SITE, {error.value.server_to_allow}).address == listed
    # No permission counts for cookies, so none is offered.
    with pytest.raises(UnencryptedFileError) as error:
        find_address_for_secrets(listed, SITE)
    assert error.value.server_to_allow == ''


def test_a_name_that_is_too_long_is_never_offered():
    with pytest.raises(InvalidURL):
        find_address_for_secrets(f'http://{"a" * 64}.example:8080/x', SITE, {':8080'})


def test_the_moodle_itself_stays_encrypted_even_if_it_is_allowed():
    address = find_address_for_secrets('http://moodle.uni.example/x', SITE, {'moodle.uni.example'})

    assert address == AddressForSecrets('https://moodle.uni.example/x')


@pytest.mark.parametrize(
    ('target', 'error'),
    [
        ('http://files.uni.example/y', None),
        ('https://files.uni.example/y', None),
        ('https://moodle.uni.example/y', None),
        ('http://www.files.uni.example/y', FileElsewhereError),
        ('http://files.uni.example:8080/y', FileElsewhereError),
        ('http://third.example/y', FileElsewhereError),
        ('https://third.example/y', FileElsewhereError),
        ('http://moodle.uni.example/y', UnencryptedFileError),
    ],
)
def test_where_an_allowed_server_may_lead_the_token(target, error):
    guard = TokenGuard(TOKEN, [SITE], 'files.uni.example')

    if error is None:
        guard.check(f'{target}?token={TOKEN}')
    else:
        with pytest.raises(error) as refusal:
            guard.check(f'{target}?token={TOKEN}')
        assert getattr(refusal.value, 'server_to_allow', '') == ''


@pytest.mark.parametrize('is_flag', [False, True])
@pytest.mark.parametrize('modname', ['resource', 'moodecvideo'])
def test_a_file_of_an_allowed_server_arrives_with_one_warning(names, workdir, caplog, modname, is_flag):
    other = names.address(FILES)
    site = list_a_file(names, names.address(HTTPS), other, modname=modname)
    second = names.site_of[other].add_file('12/mod_resource/content/1/second.pdf', CONTENT)
    site.course_contents[101][0]['modules'].append(resource_module(502, 'S', second, 'second.pdf', len(CONTENT), 1))
    session = open_session(workdir, site, **({} if is_flag else {KEY: [server_of(other).upper()]}))
    if is_flag:
        session.opts.send_token_unencrypted_to = [server_of(other)]
    before = (workdir / 'config.json').read_text(encoding='utf-8')

    with caplog.at_level(logging.WARNING):
        assert run_sync(session, RunControl(), []) == []

    assert sorted(path.name for path in workdir.rglob('*.pdf')) == ['notes.pdf', 'second.pdf']
    warnings = [record.getMessage() for record in caplog.records if KEY in record.getMessage()]
    assert warnings == [
        f'The key to your account is sent to {server_of(other)} without encryption, because {KEY} allows it.'
    ]
    assert (workdir / 'config.json').read_text(encoding='utf-8') == before


@pytest.mark.parametrize('allowed', [[], ['files.uni.example'], ['www.files.uni.example:{http_port}']])
def test_a_file_of_another_server_is_refused_and_the_command_line_names_the_way(names, workdir, capsys, allowed):
    other = names.address(FILES)
    session = open_session(
        workdir, list_a_file(names, names.address(HTTPS), other), **{KEY: list(map(names.address, allowed))}
    )

    failed = run_sync(session, RunControl(), [ConsoleService(session.config)])

    failure = classify_failed_download(failed[0].status.error)
    assert (failure.kind, failure.server_to_allow) == (DownloadFailureKind.UNENCRYPTED, server_of(other))
    assert names.received_at(other) == []
    output = capsys.readouterr().out
    assert (
        f'To load the files from {server_of(other)} all the same, use --send-token-unencrypted-to {server_of(other)}.'
        ' Dangerous: others in the same network could then read the key to your account.'
    ) in output
    assert TOKEN not in output
    assert 'pluginfile.php' not in output


@pytest.mark.parametrize('status', [302, 308])
@pytest.mark.parametrize(
    'new',
    [
        'http://third.example:{http_port}',
        'https://third.example:{https_port}',
        'http://www.files.uni.example:{http_port}',
        HTTP,
    ],
)
def test_an_allowed_server_leads_the_token_nowhere_else(names, workdir, new, status):
    other, new = names.address(FILES), names.address(new)
    site = list_a_file(names, names.address(HTTPS), other)
    if new not in names.site_of:
        names.add_moodle(new)
    names.target_of, names.status = {other: new}, status
    names.is_led = lambda path: path.endswith('notes.pdf')

    failed = run_sync(open_session(workdir, site, **{KEY: [server_of(other)]}), RunControl(), [])

    assert [isinstance(task.status.error, RefusedFileError) for task in failed] == [True]
    assert classify_failed_download(failed[0].status.error).server_to_allow == ''
    assert names.received_at(other)
    assert names.received_at(new) == []


def test_the_moodle_can_not_lead_a_file_to_an_allowed_server(names, workdir):
    moodle, other = names.address(HTTPS), names.address(FILES)
    site = list_a_file(names, moodle, moodle)
    names.add_moodle(other)
    names.target_of = {moodle: other}
    names.is_led = lambda path: path.endswith('notes.pdf')

    failed = run_sync(open_session(workdir, site, **{KEY: [server_of(other)]}), RunControl(), [])

    assert [type(task.status.error) for task in failed] == [FileElsewhereError]
    assert names.received_at(other) == []


def test_the_web_service_never_goes_to_an_allowed_server(names, workdir):
    moodle, other = names.address(HTTPS), names.address(FILES)
    site = names.add_moodle(moodle)
    names.add_moodle(other)
    names.target_of = {moodle: other}
    session = open_session(workdir, site, **{KEY: [server_of(other)]})

    with pytest.raises(MovedMoodleError):
        RequestHelper(session.config, session.opts, parse(moodle), TOKEN).post('core_enrol_get_users_courses')

    assert names.received_at(other) == []


def test_cookies_and_an_activity_that_needs_them_never_go_to_an_allowed_server(names, workdir):
    other = names.address(FILES)
    site = list_a_file(names, names.address(HTTPS), other)
    site.enable_web_login()
    talk = {'id': 502, 'name': 'Talk', 'modname': 'lti', 'url': f'{other}/mod/lti/view.php?id=502'}
    site.course_contents[101].append(section(12, 'T', [talk]))
    session = open_session(workdir, site, **{view_logging_option('lti'): True, KEY: [server_of(other)]})
    row = f'.uni.example\tTRUE\t/\tFALSE\t0\tMoodleSession\t{SESSION_COOKIE}\n'
    (workdir / 'Cookies.txt').write_text('# Netscape HTTP Cookie File\n' + row, encoding='utf-8')

    failed = run_sync(session, RunControl(), [])

    assert [classify_failed_download(task.status.error).server_to_allow for task in failed] == ['']
    assert [path.name for path in workdir.rglob('*.pdf')] == ['notes.pdf']
    received = names.received_at(other)
    assert received
    assert SESSION_COOKIE not in str(received)
    assert 'mod/lti' not in str(received)


@pytest.mark.parametrize(
    'value', ['files.uni.example', None, 5, {}, [5], [['files.uni.example']], ['files.uni.example', 'a b'], ['']]
)
def test_a_broken_value_allows_nothing_and_is_reported_once(fake_moodle, workdir, caplog, value):
    config, opts = load_configured(workdir, fake_moodle, **{KEY: value})

    allowed = [config.get_download_options(opts).servers_allowed_without_encryption for _ in range(2)]

    assert allowed == [frozenset(), frozenset()]
    assert [record.getMessage() for record in caplog.records] == [
        f'{KEY} in config.json must be a list of servers, for example ["files.uni.example"]. It is ignored.'
    ]


def test_a_permission_is_added_to_those_before_and_to_nothing_else(fake_moodle, workdir):
    config, _opts = load_configured(workdir, fake_moodle, **{KEY: ['A.example']})
    before = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))

    config.allow_servers_without_encryption(['a.example'])
    unchanged = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    config.allow_servers_without_encryption(['b.example:8080', 'a.example'])

    assert unchanged == before
    after = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert after == before | {KEY: ['a.example', 'b.example:8080']}


def test_a_permission_keeps_the_readable_entries_of_a_damaged_list(fake_moodle, workdir):
    config, _opts = load_configured(workdir, fake_moodle, **{KEY: ['good.example', 'a b', 5]})
    was_damaged = config.is_list_of_unencrypted_servers_damaged()
    was_named = config.get_servers_of_a_damaged_list()

    config.allow_servers_without_encryption(['files.uni.example'])

    assert was_damaged
    assert was_named == ['good.example']
    assert config.get_servers_of_a_damaged_list() == []
    assert not config.is_list_of_unencrypted_servers_damaged()
    assert config.get_servers_allowed_without_encryption() == ['good.example', 'files.uni.example']


def test_the_flag_counts_in_addition_to_the_saved_servers(fake_moodle, workdir):
    config, _opts = load_configured(workdir, fake_moodle, **{KEY: ['a.example']})
    flag = '--send-token-unencrypted-to'
    opts = make_opts(workdir, flag, 'B.example', flag, 'http://c.example:8080/x')

    options = ConfigHelper.get_download_options(config, opts)

    assert options.servers_allowed_without_encryption == {'a.example', 'b.example', 'c.example:8080'}
    assert format_command_line_flags(opts) == [f'{flag} b.example', f'{flag} c.example:8080']
    assert make_opts(workdir).send_token_unencrypted_to == []


@pytest.mark.parametrize('value', [f'user@{TOKEN_OF_A_MOODLE}', TOKEN_OF_A_MOODLE])
@pytest.mark.parametrize('form', ['{} {}', '{}={}'])
def test_a_wrong_flag_ends_the_start_without_repeating_it(workdir, capsys, form, value):
    with pytest.raises(SystemExit) as error:
        make_opts(workdir, *form.format('--send-token-unencrypted-to', value).split())

    assert error.value.code == 2
    text = capsys.readouterr().err
    assert 'This is not a server. Write it like files.uni.example' in text
    assert TOKEN_OF_A_MOODLE not in text


@pytest.mark.parametrize(
    'flags',
    [
        ['--send-token-unencrypted-to', 'a.example'],
        ['--send-token-unencrypted-to=a.example'],
        ['--send-token-unencrypted-to', 'a.example', '--send-token-unencrypted-to=b.example'],
        ['--send', 'a.example', '--se=b.example'],
    ],
)
def test_a_new_start_by_the_program_gets_every_argument_but_the_permissions(workdir, flags):
    others = ['--gui', '--path', str(workdir), '-scv', '--max-parallel-downloads=3', '--verbose']
    arguments = [*others[:3], *flags, *others[3:]]

    assert make_opts(workdir, *arguments).send_token_unencrypted_to
    assert leave_out_permissions(arguments) == others


def test_several_servers_stand_in_one_line(capsys):
    def failed(server: str, server_to_allow: str) -> SimpleNamespace:
        error = UnencryptedFileError(server, is_led=not server_to_allow, server_to_allow=server_to_allow)
        return SimpleNamespace(filename='x', status=SimpleNamespace(error=error, get_error_text=lambda: 'text'))

    ConsoleService(None).notify_about_failed_downloads(
        [failed('b.example', 'b.example'), failed('a.example', 'a.example'), failed('c.example', '')]
    )

    text = capsys.readouterr().out
    assert text.count('To load the files from') == 1
    assert (
        'from a.example and b.example all the same, use'
        ' --send-token-unencrypted-to a.example --send-token-unencrypted-to b.example.'
    ) in text
    assert 'c.example' not in text
