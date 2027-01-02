"""A Sentry that remembers what it gets."""

import gzip
import json
from types import SimpleNamespace

import brotli
import sentry_sdk
from pytest_httpserver import HTTPServer
from werkzeug import Response

from moodle_dl.main import connect_sentry


class FakeSentry:
    def __init__(self, server: HTTPServer):
        self._dsn = server.url_for('/1').replace('http://', 'http://publickey@')
        self._bodies = []
        server.expect_request('/api/1/envelope/').respond_with_handler(self._record)

    def _record(self, request):
        decompress = {'gzip': gzip.decompress, 'br': brotli.decompress}.get(
            request.headers.get('Content-Encoding'), bytes
        )
        self._bodies.append(decompress(request.get_data()))
        return Response('{}')

    def connect(self, dsn=None):
        options = {'sentry_dsn': dsn or self._dsn}
        config = SimpleNamespace(get_property=options.get, get_property_or=options.get)
        assert connect_sentry(config)

    def events(self):
        sentry_sdk.flush(timeout=10)
        lines = b'\n'.join(self._bodies).decode().splitlines()
        return [entry for entry in map(json.loads, filter(None, lines)) if 'event_id' in entry and 'platform' in entry]

    def close(self):
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)
