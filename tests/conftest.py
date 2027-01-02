import asyncio
import contextlib
import json
import re
import sqlite3
import ssl
import subprocess
import sys
import time
from pathlib import Path

import pytest
import pytest_httpserver.httpserver
from pytest_httpserver import HTTPServer
from werkzeug import Request, Response
from werkzeug.serving import make_server

from moodle_dl import censoring
from moodle_dl.config import ConfigHelper
from moodle_dl.core.sync import find_changes
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.main import get_parser, post_process_opts
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestHelper
from moodle_dl.types import File, MoodleDlOpts
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN, FakeMoodle
from tests.fake_sentry import FakeSentry
from tests.keep_alive import KeepAliveRequestHandler
from tests.known_config_keys import unknown_keys, watch_config_keys


def _serve_until_stopped(server: HTTPServer) -> None:
    server.server.serve_forever(poll_interval=0.001)


# A server needs this interval to stop, by default half a second, and almost every test starts one of its own.
HTTPServer.thread_target = _serve_until_stopped


def _make_server_that_keeps_connections(*args, **kwargs):
    # Without threads, one open connection would block all others.
    return make_server(*args, **(kwargs | {'threaded': True, 'request_handler': KeepAliveRequestHandler}))


pytest_httpserver.httpserver.make_server = _make_server_that_keeps_connections

_connect_to_database = sqlite3.connect


def _connect_without_waiting_for_the_disk(*args, **kwargs) -> sqlite3.Connection:
    connection = _connect_to_database(*args, **kwargs)
    # A damaged or locked database fails in the code under test, not here. A lock is waited for twice.
    with contextlib.suppress(sqlite3.Error):
        connection.execute('PRAGMA synchronous = OFF')
    return connection


# Waiting only protects from a power failure. On Windows the tests would spend most of their time on it.
sqlite3.connect = _connect_without_waiting_for_the_disk

watch_config_keys()


@pytest.fixture(autouse=True)
def unknown_config_keys():
    "The keys that the program used and config_schema.py lacks. A test that expects some clears the list."
    unknown_keys.clear()
    yield unknown_keys
    assert sorted(set(unknown_keys)) == [], 'These keys are missing in config_schema.py'


@pytest.fixture(autouse=True)
def no_secrets_of_other_tests():
    "A token like new-token would also be censored in the texts that a later test expects."
    censoring._secrets.clear()
    yield
    censoring._secrets.clear()


@pytest.fixture(scope='session')
def httpserver_listen_address():
    # Windows tries ::1 first for localhost, which costs requests and urllib about two seconds per connection.
    return '127.0.0.1', 0


@pytest.fixture
def httpserver(httpserver_listen_address):
    """
    Each test has its own. The one of the plugin is shared by all tests, so a request that the code under test left open
    would reach the site of the next test.
    """
    with HTTPServer(*httpserver_listen_address) as server:
        yield server


@pytest.fixture
def fake_moodle(httpserver) -> FakeMoodle:
    site = FakeMoodle(base_url=httpserver.url_for('/'))
    httpserver.expect_request(re.compile('.*')).respond_with_handler(site.handle)
    return site


@pytest.fixture
def https_moodle():
    "Its certificate is valid for 127.0.0.1, but nobody has signed it."
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(Path(__file__).parent / 'fixtures' / 'self_signed_localhost.pem')
    with HTTPServer(host='127.0.0.1', port=0, ssl_context=context) as server:
        site = FakeMoodle(base_url=server.url_for('/'))
        server.expect_request(re.compile('.*')).respond_with_handler(site.handle)
        yield site


def make_opts(path: Path, *extra_args: str) -> MoodleDlOpts:
    args = ['--path', str(path), *extra_args]
    return post_process_opts(MoodleDlOpts(**vars(get_parser().parse_args(args))))


def write_config(path: Path, site: FakeMoodle, **options) -> Path:
    "Write a config.json that points at the fake site, as `moodle-dl --init` would."
    config = {
        'token': TOKEN,
        'privatetoken': PRIVATE_TOKEN,
        'moodle_domain': site.domain,
        'moodle_path': '/',
        'use_http': True,
        'download_course_ids': [],
        'dont_download_course_ids': [],
        'course_filter_mode': 'blacklist',
        'write_link': False,
    }
    config.update(options)
    config_path = path / 'config.json'
    config_path.write_text(json.dumps(config, indent=4), encoding='utf-8')
    return config_path


