import asyncio
import contextlib
import gzip
import socket
import ssl
import threading
import time
from pathlib import Path

import aiohttp
import pytest
from aiohttp.client_proto import ResponseHandler

from moodle_dl.http_connections import HttpConnections
from tests.conftest import make_opts
from tests.waiting import LIMIT_SECONDS, wait_to_be_cancelled, wait_until_async

SELF_SIGNED = Path(__file__).parent.parent / 'fixtures' / 'self_signed_localhost.pem'
HEAD = b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n'
OK = HEAD + b'\r\nok'


class RawServer:
    "Answers each request as answer() decides, and counts the connections."

    def __init__(self, answer):
        self.answer = answer
        self.connections = 0
        self.open_connections = 0
        self.most_open_connections = 0
        self.requests = []
        self._handlers = []

    @contextlib.asynccontextmanager
    async def run(self):
        async with await asyncio.start_server(self._handle, '127.0.0.1', 0) as server:
            self.port = server.sockets[0].getsockname()[1]
            self.url = f'http://127.0.0.1:{self.port}/'
            try:
                yield self
            finally:
                for handler in self._handlers:
                    handler.cancel()

    async def _handle(self, reader, writer):
        self._handlers.append(asyncio.current_task())
        self.connections += 1
        self.open_connections += 1
        self.most_open_connections = max(self.most_open_connections, self.open_connections)
        try:
            number = 0
            while True:
                head = (await reader.readuntil(b'\r\n\r\n')).decode()
                length = next((int(line[15:]) for line in head.split('\r\n') if line.startswith('Content-Length:')), 0)
                self.requests.append(head + (await reader.readexactly(length)).decode())
                number += 1
                answer = await self.answer(self, self.connections, number)
                if answer is None:
                    return
                writer.write(answer)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.open_connections -= 1
            writer.close()


def connect(max_per_host=5) -> HttpConnections:
    return HttpConnections(max_per_host, make_opts(Path.cwd()))


async def fetch(connections, url, method='POST', **options) -> bytes:
    async with connections.open_session() as session, session.request(method, url, **options) as response:
        return await response.read()


async def always_ok(_server, _connection, _number):
    return OK


def run_with(server, work, **options):
    async def run():
        async with asyncio.timeout(1.5 * LIMIT_SECONDS), server.run(), connect(**options) as connections:
            return await work(connections)

    return asyncio.run(run())


def test_requests_one_after_another_share_a_connection():
    server = RawServer(always_ok)

    async def work(connections):
        for method in ('POST', 'GET', 'HEAD', 'POST'):
            await fetch(connections, server.url, method)

    # The answer to HEAD must have no content.
    async def answer(server, _connection, _number):
        return HEAD + b'\r\n' if server.requests[-1].startswith('HEAD') else OK

    server.answer = answer
    run_with(server, work)

    assert len(server.requests) == 4
    assert server.connections == 1


def test_no_more_connections_than_requests_at_the_same_time():
    server = RawServer(always_ok)

    async def work(connections):
        slots = asyncio.Semaphore(4)

        async def fetch_in_slot():
            async with slots:
                await fetch(connections, server.url)

        await asyncio.gather(*(fetch_in_slot() for _ in range(80)))

    run_with(server, work, max_per_host=4)

    assert len(server.requests) == 80
    assert server.connections == 4


@pytest.mark.parametrize('method', ['POST', 'GET'])
def test_a_request_on_connections_that_die_at_that_moment_is_sent_on_a_new_one(method):
    async def answer(_server, _connection, number):
        return OK if number == 1 else None

    server = RawServer(answer)

    async def work(connections):
        await asyncio.gather(*(fetch(connections, server.url) for _ in range(5)))
        return await fetch(connections, server.url, method)

    assert run_with(server, work) == b'ok'
    assert server.connections == 6


def test_a_kept_connection_without_any_answer_is_given_up(monkeypatch):
    monkeypatch.setattr(HttpConnections, 'MAX_SECONDS_FOR_ANSWER', 0.2)

    async def answer(_server, _connection, number):
        if number > 1:
            await wait_to_be_cancelled()
        return OK

    server = RawServer(answer)

    async def work(connections):
        await fetch(connections, server.url)
        return await fetch(connections, server.url, timeout=aiohttp.ClientTimeout())

    assert run_with(server, work) == b'ok'


