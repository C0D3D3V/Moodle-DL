import asyncio
import contextlib
import logging
import sys
from collections.abc import AsyncIterator, Sequence

import aiohttp

from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import SslHelper


class HttpConnections:
    """
    The connections of one run. They stay open after a request, so that the next one needs no new handshake.
    Open it with `async with` in the event loop of the run. At the end, tasks that still use a session are cancelled,
    for example because another one failed, and all connections are closed.
    """

    # The default of Apache is 5, and on many servers an open connection occupies a whole process.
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
        self._open_connectors = contextlib.AsyncExitStack()
        self._tasks_with_session: set[asyncio.Task] = set()

    async def __aenter__(self) -> 'HttpConnections':
        if self._kept is not None:
            raise RuntimeError('The connections are already open')
        resolver = aiohttp.ThreadedResolver() if sys.platform == 'win32' else aiohttp.AsyncResolver()
        self._open_connectors.push_async_callback(resolver.close)
        ssl_context = SslHelper.get_ssl_context(
            self._opts.skip_cert_verify, self._opts.allow_insecure_ssl, self._opts.use_all_ciphers
        )
        options = {'resolver': resolver, 'ssl': ssl_context, 'limit': 0, 'limit_per_host': self._max_per_host}
        self._kept = await self._open_connectors.enter_async_context(
            aiohttp.TCPConnector(keepalive_timeout=self.MAX_UNUSED_SECONDS, **options)
        )
        self._new = await self._open_connectors.enter_async_context(aiohttp.TCPConnector(force_close=True, **options))
        return self

    async def __aexit__(self, *_exc_info) -> None:
        self._kept = self._new = None
        try:
            if unfinished := self._tasks_with_session - {asyncio.current_task()}:
                for task in unfinished:
                    task.cancel()
                await asyncio.wait(unfinished)
        finally:
            await self._open_connectors.aclose()

    @contextlib.asynccontextmanager
    async def open_session(
        self, cookie_jar: aiohttp.CookieJar | None = None, trace_configs: Sequence[aiohttp.TraceConfig] = ()
    ) -> AsyncIterator['HttpSession']:
        """
        Sessions share only connections. Each has its own cookies, so those that a server sets, or that the user has,
        do not reach the requests of another session. A task can have one open session.
        """
        if self._kept is None:
            raise aiohttp.ClientConnectionError('The connections of this run are not open')
        jar = cookie_jar if cookie_jar is not None else aiohttp.CookieJar()
        task = asyncio.current_task()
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

    @contextlib.asynccontextmanager
    async def request(
        self, method: str, url: str, *, on_new_connection: bool = False, **options
    ) -> AsyncIterator[aiohttp.ClientResponse]:
        """
        Like ClientSession.request() of aiohttp. A request that fails because its kept connection was dead is sent
        again, so it must only read.
        @param on_new_connection: For another try after broke_connection(), because all kept ones can be dead
        """
        response = None if on_new_connection else await self._send_on_kept_connection(method, url, options)
        if response is None:
            response = await self._send(self._new, self._trace_configs, method, url, options)
        async with response:
            yield response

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
                return await self._send(self._kept, trace_configs, method, url, options)
        except (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError, TimeoutError) as err:
            is_dead = attempt.answer_limit.expired() or not isinstance(err, TimeoutError)
            if not attempt.uses_kept_connection or not is_dead:
                raise
            logging.debug('A kept connection was dead (%s), using a new one', type(err).__name__)
            return None


def broke_connection(error: Exception) -> bool:
    "Whether the request ended without a complete answer. Its connection is closed then."
    return isinstance(error, (aiohttp.ClientError, OSError))


class _Attempt:
    "After a redirect, it describes the connection of the last request."

    uses_kept_connection = False
    answer_limit: asyncio.Timeout

    def watch(self, max_seconds_for_answer: float) -> aiohttp.TraceConfig:
        async def use_kept_connection(*_) -> None:
            self.uses_kept_connection = True
            self.answer_limit.reschedule(asyncio.get_running_loop().time() + max_seconds_for_answer)

        async def open_new_connection(*_) -> None:
            self.uses_kept_connection = False
            self.answer_limit.reschedule(None)

        trace_config = aiohttp.TraceConfig()
        trace_config.on_connection_reuseconn.append(use_kept_connection)
        trace_config.on_connection_create_start.append(open_new_connection)
        return trace_config
