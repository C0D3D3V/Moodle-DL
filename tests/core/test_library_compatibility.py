"""Behaviour of third party libraries that Moodle-DL relies on and that an upgrade can change."""

import asyncio
import gzip
from types import SimpleNamespace

import pytest
import sentry_sdk
from pytest_httpserver import HTTPServer
from werkzeug import Response

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.main import connect_sentry
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import make_opts, write_config
from tests.fake_moodle import resource_module, section


@pytest.fixture
def sentry_events(httpserver):
    bodies = []

    def record(request):
        body = request.get_data()
        bodies.append(gzip.decompress(body) if request.headers.get('Content-Encoding') == 'gzip' else body)
        return Response('{}')

    httpserver.expect_request('/api/1/envelope/').respond_with_handler(record)
    yield bodies
    sentry_sdk.init()


def test_sentry_report_does_not_contain_local_variables(httpserver, sentry_events):
    dsn = httpserver.url_for('/1').replace('http://', 'http://publickey@')
    config = SimpleNamespace(get_property=lambda key: dsn)
    token = 'token-' + 'value'

    assert connect_sentry(config)
    try:
        raise RuntimeError('sync failed')
    except RuntimeError as err:
        sentry_sdk.capture_exception(err)
    sentry_sdk.flush(timeout=10)

    report = b'\n'.join(sentry_events).decode()
    assert 'sync failed' in report
    assert token not in report


def test_video_behind_a_linked_page_is_downloaded_with_yt_dlp(workdir, fake_moodle):
    video = b'\x00\x00\x00\x18ftypmp42' + b'v' * 5000
    with HTTPServer() as video_site:
        video_site.expect_request('/lecture').respond_with_data(
            '<html><title>Lecture</title><video src="/lecture.mp4"></video></html>', content_type='text/html'
        )
        video_site.expect_request('/lecture.mp4').respond_with_data(video, content_type='video/mp4')
        module = resource_module(501, 'Recording', video_site.url_for('/lecture'), 'Recording', 0, 1_700_000_000)
        module['modname'] = 'url'
        module['contents'][0]['type'] = 'url'
        fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [module])])
        write_config(workdir, fake_moodle, download_linked_files=True)
        opts = make_opts(workdir)
        config = ConfigHelper(opts)
        config.load()
        database = StateRecorder(config, opts)
        changes = asyncio.run(MoodleService(config, opts).fetch_state(database))
        downloader = DownloadService(changes, config, opts, database)

        downloader.run()

    assert downloader.get_failed_tasks() == []
    assert [path.read_bytes() for path in workdir.rglob('*.mp4')] == [video]