def test_a_slow_answer_on_a_new_connection_is_waited_for(monkeypatch):
    # On a kept connection, every answer would be too slow.
    monkeypatch.setattr(HttpConnections, 'MAX_SECONDS_FOR_ANSWER', 0)
    server = RawServer(always_ok)
    assert run_with(server, lambda connections: fetch(connections, server.url)) == b'ok'
    assert len(server.requests) == 1


def test_the_time_limit_of_a_request_stays():
    async def answer(_server, _connection, number):
        if number > 1:
            await wait_to_be_cancelled()
        return OK

    server = RawServer(answer)

    async def work(connections):
        await fetch(connections, server.url)
        with pytest.raises(TimeoutError):
            await fetch(connections, server.url, timeout=0.2)

    run_with(server, work)
    assert len(server.requests) == 2


def test_a_server_that_refuses_a_new_connection_is_not_asked_twice():
    async def answer(_server, _connection, _number):
        return None

    server = RawServer(answer)

    async def work(connections):
        with pytest.raises(aiohttp.ServerDisconnectedError):
            await fetch(connections, server.url)

    run_with(server, work)
    assert len(server.requests) == 1


WRONG = b'HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nWRONG'


@pytest.mark.parametrize('method', ['POST', 'GET'])
@pytest.mark.parametrize(
    ('late_bytes', 'is_late'),
    [(WRONG, False), (WRONG, True), (WRONG[:20], True), (b'ok\r\n', True), (b'<p>Warning</p>', True), (b'H', True)],
)
def test_bytes_after_an_answer_never_become_the_next_answer(method, late_bytes, is_late, monkeypatch):
    has_answer, has_late_bytes = asyncio.Event(), asyncio.Event()
    data_received = ResponseHandler.data_received

    def receive(protocol, data):
        data_received(protocol, data)
        if data == late_bytes:
            has_late_bytes.set()

    monkeypatch.setattr(ResponseHandler, 'data_received', receive)

    class TalkativeServer(RawServer):
        async def _handle(self, reader, writer):
            self.connections += 1
            with contextlib.suppress(asyncio.IncompleteReadError, ConnectionError):
                while await reader.readuntil(b'\r\n\r\n'):
                    writer.write(OK if is_late else OK + late_bytes)
                    if is_late:
                        await has_answer.wait()
                        has_answer.clear()
                        writer.write(late_bytes)
            writer.close()

    server = TalkativeServer(None)

    async def work(connections):
        contents = []
        for _ in range(3):
            contents.append(await fetch(connections, server.url, method))
            if is_late:
                has_answer.set()
                await has_late_bytes.wait()
                has_late_bytes.clear()
        return contents

    assert run_with(server, work) == [b'ok'] * 3


class TwiceAnsweringServer(threading.Thread):
    "Sends a second complete answer after each answer, when it is told to."

    def __init__(self):
        super().__init__(daemon=True)
        self._may_send = threading.Event()
        self._has_sent = threading.Event()
        self._listener = socket.create_server(('127.0.0.1', 0))
        self.url = f'http://127.0.0.1:{self._listener.getsockname()[1]}/'
        self.connections = 0

    def run(self):
        with contextlib.suppress(OSError):
            while True:
                connection, _ = self._listener.accept()
                self.connections += 1
                threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection: socket.socket):
        with contextlib.suppress(OSError), connection, connection.makefile('rb') as requests:
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            while requests.readline():
                while requests.readline().strip():
                    pass
                connection.sendall(OK)
                if not self._may_send.wait(LIMIT_SECONDS):
                    return
                self._may_send.clear()
                connection.sendall(WRONG)
                self._has_sent.set()

    def send_second_answer(self) -> None:
        "Afterwards it is in the socket of the client. Blocks its event loop, like a write to the database."
        self._may_send.set()
        assert self._has_sent.wait(LIMIT_SECONDS)
        self._has_sent.clear()
        # Windows does not show what a socket has received, and asyncio must not run here.
        time.sleep(0.01)  # fixed wait: no event tells it

    def close(self):
        self._listener.close()


