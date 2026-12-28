"""An error of a mail or chat server never shows the password, however the server repeats it."""

import base64
import smtplib
from types import SimpleNamespace

import pytest

from moodle_dl.error_text import describe_error, describe_traceback
from moodle_dl.notifications.mail import mail_shooter
from moodle_dl.notifications.mail.mail_shooter import MailShooter
from moodle_dl.notifications.xmpp import xmpp_shooter
from moodle_dl.notifications.xmpp.xmpp_shooter import XmppShooter

USER = 'robin'


def encoded(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def answers_with(password: str) -> list[str]:
    logins = (password, f'\0{USER}\0{password}', f'{USER}@jabber.sample\0{USER}\0{password}')
    return [
        *(
            form
            for login in logins
            for form in (login, encoded(login), encoded(login).rstrip('='), login.encode().hex())
        ),
        f'user {USER}\n{password}',
        password.replace('&', '&amp;'),
        password[::-1],
    ]


class MailServer:
    "Stands in for smtplib.SMTP."

    login_error: Exception | None = None
    answer_to_quit: Exception | None = None
    sent: list

    def __init__(self, *_address):
        type(self).is_closed = False

    def starttls(self):
        pass

    def login(self, _username, _password):
        if self.login_error:
            raise self.login_error

    def send_message(self, message):
        self.sent.append(message)

    def quit(self):
        if self.answer_to_quit:
            raise self.answer_to_quit

    def close(self):
        type(self).is_closed = True


@pytest.fixture
def mail_server(monkeypatch):
    server = type('Server', (MailServer,), {'sent': []})
    monkeypatch.setattr(mail_shooter.smtplib, 'SMTP', server)
    return server


def send_mail(password: str = 'geheim7'):
    MailShooter('a@example.org', 'smtp.invalid', 587, USER, password).send('b@example.org', 's', 't', 'h', {})


def error_of_a_mail(mail_server, login_error: Exception, password: str = 'geheim7') -> Exception:
    mail_server.login_error = login_error
    with pytest.raises(ConnectionError) as raised:
        send_mail(password)
    return raised.value


def error_of_a_chat(
    monkeypatch, login_error: Exception | None, password: str = 'geheim7', stream=None, is_connected=True
) -> Exception:
    class Client:
        Dispatcher = SimpleNamespace(Stream=stream or SimpleNamespace(features=None))

        def __init__(self, **_options):
            pass

        def connect(self):
            return True

        def isConnected(self):
            return 'tcp' if is_connected else ''

        def auth(self, **_login):
            if login_error:
                raise login_error

    monkeypatch.setattr(xmpp_shooter.xmpp, 'Client', Client)
    with pytest.raises(ConnectionError) as raised:
        XmppShooter(f'{USER}@jabber.sample', password, 'b@jabber.sample').send('text')
    return raised.value


def everything_shown(error: Exception) -> str:
    return describe_error(error) + describe_traceback(error)


@pytest.mark.parametrize('password', ['geheim7', 'ab\\cdefgh', 'a"b\'c', 'pässwort', 'a&b<c', 'x'])
def test_a_login_error_does_not_repeat_what_the_server_answered(monkeypatch, mail_server, password):
    shown = set()
    for answer in answers_with(password):
        refused = smtplib.SMTPAuthenticationError(535, answer.encode())
        mail_server.answer_to_quit = smtplib.SMTPResponseException(535, answer.encode())

        shown_of_a_mail = everything_shown(error_of_a_mail(mail_server, refused, password))
        shown_of_a_chat = everything_shown(error_of_a_chat(monkeypatch, RuntimeError(answer), password))

        expected = 'The mail server refused the login (535). Check the user name and the password.'
        assert shown_of_a_mail.startswith(expected)
        assert shown_of_a_chat.startswith('The connection to the XMPP server broke during the login (RuntimeError).')
        shown.add((shown_of_a_mail, shown_of_a_chat))

    # Always the same text, so it has nothing of the answer.
    assert len(shown) == 1


@pytest.mark.parametrize(
    ('login_error', 'expected'),
    [
        (smtplib.SMTPAuthenticationError(454, b'secret'), 'could not check the login (454). Try again later.'),
        (smtplib.SMTPHeloError(501, b'secret'), 'refused the login (501).'),
        (smtplib.SMTPNotSupportedError('secret'), 'offers no way to log in that Moodle-DL knows.'),
        (smtplib.SMTPException('secret'), 'offers no way to log in that Moodle-DL knows.'),
        (smtplib.SMTPServerDisconnected('secret'), 'broke during the login (SMTPServerDisconnected).'),
        (TimeoutError('secret'), 'broke during the login (TimeoutError).'),
    ],
)
def test_a_login_error_says_what_happened(mail_server, login_error, expected):
    error = error_of_a_mail(mail_server, login_error)

    assert expected in describe_error(error)
    assert 'secret' not in everything_shown(error)


def test_a_password_that_can_not_be_sent_is_not_quoted(mail_server):
    with pytest.raises(UnicodeEncodeError) as raised:
        'geheimä'.encode('ascii')

    error = error_of_a_mail(mail_server, raised.value, 'geheimä')

    assert describe_error(error) == ('The user name or the password has characters that the mail server can not take.')
    assert 'xe4' not in everything_shown(error)


def test_a_refused_login_to_a_chat_server_says_so(monkeypatch):
    "The library returns without an error then."
    assert 'The XMPP server refused the login.' in describe_error(error_of_a_chat(monkeypatch, None))


class Stream:
    def __init__(self, *mechanisms: str):
        offered = ''.join(f'<mechanism>{name}</mechanism>' for name in mechanisms)
        namespace = 'urn:ietf:params:xml:ns:xmpp-sasl'
        self.features = xmpp_shooter.xmpp.simplexml.NodeBuilder(
            f'<features><mechanisms xmlns="{namespace}">{offered}</mechanisms></features>'
        ).getDom()


@pytest.mark.parametrize(
    ('mechanisms', 'expected'),
    [
        (('SCRAM-SHA-1', 'EXTERNAL'), 'The XMPP server offers no way to log in that Moodle-DL knows.'),
        (('SCRAM-SHA-1', 'PLAIN'), 'The XMPP server refused the login.'),
    ],
)
def test_a_chat_server_without_a_known_login_has_not_refused_the_password(monkeypatch, mechanisms, expected):
    error = error_of_a_chat(monkeypatch, None, stream=Stream(*mechanisms))

    assert describe_error(error).startswith(expected)


def test_a_connection_that_breaks_during_the_login_is_no_refused_password(monkeypatch):
    error = error_of_a_chat(monkeypatch, None, is_connected=False)

    assert describe_error(error) == 'The connection to the XMPP server broke during the login (ConnectionError).'


def test_a_chat_server_with_the_old_login_gets_the_message(monkeypatch):
    sent = []

    class Client:
        def __init__(self, **_options):
            pass

        def connect(self):
            return True

        def auth(self, **_login):
            return 'old_auth'

        def send(self, message):
            sent.append(message)

    monkeypatch.setattr(xmpp_shooter.xmpp, 'Client', Client)

    XmppShooter(f'{USER}@jabber.sample', 'geheim7', 'b@jabber.sample').send('text')

    assert len(sent) == 1


def test_a_mail_that_was_sent_counts_as_sent_although_the_goodbye_failed(mail_server):
    mail_server.answer_to_quit = smtplib.SMTPResponseException(500, b'What?')

    send_mail()

    assert len(mail_server.sent) == 1
    assert mail_server.is_closed


def test_the_chat_library_prints_no_debug_output(monkeypatch):
    options = {}
    monkeypatch.setattr(xmpp_shooter.xmpp, 'Client', lambda **given: options.update(given))

    XmppShooter(f'{USER}@chat.invalid', 'geheim7', 'b@chat.invalid')

    assert options['debug'] is False
