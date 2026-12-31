"""Skip and Cancel all while a download waits for something that does not come."""

import asyncio
import gzip
import logging
import sys
import threading
import time

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Response

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL
from moodle_dl.downloader.skippable_wait import SkippableWait
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.run_options import use_saved_run_options
from moodle_dl.types import DownloadSkippedError, TaskState, TaskStatus
from tests.conftest import load_configured
from tests.fake_moodle import FakeMoodle, file_error, resource_module, section
from tests.waiting import LIMIT_SECONDS, wait_to_be_cancelled, wait_until

PDF = b'%PDF-1.4 notes\n'
# Below every timeout of the program, so that only the skip can have ended the download.
SOON = 10


@pytest.fixture
def server_may_go_on():
    event = threading.Event()
    yield event
    event.set()


def link_module(module_id: int, url: str) -> dict:
    module = resource_module(module_id, f'Recording {module_id}', url, f'Recording {module_id}', 0, 1)
    module['modname'] = module['contents'][0]['type'] = 'url'
    return module


def start_download(workdir, site, modules, **options):
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(202, 'Linear Algebra', [section(22, 'Week 1', modules)])
    config, opts = load_configured(workdir, site, **options)
    use_saved_run_options(opts, config)
    database = StateRecorder(config, opts)
    service = DownloadService(asyncio.run(MoodleService(config, opts).fetch_state(database)), config, opts, database)
    download = threading.Thread(target=asyncio.run, args=(service.run(),), daemon=True)
    download.start()
    return service, download


def assert_ends_soon(download: threading.Thread) -> None:
    start = time.monotonic()
    download.join(LIMIT_SECONDS)
    assert time.monotonic() - start < SOON


def files_below(workdir) -> list[str]:
    return sorted(path.name for path in (workdir / 'Linear Algebra').rglob('*') if path.is_file())


@pytest.mark.parametrize('stops_all', [False, True], ids=['skip', 'cancel all'])
@pytest.mark.parametrize('stands_still', ['before the answer', 'in the file', 'before the next try'])
def test_a_file_that_stands_still_ends_at_once(
    workdir, fake_moodle, monkeypatch, caplog, server_may_go_on, stands_still, stops_all
):
    is_asked = threading.Event()
    url = fake_moodle.add_file('42/mod_resource/content/1/notes.pdf', PDF)

    def answer(_site, _request):
        def chunks():
            yield PDF
            server_may_go_on.wait(LIMIT_SECONDS)

        is_asked.set()
        if stands_still == 'before the next try':
            return file_error('dbconnectionfailed')
        if stands_still == 'before the answer':
            server_may_go_on.wait(LIMIT_SECONDS)
        return Response(chunks(), headers={'Content-Length': '1000'})

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer)
    monkeypatch.setattr('moodle_dl.downloader.task.Task.SECONDS_BEFORE_RETRIES', (LIMIT_SECONDS, LIMIT_SECONDS))
    caplog.set_level(logging.DEBUG)
    service, download = start_download(workdir, fake_moodle, [resource_module(501, 'Notes', url, 'notes.pdf', 1000, 1)])
    assert is_asked.wait(LIMIT_SECONDS)
    if stands_still == 'in the file':
        wait_until(lambda: service.status.bytes_downloaded > 0)
    if stands_still == 'before the next try':
        wait_until(lambda: 'Download error occurred' in caplog.text)
    [task] = service.all_tasks

    if stops_all:
        service.request_stop()
    else:
        task.request_skip()
    # The user can press it twice.
    task.request_skip()

    assert_ends_soon(download)
    assert task.status.state is TaskState.FAILED
    assert isinstance(task.status.error, DownloadSkippedError)
    assert service.status.bytes_downloaded == 0
    assert files_below(workdir) == []
    assert "Download of 'notes.pdf' skipped by user" in caplog.text
    # The test server reports a closed connection, even of the test before, whenever it notices it.
    errors = [record for record in caplog.records if record.levelno >= logging.ERROR and record.name != 'werkzeug']
    assert errors == []
    # After the end nothing happens.
    task.request_skip()


def test_the_other_files_go_on_when_one_is_skipped(workdir, fake_moodle, monkeypatch, server_may_go_on):
    is_asked = threading.Event()
    send_file = FakeMoodle._handle_file

    def answer(site, request):
        if request.path.endswith('stalled.pdf'):
            is_asked.set()
            server_may_go_on.wait(LIMIT_SECONDS)
        return send_file(site, request)

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer)
    modules = []
    for number, name in enumerate(('stalled.pdf', 'notes.pdf')):
        url = fake_moodle.add_file(f'4{number}/mod_resource/content/1/{name}', PDF)
        modules.append(resource_module(501 + number, name, url, name, len(PDF), 1))
    service, download = start_download(workdir, fake_moodle, modules, max_parallel_downloads=1)
    assert is_asked.wait(LIMIT_SECONDS)

    service.all_tasks[0].request_skip()

    assert_ends_soon(download)
    assert files_below(workdir) == ['notes.pdf']


