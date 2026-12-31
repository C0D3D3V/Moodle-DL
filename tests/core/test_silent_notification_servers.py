"""Mail and XMPP servers that accept a connection and never answer, or only in small pieces."""

import contextlib
import logging
import re
import socket
import ssl
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync
from moodle_dl.error_text import describe_error
from moodle_dl.notifications.mail.mail_service import MailService
from moodle_dl.notifications.mail.mail_shooter import MailShooter
from moodle_dl.notifications.mail.smtp_connection import SmtpConnection
from moodle_dl.notifications.telegram.telegram_service import TelegramService
from moodle_dl.notifications.xmpp import xmpp_client
from moodle_dl.notifications.xmpp.xmpp_service import XmppService
from moodle_dl.notifications.xmpp.xmpp_shooter import XmppShooter
from tests.conftest import load_configured
from tests.fake_moodle import add_course_with_two_files
from tests.waiting import LIMIT_SECONDS

SELF_SIGNED = Path(__file__).parent.parent / 'fixtures' / 'self_signed_localhost.pem'
SECONDS_FOR_ANSWER = 0.3
SECONDS_BETWEEN_PIECES = 0.02


@pytest.fixture(autouse=True)
def short_limits(monkeypatch):
    monkeypatch.setattr(SmtpConnection, 'MAX_SECONDS_FOR_ANSWER', SECONDS_FOR_ANSWER)
    monkeypatch.setattr(xmpp_client.Client, 'MAX_SECONDS_FOR_ANSWER', SECONDS_FOR_ANSWER)


@pytest.fixture(autouse=True)
def known_name_of_this_computer(monkeypatch):
    "smtplib asks the system for it after the greeting, which can take more than half a minute on macOS."
    monkeypatch.setattr(socket, 'getfqdn', lambda _name='': 'computer.example.org')


class StuckServer:
    "Sends the first answers, each after something arrived, and then the last one without an end."

    def __init__(self, answers: list[bytes], endless_piece: bytes):
        self._answers = answers
        self._endless_piece = endless_piece
        self._is_over = threading.Event()
        self._socket = socket.create_server(('127.0.0.1', 0))
        self.port = self._socket.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        with contextlib.suppress(OSError):
            while not self._is_over.is_set():
                connection, _ = self._socket.accept()
                with connection, contextlib.suppress(OSError):
                    self._answer(connection)

    def _answer(self, connection: socket.socket) -> None:
        for number, answer in enumerate(self._answers):
            if number:
                connection.recv(4096)
            connection.sendall(answer)
        while not self._is_over.wait(SECONDS_BETWEEN_PIECES):
            connection.sendall(self._endless_piece)

    def close(self) -> None:
        self._is_over.set()
        # Wakes accept() on every system.
        with contextlib.suppress(OSError):
            socket.create_connection(('127.0.0.1', self.port), 1).close()
        self._socket.close()
        self._thread.join(LIMIT_SECONDS)


@pytest.fixture
def stuck_server():
    servers = []

    def start(*answers: bytes, endless_piece: bytes = b'') -> int:
        servers.append(StuckServer(list(answers), endless_piece))
        return servers[-1].port

    yield start
    for server in servers:
        server.close()


@pytest.fixture
def xmpp_goes_to(monkeypatch):
    def lead(port: int) -> None:
        monkeypatch.setattr(xmpp_client._Socket, 'srv_lookup', lambda _self, _server: ('127.0.0.1', port))

    return lead


def assert_ends_soon(send) -> ConnectionError | OSError:
    start = time.monotonic()
    with pytest.raises(OSError) as raised:
        send()
    assert time.monotonic() - start < LIMIT_SECONDS
    return raised.value


GREETING = b'220 mail.example.org\r\n'


@pytest.mark.parametrize(
    ('answers', 'endless_piece'),
    [
        ([], b''),
        ([], b'2'),
        ([], b'220-still busy\r\n'),
        ([GREETING], b''),
        ([GREETING], b'2'),
        ([GREETING, b'250-mail.example.org\r\n250 STARTTLS\r\n'], b''),
        # The client waits for the encryption.
        ([GREETING, b'250-mail.example.org\r\n250 STARTTLS\r\n', b'220 go on\r\n'], b''),
    ],
)
def test_a_mail_server_that_gets_stuck_ends_the_mail(stuck_server, answers, endless_piece):
    port = stuck_server(*answers, endless_piece=endless_piece)
    shooter = MailShooter('a@example.org', '127.0.0.1', port, 'student', 'fake')

    error = assert_ends_soon(lambda: shooter.send('b@example.org', 's', 't', 'h', {}))

    assert 'timed out' in describe_error(error)


