import asyncio
import contextlib
import gzip
import time
from pathlib import Path

import aiohttp
import pytest

from moodle_dl.http_connections import HttpConnections, broke_connection
from tests.conftest import make_opts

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
        async with server.run(), connect(**options) as connections:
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
    async def answer(_server, _connection, _number):
        await asyncio.sleep(0.002)
        return OK

    server = RawServer(answer)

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
        await asyncio.sleep(0.05)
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
            await asyncio.sleep(30)
        return OK

    server = RawServer(answer)

    async def work(connections):
        await fetch(connections, server.url)
        return await fetch(connections, server.url, timeout=aiohttp.ClientTimeout())

    started = time.monotonic()
    assert run_with(server, work) == b'ok'
    assert time.monotonic() - started < 10


def test_a_slow_answer_on_a_new_connection_is_waited_for(monkeypatch):
    monkeypatch.setattr(HttpConnections, 'MAX_SECONDS_FOR_ANSWER', 0.05)

    async def slow_from_the_start(_server, _connection, _number):
        await asyncio.sleep(0.3)
        return OK

    server = RawServer(slow_from_the_start)
    assert run_with(server, lambda connections: fetch(connections, server.url)) == b'ok'
    assert len(server.requests) == 1


def test_the_time_limit_of_a_request_stays():
    async def answer(_server, _connection, number):
        if number > 1:
            await asyncio.sleep(30)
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
        await asyncio.sleep(0.5)
        assert server.open_connections == 0
        await fetch(connections, server.url)

    run_with(server, work)
    assert server.connections == 2


def test_all_connections_are_closed_at_the_end():
    server = RawServer(always_ok)

    async def run():
        async with server.run():
            async with connect() as connections:
                await fetch(connections, server.url)
                assert server.open_connections == 1
            await asyncio.sleep(0.05)
            assert server.open_connections == 0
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


@pytest.mark.parametrize(
    'error, is_broken',
    [
        (aiohttp.ServerDisconnectedError(), True),
        (aiohttp.ClientPayloadError(), True),
        (TimeoutError(), True),
        (ConnectionResetError(), True),
        (ValueError(), False),
    ],
)
def test_errors_that_end_a_connection(error, is_broken):
    assert broke_connection(error) is is_broken


def test_tasks_that_still_use_a_session_are_cancelled_at_the_end():
    async def answer(_server, _connection, _number):
        await asyncio.sleep(30)

    server = RawServer(answer)

    async def run():
        async with server.run():
            async with connect() as connections:
                waiting = asyncio.create_task(fetch(connections, server.url))
                while not server.requests:
                    await asyncio.sleep(0.01)
            assert waiting.cancelled()

    asyncio.run(run())
