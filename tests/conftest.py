import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Request, Response

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.main import get_parser, post_process_opts
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import MoodleDlOpts
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN, FakeMoodle


@pytest.fixture(scope='session')
def httpserver_listen_address():
    # Windows tries ::1 first for localhost, which costs requests and urllib about two seconds per connection.
    return '127.0.0.1', 0


@pytest.fixture
def fake_moodle(httpserver) -> FakeMoodle:
    site = FakeMoodle(base_url=httpserver.url_for('/'))
    httpserver.expect_request(re.compile('.*')).respond_with_handler(site.handle)
    return site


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


def run_cli(*args: str, timeout: int = 120, prepare: str = '') -> subprocess.CompletedProcess:
    "Run the real entry point in a subprocess. The Python code in prepare runs before main()."
    return subprocess.run(
        [sys.executable, '-c', f'{prepare}\nfrom moodle_dl.main import main; main()', *args],
        capture_output=True,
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
    changes = asyncio.run(MoodleService(config, opts).fetch_state(database))
    downloader = DownloadService(changes, config, opts, database)
    downloader.run()
    return changes, downloader.get_failed_tasks()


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


class FakeMessenger:
    "Answers like the Telegram bot API and a Discord webhook, and records what it receives."

    def __init__(self, server: HTTPServer):
        self.url = server.url_for('').rstrip('/')
        self.received = []
        self.status = 200
        server.expect_request(re.compile('.*')).respond_with_handler(self._handle)

    def _handle(self, request: Request) -> Response:
        body = request.get_json() if request.is_json else request.form.to_dict()
        self.received.append((request.path, body))
        return Response(json.dumps({'ok': True}), status=self.status, content_type='application/json')

    @property
    def redirect_telegram(self) -> str:
        return (
            'from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter;'
            f'TelegramShooter.API_URL = {self.url!r}'
        )


@pytest.fixture
def messenger():
    with HTTPServer(host='127.0.0.1', port=0) as server:
        yield FakeMessenger(server)