@contextlib.contextmanager
def mail_server(answer_to_content: bytes | None):
    "Takes one mail. @return: Its port and what it received"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(SELF_SIGNED)
    mails = []

    def answer(connection: socket.socket) -> None:
        connection.sendall(GREETING)
        connection.recv(4096)
        connection.sendall(b'250-mail.example.org\r\n250 STARTTLS\r\n')
        connection.recv(4096)
        connection.sendall(b'220 go on\r\n')
        with context.wrap_socket(connection, server_side=True) as encrypted, encrypted.makefile('rb') as lines:
            for reply in (b'250-mail.example.org\r\n250 AUTH PLAIN', b'235 ok', b'250 ok', b'250 ok', b'354 go on'):
                lines.readline()
                encrypted.sendall(reply + b'\r\n')
            mails.append(b''.join(iter(lines.readline, b'.\r\n')))
            if answer_to_content is not None:
                encrypted.sendall(answer_to_content)
            with contextlib.suppress(OSError):
                lines.readline()
                encrypted.sendall(b'221 bye\r\n')

    with socket.create_server(('127.0.0.1', 0)) as server:
        thread = threading.Thread(target=lambda: answer(server.accept()[0]), daemon=True)
        thread.start()
        yield server.getsockname()[1], mails
        thread.join(LIMIT_SECONDS)


def test_a_mail_server_that_answers_gets_the_mail(monkeypatch):
    monkeypatch.setattr(SmtpConnection, 'MAX_SECONDS_FOR_ANSWER', LIMIT_SECONDS)

    with mail_server(b'250 ok\r\n') as (port, mails):
        shooter = MailShooter('a@example.org', '127.0.0.1', port, 'student', 'fake')
        shooter.send('b@example.org', 'New files', 'text', 'html', {})

    assert b'Subject: New files' in mails[0]


def test_the_answer_after_the_content_of_a_mail_has_a_limit_of_its_own(monkeypatch):
    monkeypatch.setattr(SmtpConnection, 'MAX_SECONDS_FOR_ANSWER', 2 * LIMIT_SECONDS)
    monkeypatch.setattr(SmtpConnection, 'MAX_SECONDS_FOR_ANSWER_TO_CONTENT', SECONDS_FOR_ANSWER)

    with mail_server(answer_to_content=None) as (port, mails):
        shooter = MailShooter('a@example.org', '127.0.0.1', port, 'student', 'fake')
        error = assert_ends_soon(lambda: shooter.send('b@example.org', 'New files', 'text', 'html', {}))

    assert 'timed out' in describe_error(error)
    assert len(mails) == 1


STREAM = b"<?xml version='1.0'?><stream:stream xmlns='jabber:client' xmlns:stream='http://etherx.jabber.org/streams'"
LOGIN = (
    b"<stream:features><mechanisms xmlns='urn:ietf:params:xml:ns:xmpp-sasl'>"
    b'<mechanism>PLAIN</mechanism></mechanisms></stream:features>'
)
START_OF_ENCRYPTION = b"<stream:features><starttls xmlns='urn:ietf:params:xml:ns:xmpp-tls'/></stream:features>"


@pytest.mark.parametrize(
    ('answers', 'endless_piece'),
    [
        ([], b''),
        ([], b' '),
        ([STREAM + b" version='1.0'>"], b''),
        ([STREAM + b" version='1.0'>"], b' '),
        ([STREAM + b" version='1.0'>" + LOGIN], b''),
        ([STREAM + b" version='1.0'>" + LOGIN], b' '),
        (
            [STREAM + b" version='1.0'>" + START_OF_ENCRYPTION, b"<proceed xmlns='urn:ietf:params:xml:ns:xmpp-tls'/>"],
            b'',
        ),
    ],
)
def test_an_xmpp_server_that_gets_stuck_ends_the_message(stuck_server, xmpp_goes_to, answers, endless_piece):
    xmpp_goes_to(stuck_server(*answers, endless_piece=endless_piece))
    shooter = XmppShooter('bot@chat.invalid', 'fake', 'me@chat.invalid')

    error = assert_ends_soon(lambda: shooter.send('text'))

    assert isinstance(error, ConnectionError)
    # On a busy computer the limit can already end the wait before the login.
    texts = ['did not answer in time'] + ['broke during the login'] * (LOGIN in b''.join(answers))
    assert any(text in describe_error(error) for text in texts)