@pytest.fixture
def video_site():
    with HTTPServer(host='127.0.0.1', threaded=True) as server:
        yield server


def test_a_link_that_stands_still_before_it_is_known_what_it_is_ends_at_once(
    workdir, fake_moodle, video_site, server_may_go_on
):
    is_asked = threading.Event()

    def stand_still(_request):
        is_asked.set()
        server_may_go_on.wait(LIMIT_SECONDS)
        return Response()

    video_site.expect_request('/lecture', method='HEAD').respond_with_handler(stand_still)
    service, download = start_download(
        workdir, fake_moodle, [link_module(501, video_site.url_for('/lecture'))], download_linked_files=True
    )
    assert is_asked.wait(LIMIT_SECONDS)

    service.request_stop()

    assert_ends_soon(download)
    assert isinstance(service.all_tasks[0].status.error, DownloadSkippedError)


def test_a_broken_download_ends_at_once_while_it_asks_how_to_go_on(workdir, fake_moodle, monkeypatch, server_may_go_on):
    is_asked = threading.Event()
    url = fake_moodle.add_file('42/mod_resource/content/1/notes.pdf', PDF)

    def answer(_site, request):
        if 'Range' in request.headers:
            is_asked.set()
            server_may_go_on.wait(LIMIT_SECONDS)
        return Response(chunks(), headers={'Content-Length': '1000'})

    def chunks():
        yield PDF
        # An error right after the data can hide it.
        wait_until(lambda: services and services[0].status.bytes_downloaded > 0)

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer)
    services = []
    service, download = start_download(workdir, fake_moodle, [resource_module(501, 'Notes', url, 'notes.pdf', 1000, 1)])
    services.append(service)
    assert is_asked.wait(LIMIT_SECONDS)

    service.request_stop()

    assert_ends_soon(download)
    assert isinstance(service.all_tasks[0].status.error, DownloadSkippedError)
    assert files_below(workdir) == []


VIDEO_PAGE = '<html><title>Lecture</title><video src="/lecture.mp4"></video></html>'


@pytest.mark.parametrize('sends_slowly', ['/lecture', '/lecture.mp4'])
def test_a_video_whose_server_sends_slowly_ends_at_once(
    workdir, fake_moodle, video_site, server_may_go_on, sends_slowly
):
    has_begun = threading.Event()

    def answer(request):
        content_type = 'video/mp4' if request.path.endswith('.mp4') else 'text/html'
        if request.method == 'HEAD' or request.path != sends_slowly:
            return Response(VIDEO_PAGE, content_type=content_type)

        def chunks():
            while not server_may_go_on.wait(0.05):
                has_begun.set()
                yield b'v'

        return Response(chunks(), content_type=content_type, headers={'Content-Length': '100000'})

    video_site.expect_request('/lecture').respond_with_handler(answer)
    video_site.expect_request('/lecture.mp4').respond_with_handler(answer)
    service, download = start_download(
        workdir, fake_moodle, [link_module(501, video_site.url_for('/lecture'))], download_linked_files=True
    )
    assert has_begun.wait(LIMIT_SECONDS)

    service.all_tasks[0].request_skip()

    assert_ends_soon(download)
    assert isinstance(service.all_tasks[0].status.error, DownloadSkippedError)
    assert files_below(workdir) == []