def run_cli(*args: str, timeout: int = 120, prepare: str = '', typed: str | None = None) -> subprocess.CompletedProcess:
    "Run the real entry point in a subprocess. The Python code in prepare runs before main()."
    return subprocess.run(
        [sys.executable, '-c', f'{prepare}\nfrom moodle_dl.main import main; main()', *args],
        capture_output=True,
        input=typed,
        text=True,
        timeout=timeout,
        check=False,
    )


def load_configured(path: Path, site: FakeMoodle, **options):
    "Write a config.json with the options and return the loaded ConfigHelper and opts."
    write_config(path, site, **options)
    opts = make_opts(path)
    config = ConfigHelper(opts)
    config.load()
    return config, opts


def sync(config, opts):
    database = StateRecorder(config, opts)
    changes = asyncio.run(find_changes(MoodleService(config, opts), database))
    downloader = DownloadService(changes, config, opts, database)
    asyncio.run(downloader.run())
    return changes, downloader.get_failed_tasks()


async def call_async(client: RequestHelper, function: str) -> dict:
    async with client.connections:
        return await client.async_post(function)


def store_link(
    config, opts, workdir, address, name, content, modname='url-description-label', module_id=501, deleted=0
):
    "A link in a text as older versions saved it, with a shortcut or an error message of Moodle as its file."
    path = workdir / 'Linear Algebra' / 'Week 1' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    link = File(
        module_id=module_id,
        section_name='Week 1',
        section_id=11,
        module_name=f'Label {module_id}',
        content_filepath='/',
        content_filename=address,
        content_fileurl=address,
        content_filesize=0,
        content_timemodified=0,
        module_modname=modname,
        content_type='description-url',
        content_isexternalfile=True,
        saved_to=str(path),
    )
    database = StateRecorder(config, opts)
    database.new_file(link, 101, 'Linear Algebra')
    if deleted:
        with database._transaction() as cursor:
            cursor.execute('UPDATE files SET deleted = 1 WHERE content_fileurl = ?;', (address,))
    return path


def changed_files(changes):
    return [file for course in changes for file in course.files]


@pytest.fixture
def workdir(tmp_path) -> Path:
    "A Moodle-DL working directory: config, database and downloads live here."
    path = tmp_path / 'moodle'
    path.mkdir()
    return path


@pytest.fixture
def configured(workdir, fake_moodle):
    "A loaded ConfigHelper and opts for a workdir that points at the fake site."
    return load_configured(workdir, fake_moodle)


@pytest.fixture
def wait(monkeypatch):
    "Let the given number of seconds pass"
    system_time = time.time
    offset = 0

    def pass_time(seconds):
        nonlocal offset
        offset += seconds

    monkeypatch.setattr(time, 'time', lambda: system_time() + offset)
    return pass_time


class FakeMessenger:
    "Answers like the Telegram bot API, a Discord webhook and ntfy, and records what it receives."

    def __init__(self, server: HTTPServer):
        self.url = server.url_for('').rstrip('/')
        self.received = []
        self.status = 200
        # Answers before all others, for example 429
        self.first_statuses = []
        # How long a chat that is too busy wants to be left alone, in the header and in the answer
        self.retry_after_header = '0.01'
        self.retry_after_answer = None
        server.expect_request(re.compile('.*')).respond_with_handler(self._handle)

    def _handle(self, request: Request) -> Response:
        body = request.form.to_dict() or json.loads(request.get_data())
        self.received.append((request.path, body))
        status = self.first_statuses.pop(0) if self.first_statuses else self.status
        answer = {'ok': status == 200, 'parameters': {'retry_after': self.retry_after_answer}}
        headers = {'Retry-After': self.retry_after_header} if self.retry_after_header else {}
        return Response(json.dumps(answer), status, headers, content_type='application/json')

    @property
    def redirect_telegram(self) -> str:
        return (
            'from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter;'
            f'TelegramShooter.API_URL = {self.url!r}'
        )


@pytest.fixture
def sentry():
    "Not connected yet"
    with HTTPServer(host='127.0.0.1', port=0) as server:
        fake_sentry = FakeSentry(server)
        yield fake_sentry
        fake_sentry.close()


@pytest.fixture
def messenger():
    with HTTPServer(host='127.0.0.1', port=0) as server:
        yield FakeMessenger(server)
