"""The client of the library with an end of the wait, because the library itself waits for a server without a limit."""

import contextlib
import select
import socket
import ssl
import time
from collections.abc import Iterator

import xmpp
from xmpp.transports import TCPsocket


class ServerTimeoutError(ConnectionError):
    def __init__(self):
        super().__init__('The XMPP server did not answer in time')


class NotReachableError(ConnectionError):
    def __init__(self):
        super().__init__('XMPP server is not reachable')


# The library looks at this name.
class Client(xmpp.Client):
    # For the connection, for the start of the conversation and for the login
    MAX_SECONDS_FOR_ANSWER = 60

    def connect(self) -> None:
        "@raise ConnectionError: The server can not be reached, or does not answer in time"
        with self._limited_wait():
            if not super().connect(transport=_Socket((self.Server, self.Port), self.MAX_SECONDS_FOR_ANSWER)):
                raise NotReachableError

    def auth(self, user: str, password: str, resource: str):
        with self._limited_wait():
            return super().auth(user, password, resource)

    def DisconnectHandler(self):
        "Of the library, which raises an error that does not say that the connection is the reason."
        raise ConnectionError('The connection to the XMPP server broke')

    @contextlib.contextmanager
    def _limited_wait(self) -> Iterator[None]:
        self._end_of_wait = time.monotonic() + self.MAX_SECONDS_FOR_ANSWER
        try:
            yield
        except TimeoutError as error:
            raise ServerTimeoutError from error

    @property
    def Process(self):
        """
        Looks for new data for a second at most. Everything in the library that waits calls it again and again, so an
        answer that arrives in small pieces has the same limit. The library stores its method in the __dict__.
        """
        if time.monotonic() >= self._end_of_wait:
            raise TimeoutError
        return self.__dict__['Process']


class _Socket(TCPsocket):
    # The library looks for them only in the class itself.
    plugin = TCPsocket.plugin
    plugout = TCPsocket.plugout

    def __init__(self, server: tuple[str, int], max_seconds: float):
        super().__init__(server)
        self._max_seconds = max_seconds
        self._end_of_sending = 0.0

    def connect(self, server: tuple[str, int]) -> str:
        try:
            # The limit stays for the encryption and for sending.
            self._sock = socket.create_connection(server, self._max_seconds)
        except TimeoutError:
            raise
        except OSError as error:
            raise NotReachableError from error
        self._send, self._recv = self._sock.sendall, self._sock.recv
        return 'ok'

    def send(self, raw_data, retry_timeout=1):
        self._end_of_sending = time.monotonic() + self._max_seconds
        super().send(raw_data, retry_timeout)

    def check_pending(self, ex, direction, action):
        "With encryption, the library tries to send again without a break until this is false."
        if direction == 'sending':
            seconds_left = self._end_of_sending - time.monotonic()
            if seconds_left <= 0:
                return False
            if isinstance(ex, ssl.SSLWantWriteError):
                select.select([], [self._sslObj], [], seconds_left)
        return super().check_pending(ex, direction, action)
