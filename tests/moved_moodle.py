"One server that answers for many names, so that a Moodle can lead to another one."

import re
import socket
import ssl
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

CERTIFICATE = Path(__file__).parent / 'fixtures' / 'self_signed_localhost.pem'


def parse(address: str) -> MoodleURL:
    scheme, _, domain = address.rstrip('/').partition('://')
    return MoodleURL(scheme == 'http', domain, '/')


class Names:
    "Every name that ends with `.example`, at one port for http and one for https"

    def __init__(self, http: HTTPServer, https: HTTPServer):
        self._ports = {'http_port': http.port, 'https_port': https.port}
        self.site_of: dict[str, FakeMoodle] = {}
        self.target_of: dict[str, str] = {}
        self.status = 308
        # Which requests for a file or a page lead elsewhere too, by their path
        self.is_led: Callable[[str], bool] = lambda _path: True
        # The address of the server, and everything that arrived there
        self.received: list[tuple[str, str]] = []

    def address(self, template: str) -> str:
        return template.format(**self._ports)

    def add_moodle(self, address: str) -> FakeMoodle:
        self.site_of[address] = FakeMoodle(base_url=f'{address}/')
        return self.site_of[address]

    def handle(self, request: Request) -> Response:
        here = f'{request.scheme}://{request.host}'
        self.received.append((here, f'{request.full_path}\n{request.headers}\n{request.get_data(as_text=True)}'))
        if here in self.target_of and self.is_led(request.path):
            return redirect(self.target_of[here] + request.full_path.rstrip('?'), self.status)
        return self.site_of[here].handle(request)

    def received_at(self, address: str) -> list[str]:
        return [text for here, text in self.received if here == address]


@contextmanager
def many_names(monkeypatch: pytest.MonkeyPatch) -> Iterator[Names]:
    resolve = socket.getaddrinfo

    def resolve_example(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        return resolve('127.0.0.1' if name and name.endswith('.example') else host, *args, **kwargs)

    monkeypatch.setattr(socket, 'getaddrinfo', resolve_example)
    # The other resolver of aiohttp does not ask the function above.
    monkeypatch.setattr(aiohttp, 'AsyncResolver', aiohttp.ThreadedResolver)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(CERTIFICATE)
    with (
        HTTPServer(host='127.0.0.1', port=0) as http,
        HTTPServer(host='127.0.0.1', port=0, ssl_context=context) as https,
    ):
        names = Names(http, https)
        for server in (http, https):
            server.expect_request(re.compile('.*')).respond_with_handler(names.handle)
        yield names
