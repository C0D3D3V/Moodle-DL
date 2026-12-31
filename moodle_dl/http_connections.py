import asyncio
import contextlib
import logging
import sys
import weakref
from collections.abc import AsyncIterator, Awaitable, Sequence

import aiohttp
from aiohttp.http_exceptions import HttpProcessingError

from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import SslHelper


class HttpConnections:
    """
    The connections of one run. They stay open after a request, so that the next one needs no new handshake.
    Open it with `async with` in the event loop of the run. At the end, tasks that still use a session are cancelled,
    for example because another one failed, and all connections are closed.
    """

    # Afterwards a connection is not used again, because many servers close an unused one after 5 seconds. aiohttp
    # closes it after twice this time at the latest.
    MAX_UNUSED_SECONDS = 4
    # A connection can be dead without notice, for example after the computer slept. Then nothing ever arrives.
    MAX_SECONDS_FOR_ANSWER = 60

    def __init__(self, max_per_host: int, opts: MoodleDlOpts):
        "@param max_per_host: At least the number of requests that run at the same time. Further ones wait"
        if max_per_host < 1:
            raise ValueError(f'max_per_host must be at least 1, not {max_per_host}')
        self._max_per_host = max_per_host
        self._opts = opts
        self._kept: aiohttp.TCPConnector | None = None
        self._new: aiohttp.TCPConnector | None = None
        # Belongs to one event loop, so each opening creates it anew.
        self.request_slots: asyncio.Semaphore | None = None
        self._open_connectors = contextlib.AsyncExitStack()
        self._tasks_with_session: set[asyncio.Task] = set()

    async def __aenter__(self) -> 'HttpConnections':
        if self._kept is not None:
            raise RuntimeError('The connections are already open')
        self.request_slots = asyncio.Semaphore(self._max_per_host)
        resolver = aiohttp.ThreadedResolver() if sys.platform == 'win32' else aiohttp.AsyncResolver()
        self._open_connectors.push_async_callback(resolver.close)
        ssl_context = SslHelper.get_ssl_context(
            self._opts.skip_cert_verify, self._opts.allow_insecure_ssl, self._opts.use_all_ciphers
        )
        options = {'resolver': resolver, 'ssl': ssl_context, 'limit': 0, 'limit_per_host': self._max_per_host}
        self._kept = await self._open_connectors.enter_async_context(
            _KeepingConnector(keepalive_timeout=self.MAX_UNUSED_SECONDS, **options)
        )
        self._new = await self._open_connectors.enter_async_context(aiohttp.TCPConnector(force_close=True, **options))
        return self

    async def __aexit__(self, *_exc_info) -> None:
        self._kept = self._new = None
        try:
            await cancel_and_wait(self._tasks_with_session - {asyncio.current_task()})
        finally:
            await self._open_connectors.aclose()

    @contextlib.asynccontextmanager
    async def open_session(
        self, cookie_jar: aiohttp.CookieJar | None = None, trace_configs: Sequence[aiohttp.TraceConfig] = ()
    ) -> AsyncIterator['HttpSession']:
        """
        Sessions share only connections. Each has its own cookies, so those that a server sets, or that the user has,
        do not reach the requests of another session. A task can have one open session, for one call or one file.
        """
        if self._kept is None:
            raise aiohttp.ClientConnectionError('The connections of this run are not open')
        jar = cookie_jar if cookie_jar is not None else aiohttp.CookieJar()
        task = asyncio.current_task()
        if task in self._tasks_with_session:
            raise RuntimeError('This task already has an open session')
        self._tasks_with_session.add(task)
        try:
            yield HttpSession(self._kept, self._new, self.MAX_SECONDS_FOR_ANSWER, jar, trace_configs)
        finally:
            self._tasks_with_session.discard(task)