def test_bytes_that_arrive_while_the_program_is_busy_never_become_the_next_answer():
    server = TwiceAnsweringServer()
    server.start()

    async def run():
        contents = []
        async with connect() as connections:
            for _ in range(30):
                contents.append(await fetch(connections, server.url, 'GET'))
                server.send_second_answer()
        return contents

    try:
        assert asyncio.run(run()) == [b'ok'] * 30
        assert server.connections <= 30
    finally:
        server.close()


def answer_tls_handshake_with_more(connection: socket.socket, context: ssl.SSLContext, more: bytes) -> None:
    "The bytes arrive together with the last part of the handshake."
    received, to_send = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = context.wrap_bio(received, to_send, server_side=True)
    while True:
        try:
            tls.do_handshake()
            break
        except ssl.SSLWantReadError:
            connection.sendall(to_send.read())
            received.write(connection.recv(65536))
    tls.write(more)
    connection.sendall(to_send.read())


@pytest.mark.parametrize('version', [ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3])
@pytest.mark.parametrize('more', [b'HTTP/1.1 503 Busy\r\nContent-Length: 0\r\n\r\n', b'220 hello\r\n'])
def test_a_server_that_talks_first_is_not_connected_without_end(version, more):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(SELF_SIGNED)
    context.minimum_version = context.maximum_version = version
    listener = socket.create_server(('127.0.0.1', 0))
    accepted = []

    def serve():
        with contextlib.suppress(OSError):
            while True:
                connection, _ = listener.accept()
                accepted.append(connection)
                with contextlib.suppress(OSError):
                    answer_tls_handshake_with_more(connection, context, more)

    async def run():
        opts = make_opts(Path.cwd(), '--skip-cert-verify')
        async with HttpConnections(5, opts) as connections:
            with contextlib.suppress(aiohttp.ClientError, TimeoutError):
                url = f'https://127.0.0.1:{listener.getsockname()[1]}/'
                await fetch(connections, url, 'GET', timeout=LIMIT_SECONDS)

    threading.Thread(target=serve, daemon=True).start()
    try:
        asyncio.run(run())
    finally:
        listener.close()
        for connection in accepted:
            connection.close()

    # aiohttp itself tries a GET twice.
    assert 1 <= len(accepted) <= 2


@pytest.mark.parametrize('method', ['POST', 'GET'])
def test_bytes_that_arrive_together_with_the_next_answer_cost_no_request(method):
    async def answer(_server, _connection, number):
        return OK if number == 1 else b'<p>Warning</p>' + OK

    server = RawServer(answer)

    async def work(connections):
        return [await fetch(connections, server.url, method) for _ in range(3)]

    assert run_with(server, work) == [b'ok'] * 3


def test_a_session_uses_no_kept_connection_after_one_broke():
    asked = []

    async def answer(_server, connection, number):
        asked.append(connection)
        return OK if number == 1 and connection != 3 else None

    server = RawServer(answer)

    async def work(connections):
        await asyncio.gather(*(fetch(connections, server.url) for _ in range(2)))
        async with connections.open_session() as session:
            with pytest.raises(aiohttp.ServerDisconnectedError):
                async with session.request('POST', server.url):
                    pass
            async with session.request('POST', server.url) as response:
                return await response.read()

    assert run_with(server, work) == b'ok'
    assert asked[2] in (1, 2)
    assert asked[3:] == [3, 4]


def test_a_task_can_not_open_a_second_session():
    async def work(connections):
        async with connections.open_session():
            with pytest.raises(RuntimeError, match='already'):
                async with connections.open_session():
                    pass

    run_with(RawServer(always_ok), work)


def test_an_answer_that_nobody_read_to_its_end_does_not_reach_the_next_request():
    size = 3_000_000

    async def answer(_server, _connection, number):
        if number == 1 and len(server.requests) == 1:
            return b'HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n' % size + b'x' * size
        return OK

    server = RawServer(answer)

    async def work(connections):
        async with connections.open_session() as session, session.request('GET', server.url) as response:
            await response.content.read(10)
        return await fetch(connections, server.url)

    assert run_with(server, work) == b'ok'