def test_an_xmpp_server_that_answers_gets_the_message(xmpp_goes_to, monkeypatch):
    monkeypatch.setattr(xmpp_client.Client, 'MAX_SECONDS_FOR_ANSWER', LIMIT_SECONDS)
    received = []
    start_of_stream = STREAM + b" version='1.0' id='1'>"
    bind = b"<stream:features><bind xmlns='urn:ietf:params:xml:ns:xmpp-bind'/></stream:features>"

    def result(request: bytes, content: bytes = b'') -> bytes:
        [request_id] = re.findall(rb'id="([^"]+)"', request)
        return b'<iq type="result" id="%s">%s</iq>' % (request_id, content)

    def answer(connection: socket.socket) -> None:
        jid = b"<bind xmlns='urn:ietf:params:xml:ns:xmpp-bind'><jid>bot@chat.invalid/1</jid></bind>"
        for reply in (
            lambda _: start_of_stream + LOGIN,
            lambda _: b"<success xmlns='urn:ietf:params:xml:ns:xmpp-sasl'/>",
            lambda _: start_of_stream + bind,
            lambda request: result(request, jid),
            result,
        ):
            connection.sendall(reply(connection.recv(4096)))
        received.append(connection.recv(4096))

    with socket.create_server(('127.0.0.1', 0)) as server:
        xmpp_goes_to(server.getsockname()[1])
        thread = threading.Thread(target=lambda: answer(server.accept()[0]), daemon=True)
        thread.start()

        XmppShooter('bot@chat.invalid', 'fake', 'me@chat.invalid').send('new files')

        thread.join(LIMIT_SECONDS)
    assert b'<body>new files</body>' in received[0]


def test_an_xmpp_server_that_is_not_there_is_not_reachable(xmpp_goes_to, monkeypatch):
    # Windows tries a closed port several times, which takes about two seconds.
    monkeypatch.setattr(xmpp_client.Client, 'MAX_SECONDS_FOR_ANSWER', LIMIT_SECONDS)
    with socket.create_server(('127.0.0.1', 0)) as closed_server:
        port = closed_server.getsockname()[1]
    xmpp_goes_to(port)

    with pytest.raises(ConnectionError, match='XMPP server is not reachable'):
        XmppShooter('bot@chat.invalid', 'fake', 'me@chat.invalid').send('text')


def test_an_xmpp_server_that_takes_no_more_data_ends_the_message_without_a_busy_wait():
    tries, broken = [], []

    def is_full(_data):
        tries.append(True)
        raise ssl.SSLWantWriteError

    connection = xmpp_client._Socket(('chat.invalid', 5222), SECONDS_FOR_ANSWER)
    connection._owner = SimpleNamespace(disconnected=lambda: broken.append(True), DEBUG=lambda *_: None)
    connection._send = is_full
    connection._sslObj, reader = socket.socketpair()
    with connection._sslObj, reader:
        connection._sslObj.setblocking(False)
        with contextlib.suppress(BlockingIOError):
            while True:
                connection._sslObj.send(b'x' * 65536)

        connection.send('text')

    assert broken == [True]
    assert len(tries) < 10


def test_a_broken_xmpp_connection_says_that_no_further_message_arrives(stuck_server, xmpp_goes_to, monkeypatch):
    monkeypatch.setattr(xmpp_client.Client, 'MAX_SECONDS_FOR_ANSWER', LIMIT_SECONDS)

    def time_out(_data):
        raise TimeoutError

    xmpp_goes_to(stuck_server(STREAM + b" version='1.0'>" + LOGIN))
    client = xmpp_client.Client(server='chat.invalid', debug=False)
    client.connect()
    client.Connection._send = time_out

    with pytest.raises(ConnectionError, match='connection to the XMPP server broke'):
        client.send('text')


def test_stuck_channels_cost_only_themselves(stuck_server, xmpp_goes_to, workdir, fake_moodle, monkeypatch, caplog):
    messages = []
    monkeypatch.setattr(TelegramService, 'deliver', lambda _self, items: messages.append(' '.join(items)))
    names = add_course_with_two_files(fake_moodle, b'%PDF-1.4 notes\n')
    xmpp_goes_to(stuck_server())
    config, opts = load_configured(
        workdir,
        fake_moodle,
        mail={
            'sender': 'a@example.org',
            'server_host': '127.0.0.1',
            'server_port': str(stuck_server()),
            'target': 'b@example.org',
        },
        xmpp={'sender': 'bot@chat.invalid', 'password': 'fake', 'target': 'me@chat.invalid'},
        telegram={'token': '1:fake', 'chat_id': '42'},
    )
    services = [MailService(config), XmppService(config), TelegramService(config)]

    with caplog.at_level(logging.ERROR):
        assert sync(Session(opts, config), RunControl(), services) == []

    assert 'MailService failed' in caplog.text
    assert 'XmppService failed: The XMPP server did not answer in time' in caplog.text
    [message] = messages
    assert all(name in message for name in names)
