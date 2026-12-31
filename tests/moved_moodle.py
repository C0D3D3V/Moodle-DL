"One server that answers for many names, so that a Moodle can lead to another one."

import json
import re
import socket
import ssl
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import aiohttp
import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Request, Response
from werkzeug.utils import redirect

from moodle_dl.types import MoodleURL
from tests.fake_moodle import FakeMoodle
from tests.fake_web_login import PUBLIC_CONFIG

CERTIFICATE = Path(__file__).parent / 'fixtures' / 'self_signed_localhost.pem'


def parse(address: str) -> MoodleURL:
    scheme, _, domain = address.rstrip('/').partition('://')
    return MoodleURL(scheme == 'http', domain, '/')


class Website:
    "No Moodle. It gives its files to everybody."

    def __init__(self, **files: tuple[bytes, str]) -> None:
        "@param files: By their name without a folder. The content and its type"
        self.files = files

    def handle(self, request: Request) -> Response:
        content, content_type = self.files.get(request.path.lstrip('/'), (b'', 'text/plain'))
        return Response(content, content_type=content_type)


class Names:
    "Every name that ends with `.example`, at one port for http and one for https"

    def __init__(self, http: HTTPServer, https: HTTPServer):
        self._ports = {'http_port': http.port, 'https_port': https.port}
        self.site_of: dict[str, FakeMoodle | Website] = {}
        self.target_of: dict[str, str] = {}
        self.status = 308
        # Which requests for a file or a page lead elsewhere too, by their path
        self.is_led: Callable[[str], bool] = lambda _path: True
        # What a server tells everybody about its Moodle, by its address
        self.public_config_of: dict[str, dict | Response | Callable[[], Response]] = {}
        # Whether the servers without such an answer tell what a running Moodle does
        self.are_running = True
        # The address of the server, and everything that arrived there
        self.received: list[tuple[str, str]] = []

    def address(self, template: str) -> str:
        return template.format(**self._ports)

    def add_moodle(self, address: str) -> FakeMoodle:
        self.site_of[address] = FakeMoodle(base_url=f'{address}/')
        return self.site_of[address]

    def let_run(self, *sites: FakeMoodle) -> None:
        "Each of them tells everybody that it is a Moodle of its own."
        self.public_config_of |= {site.base_url.rstrip('/'): {'wwwroot': site.base_url.rstrip('/')} for site in sites}

    def handle(self, request: Request) -> Response:
        here = f'{request.scheme}://{request.host}'
        self.received.append((here, f'{request.full_path}\n{request.headers}\n{request.get_data(as_text=True)}'))
        if here in self.target_of and self.is_led(request.path):
            return redirect(self.target_of[here] + request.full_path.rstrip('?'), self.status)
        if request.path == PUBLIC_CONFIG and (here in self.public_config_of or not self.are_running):
            return self._describe(self.public_config_of.get(here, Response('Broken', status=502)))
        return self.site_of[here].handle(request)

    @staticmethod
    def _describe(answer: dict | Response | Callable[[], Response]) -> Response:
        if isinstance(answer, dict):
            is_error = 'errorcode' in answer
            return Response(json.dumps(answer if is_error else [{'error': False, 'data': answer}]))
        return answer if isinstance(answer, Response) else answer()

    def received_at(self, address: str) -> list[str]:
        return [text for here, text in self.received if here == address]


class RawRedirect:
    "A server that sends its address byte by byte, because werkzeug repairs strange ones. It answers every request."

    def __init__(self, has_encryption: bool = False) -> None:
        self._context = _server_context() if has_encryption else None
        self._socket = socket.create_server(('127.0.0.1', 0))
        self.port = self._socket.getsockname()[1]
        self.location = b''
        self.name_of_header = 'Location'
        self.status = 308
        self.received: list[bytes] = []
        # Also of a client that wants encryption where there is none, and the other way round
        self.connections = 0
        self._is_closed = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            connection, _ = self._socket.accept()
            with connection:
                if self._is_closed:
                    return
                self.connections += 1
                connection.settimeout(5)
                try:
                    if self._context is None:
                        self._answer(connection)
                    else:
                        with self._context.wrap_socket(connection, server_side=True) as encrypted:
                            self._answer(encrypted)
                except OSError:
                    continue

    def _answer(self, connection: socket.socket) -> None:
        self.received.append(self._read(connection))
        is_first = len(self.received) == 1
        connection.sendall(self._redirect() if is_first else b'HTTP/1.1 404 X\r\nContent-Length: 0\r\n\r\n')

    @staticmethod
    def _read(connection: socket.socket) -> bytes:
        data = b''
        while b'\r\n\r\n' not in data:
            part = connection.recv(65536)
            if not part:
                return data
            data += part
        length = re.search(rb'(?i)content-length: (\d+)', data)
        while length and len(data.partition(b'\r\n\r\n')[2]) < int(length[1]):
            data += connection.recv(65536)
        return data

    def _redirect(self) -> bytes:
        head = f'HTTP/1.1 {self.status} X\r\nContent-Length: 0\r\nConnection: close\r\n{self.name_of_header}: '
        return head.encode() + self.location + b'\r\n\r\n'

    def close(self) -> None:
        self._is_closed = True
        # Wakes the thread up on every system, unlike shutdown().
        socket.create_connection(('127.0.0.1', self.port), 5).close()
        self._thread.join(5)
        self._socket.close()


def _server_context() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(CERTIFICATE)
    return context


@contextmanager
def many_names(monkeypatch: pytest.MonkeyPatch) -> Iterator[Names]:
    resolve = socket.getaddrinfo

    def resolve_example(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        return resolve('127.0.0.1' if name and name.endswith('.example') else host, *args, **kwargs)

    monkeypatch.setattr(socket, 'getaddrinfo', resolve_example)
    # The other resolver of aiohttp does not ask the function above.
    monkeypatch.setattr(aiohttp, 'AsyncResolver', aiohttp.ThreadedResolver)
    with (
        HTTPServer(host='127.0.0.1', port=0) as http,
        HTTPServer(host='127.0.0.1', port=0, ssl_context=_server_context()) as https,
    ):
        names = Names(http, https)
        for server in (http, https):
            server.expect_request(re.compile('.*')).respond_with_handler(names.handle)
        yield names