@pytest.mark.parametrize('encoding', [None, 'gzip'])
@pytest.mark.parametrize('is_complete', [True, False])
def test_a_video_that_arrives_in_pieces_is_whole_or_an_error(workdir, fake_moodle, video_site, encoding, is_complete):
    video = bytes(range(256)) * 2000
    sent = gzip.compress(video) if encoding else video
    if not is_complete:
        sent = sent[: len(sent) // 2]

    def send_video(_request):
        headers = {'Content-Encoding': encoding} if encoding else {}
        pieces = (sent[start : start + 997] for start in range(0, len(sent), 997))
        length = len(sent) if is_complete else 2 * len(sent)
        return Response(pieces, content_type='video/mp4', headers={'Content-Length': str(length), **headers})

    video_site.expect_request('/lecture').respond_with_data(VIDEO_PAGE, content_type='text/html')
    video_site.expect_request('/lecture.mp4').respond_with_handler(send_video)
    service, download = start_download(
        workdir,
        fake_moodle,
        [link_module(501, video_site.url_for('/lecture'))],
        download_linked_files=True,
        yt_dlp_options={'retries': 0, 'http_headers': {'Accept-Encoding': encoding or 'identity'}},
    )

    download.join(LIMIT_SECONDS)

    assert not download.is_alive()
    contents = [path.read_bytes() for path in workdir.rglob('*.mp4')]
    assert contents == ([video] if is_complete else [])
    assert (service.all_tasks[0].status.state is TaskState.FINISHED) == is_complete


@pytest.mark.parametrize('options', [{}, {'break_per_url': True}])
def test_a_skipped_video_makes_no_further_request(workdir, fake_moodle, video_site, monkeypatch, options):
    video_site.expect_request('/lecture').respond_with_data(VIDEO_PAGE, content_type='text/html')
    video_site.expect_request('/lecture.mp4').respond_with_data(b'v' * 5000, content_type='video/mp4')
    # Then the page counts as one of a known video site, and nothing else is tried after yt-dlp.
    monkeypatch.setattr('moodle_dl.downloader.task.Task.YtLogger.warning', lambda *_: None)
    urlopen = GuardedYoutubeDL.urlopen
    services = []

    def skip_after_the_first_request(ydl, request):
        answer = urlopen(ydl, request)
        wait_until(lambda: services)
        services[0].all_tasks[0].request_skip()
        return answer

    monkeypatch.setattr(GuardedYoutubeDL, 'urlopen', skip_after_the_first_request)
    service, download = start_download(
        workdir,
        fake_moodle,
        [link_module(501, video_site.url_for('/lecture'))],
        download_linked_files=True,
        yt_dlp_options=options,
    )
    services.append(service)

    download.join(LIMIT_SECONDS)

    assert isinstance(service.all_tasks[0].status.error, DownloadSkippedError)
    assert files_below(workdir) == []
    assert not [request for request, _ in video_site.log if request.path == '/lecture.mp4']


def test_a_video_that_waits_for_another_one_ends_at_once(
    workdir, fake_moodle, video_site, monkeypatch, server_may_go_on
):
    video_site.expect_request('/lecture').respond_with_data('<html></html>', content_type='text/html')
    begun = []

    def stand_still(_ydl, url):
        begun.append(url)
        server_may_go_on.wait(LIMIT_SECONDS)
        return 0

    monkeypatch.setattr(GuardedYoutubeDL, 'download', stand_still)
    modules = [link_module(501 + number, video_site.url_for('/lecture')) for number in range(2)]
    service, download = start_download(workdir, fake_moodle, modules, download_linked_files=True, max_parallel_yt_dlp=1)
    wait_until(lambda: begun and len(video_site.log) == 2)
    states = [task.status for task in service.all_tasks]

    service.request_stop()
    wait_until(lambda: [status.state for status in states].count(TaskState.FAILED) == 1, SOON)
    server_may_go_on.set()
    download.join(LIMIT_SECONDS)

    assert len(begun) == 1


def test_an_external_program_that_waits_for_another_one_ends_at_once(workdir, fake_moodle, video_site, tmp_path):
    video_site.expect_request('/lecture').respond_with_data('<html></html>', content_type='text/html')
    script, starts = tmp_path / 'program.py', tmp_path / 'starts'
    script.write_text(
        f'import time\nwith open({str(starts)!r}, "a") as starts: starts.write("x")\ntime.sleep({LIMIT_SECONDS})\n',
        encoding='utf-8',
    )
    modules = [link_module(501 + number, video_site.url_for('/lecture')) for number in range(2)]
    service, download = start_download(
        workdir,
        fake_moodle,
        modules,
        download_linked_files=True,
        max_parallel_yt_dlp=1,
        external_file_downloaders={'127.0.0.1': f'"{sys.executable}" "{script}" %U'},
    )
    wait_until(lambda: starts.exists() and len(video_site.log) == 2)

    service.request_stop()

    # The program that already runs is ended too.
    assert_ends_soon(download)
    assert all(isinstance(task.status.error, DownloadSkippedError) for task in service.all_tasks)
    assert starts.read_text(encoding='utf-8') == 'x'


def test_a_timeout_of_the_server_is_no_skip():
    async def time_out():
        raise TimeoutError('server')

    with pytest.raises(TimeoutError, match='server'):
        asyncio.run(SkippableWait(TaskStatus()).wait_for(time_out()))


def test_a_cancel_by_somebody_else_is_no_skip():
    async def run():
        has_begun = asyncio.Event()

        async def wait_for_ever():
            has_begun.set()
            await wait_to_be_cancelled()

        work = asyncio.create_task(SkippableWait(TaskStatus()).wait_for(wait_for_ever()))
        await has_begun.wait()
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work

    asyncio.run(run())