@pytest.mark.parametrize(
    'answer_of_server',
    [
        b'HTTP/1.0 200 OK\r\nContent-Length: 2\r\n\r\nok',
        b'HTTP/1.0 200 OK\r\n\r\nok',
        HEAD + b'Connection: close\r\n\r\nok',
    ],
)
def test_servers_that_keep_no_connection(answer_of_server):
    class ClosingServer(RawServer):
        async def _handle(self, reader, writer):
            self.connections += 1
            await reader.readuntil(b'\r\n\r\n')
            writer.write(answer_of_server)
            writer.close()

    server = ClosingServer(None)

    async def work(connections):
        return [await fetch(connections, server.url) for _ in range(3)]

    assert run_with(server, work) == [b'ok'] * 3
    assert server.connections == 3


def test_cookies_of_a_session_do_not_reach_another_one():
    async def answer(_server, _connection, _number):
        return HEAD + b'Set-Cookie: MoodleSession=secret; Path=/\r\n\r\nok'

    server = RawServer(answer)

    async def work(connections):
        # The standard jar of aiohttp takes no cookies from IP addresses.
        jar = aiohttp.CookieJar(unsafe=True)
        async with connections.open_session(jar) as session:
            for _ in range(2):
                async with session.request('GET', server.url) as response:
                    await response.read()
        async with connections.open_session(aiohttp.CookieJar(unsafe=True)) as session:
            async with session.request('GET', server.url) as response:
                await response.read()

    run_with(server, work)

    assert ['secret' in request for request in server.requests] == [False, True, False]
    assert server.connections == 1


def test_compressed_answers():
    content = gzip.compress(b'long text ' * 1000)

    async def answer(_server, _connection, _number):
        return b'HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: %d\r\n\r\n' % len(content) + content

    server = RawServer(answer)

    async def work(connections):
        return [await fetch(connections, server.url) for _ in range(2)]

    assert run_with(server, work) == [b'long text ' * 1000] * 2
    assert server.connections == 1


def test_an_unused_connection_is_closed_soon(monkeypatch):
    monkeypatch.setattr(HttpConnections, 'MAX_UNUSED_SECONDS', 0.1)
    server = RawServer(always_ok)

    async def work(connections):
        await fetch(connections, server.url)
        await wait_until_async(lambda: server.open_connections == 0)
        await fetch(connections, server.url)

    run_with(server, work)
    assert server.connections == 2


def test_all_connections_are_closed_at_the_end(monkeypatch):
    # Otherwise the connection would be closed soon anyway.
    monkeypatch.setattr(HttpConnections, 'MAX_UNUSED_SECONDS', 10 * LIMIT_SECONDS)
    server = RawServer(always_ok)

    async def run():
        async with server.run():
            async with connect() as connections:
                await fetch(connections, server.url)
                assert server.open_connections == 1
            await wait_until_async(lambda: server.open_connections == 0)
            with pytest.raises(aiohttp.ClientConnectionError):
                await fetch(connections, server.url)
            # A second run, for example another scan, opens them again.
            async with connections:
                await fetch(connections, server.url)

    asyncio.run(run())
    assert server.connections == 2


def test_connections_need_at_least_one_slot():
    with pytest.raises(ValueError, match='max_per_host'):
        connect(max_per_host=0)


def test_a_task_that_already_cleans_up_is_not_cancelled_again():
    server = RawServer(always_ok)
    cleaned_up = []

    async def run():
        async with server.run():
            async with connect() as connections:
                started, cleans_up, may_finish = asyncio.Event(), asyncio.Event(), asyncio.Event()

                async def work():
                    async with connections.open_session():
                        try:
                            started.set()
                            await wait_to_be_cancelled()
                        finally:
                            cleans_up.set()
                            await may_finish.wait()
                            cleaned_up.append(True)

                task = asyncio.create_task(work())
                await started.wait()
                task.cancel()
                await cleans_up.wait()
                may_finish.set()
            assert cleaned_up == [True]

    asyncio.run(run())


def test_tasks_that_still_use_a_session_are_cancelled_at_the_end():
    async def answer(_server, _connection, _number):
        await wait_to_be_cancelled()

    server = RawServer(answer)

    async def run():
        async with server.run():
            async with connect() as connections:
                waiting = asyncio.create_task(fetch(connections, server.url))
                await wait_until_async(lambda: server.requests)
            assert waiting.cancelled()

    asyncio.run(run())