class HttpSession:
    "Created by HttpConnections.open_session()"

    def __init__(
        self,
        kept: aiohttp.TCPConnector,
        new: aiohttp.TCPConnector,
        max_seconds_for_answer: float,
        cookie_jar: aiohttp.CookieJar,
        trace_configs: Sequence[aiohttp.TraceConfig],
    ):
        self._kept = kept
        self._new = new
        self._max_seconds_for_answer = max_seconds_for_answer
        self._cookie_jar = cookie_jar
        self._trace_configs = trace_configs
        # After a broken connection, all kept ones can be dead.
        self.needs_new_connection = False
        # By the last request, or by any of its redirects
        self.used_kept_connection = False

    @contextlib.asynccontextmanager
    async def request(
        self, method: str, url: str, *, on_new_connection: bool = False, **options
    ) -> AsyncIterator[aiohttp.ClientResponse]:
        """
        Like ClientSession.request() of aiohttp. A request whose kept connection was dead is sent again, and aiohttp
        itself repeats a GET, so it can arrive up to four times and must only read. After a broken connection, all later
        requests of the session use new ones, because all kept ones can be dead.
        @param on_new_connection: Also close the connection afterwards
        """
        try:
            response = None
            if not (on_new_connection or self.needs_new_connection):
                response = await self._send_on_kept_connection(method, url, options)
            if response is None:
                self.used_kept_connection = False
                response = await self._send(self._new, self._trace_configs, method, url, options)
            async with response:
                yield response
        except (aiohttp.ClientError, OSError) as err:
            # A bad status is a complete answer, so its connection can still be in use.
            if not isinstance(err, aiohttp.ClientResponseError):
                self.needs_new_connection = True
            raise

    async def _send(
        self,
        connector: aiohttp.TCPConnector,
        trace_configs: Sequence[aiohttp.TraceConfig],
        method: str,
        url: str,
        options: dict,
    ) -> aiohttp.ClientResponse:
        # Closing it leaves all connections open, also the one of the answer. It is not created earlier, because
        # thousands of calls can wait for their turn, and it needs several kilobytes.
        async with aiohttp.ClientSession(
            connector=connector, connector_owner=False, cookie_jar=self._cookie_jar, trace_configs=list(trace_configs)
        ) as session:
            return await session.request(method, url, **options)

    async def _send_on_kept_connection(self, method: str, url: str, options: dict) -> aiohttp.ClientResponse | None:
        "@return: None if the kept connection was dead. Without a kept connection, a new one is opened and kept."
        attempt = _Attempt()
        trace_configs = [attempt.watch(self._max_seconds_for_answer), *self._trace_configs]
        try:
            async with asyncio.timeout(None) as attempt.answer_limit:
                response = await self._send(self._kept, trace_configs, method, url, options)
        except (aiohttp.ClientError, TimeoutError) as err:
            if not attempt.uses_kept_connection or not attempt.failed_because_of_connection(err):
                raise
            logging.debug('A kept connection was not usable (%s), using a new one', type(err).__name__)
            return None
        self.used_kept_connection = attempt.used_any_kept_connection
        return response


async def cancel_and_wait(tasks: set[asyncio.Task]) -> None:
    for task in tasks:
        # A second cancel would interrupt the cleanup of the task.
        if not task.cancelling():
            task.cancel()
    if tasks:
        await asyncio.wait(tasks)


async def gather_or_cancel(*work: Awaitable) -> list:
    "Like asyncio.gather(), but after the first error the others are cancelled, so that they send no more requests."
    tasks = [asyncio.ensure_future(part) for part in work]
    try:
        return await asyncio.gather(*tasks)
    finally:
        await cancel_and_wait({task for task in tasks if not task.done()})


class _KeepingConnector(aiohttp.TCPConnector):
    """
    aiohttp does not look whether something arrived on an unused connection, and the next request would take it for its
    own answer. Such a connection is closed here.
    """

    def __init__(self, **options):
        super().__init__(**options)
        self._used: weakref.WeakSet[aiohttp.client_proto.ResponseHandler] = weakref.WeakSet()

    async def connect(self, *args, **kwargs) -> aiohttp.connector.Connection:
        while True:
            connection = await super().connect(*args, **kwargs)
            if connection.protocol not in self._used:
                # Never close a new one here: a server that talks first would be asked for the next one without end.
                self._used.add(connection.protocol)
                return connection
            try:
                # What arrived while the program was busy is still in the socket. asyncio needs one round to see it and
                # one to read it. The third is a reserve.
                for _ in range(3):
                    await asyncio.sleep(0)
            except BaseException:
                connection.close()
                raise
            if not connection.protocol.should_close:
                return connection
            connection.close()


class _Attempt:
    # The connection of the last request after redirects
    uses_kept_connection = False
    used_any_kept_connection = False
    answer_limit: asyncio.Timeout

    def failed_because_of_connection(self, error: Exception) -> bool:
        if isinstance(error, aiohttp.ClientResponseError):
            # Not a bad status, but something that is no HTTP, like the rest of an earlier answer.
            return isinstance(error.__cause__, HttpProcessingError)
        if isinstance(error, TimeoutError):
            return self.answer_limit.expired()
        return isinstance(error, (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError))

    def watch(self, max_seconds_for_answer: float) -> aiohttp.TraceConfig:
        async def use_kept_connection(*_) -> None:
            self.uses_kept_connection = self.used_any_kept_connection = True
            self.answer_limit.reschedule(asyncio.get_running_loop().time() + max_seconds_for_answer)

        async def open_new_connection(*_) -> None:
            self.uses_kept_connection = False
            self.answer_limit.reschedule(None)

        trace_config = aiohttp.TraceConfig()
        trace_config.on_connection_reuseconn.append(use_kept_connection)
        trace_config.on_connection_create_start.append(open_new_connection)
        return trace_config
