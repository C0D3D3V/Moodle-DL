"""A whole sync over connections that stay open: how many it needs, who sees secrets, and how it ends."""

import asyncio
import gc
import gzip
import logging
import re
import socket
import socketserver
import threading
import warnings
from collections import Counter
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Request, Response
from werkzeug.utils import redirect

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.task import Task
from moodle_dl.failures import MovedMoodleError
from moodle_dl.http_connections import HttpConnections
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import load_configured, sync
from tests.fake_moodle import SESSION_COOKIE, TOKEN, FakeMoodle, file_error, resource_module, section
from tests.waiting import LIMIT_SECONDS, wait_to_be_cancelled, wait_until_async

PDF = b'%PDF-1.4 slides'
SELF_SIGNED = Path(__file__).parent.parent / 'fixtures' / 'self_signed_localhost.pem'


def add_courses_with_files(site: FakeMoodle, courses: int = 12, files: int = 3) -> None:
    for course_id in range(101, 101 + courses):
        modules = []
        for number in range(files):
            module_id = course_id * 100 + number
            url = site.add_file(f'{module_id}/mod_resource/content/1/slides{number}.pdf', PDF)
            modules.append(resource_module(module_id, f'Slides {number}', url, f'slides{number}.pdf', len(PDF), 1))
        site.add_course(course_id, f'Course {course_id}', [section(course_id * 10, 'Week 1', modules)])


def connection_of(request: Request) -> socket.socket:
    "Do not use the port of the client instead: a new connection can get the port of a closed one."
    return request.environ['werkzeug.socket']


@pytest.fixture
def unused_connections_stay_open(monkeypatch):
    "Otherwise a computer that stands still for a moment needs more connections."
    monkeypatch.setattr(HttpConnections, 'MAX_UNUSED_SECONDS', 600)


@pytest.fixture
def connections(monkeypatch, unused_connections_stay_open) -> dict[str, set[socket.socket]]:
    "By the script that was requested"
    connections = {'server.php': set(), 'pluginfile.php': set()}
    handle = FakeMoodle.handle

    def remember_connection(site, request):
        script = 'pluginfile.php' if 'pluginfile.php' in request.path else 'server.php'
        connections[script].add(connection_of(request))
        return handle(site, request)

    monkeypatch.setattr(FakeMoodle, 'handle', remember_connection)
    return connections


def test_a_sync_needs_one_connection_for_each_slot(workdir, fake_moodle, connections):
    add_courses_with_files(fake_moodle)
    config, opts = load_configured(workdir, fake_moodle)
    opts.max_parallel_api_calls = 4
    opts.max_parallel_downloads = 2

    _, failed = sync(config, opts)

    assert failed == []
    assert len(fake_moodle.downloads) == 36
    blocking_calls = 2
    assert len(connections['server.php']) <= 4 + blocking_calls
    assert len(connections['pluginfile.php']) <= 2


@pytest.fixture
def other_site():
    "Cookies do not know ports, so it needs another name than the fake Moodle."
    with HTTPServer(host='localhost', port=0) as server:
        server.expect_request('/slides.pdf').respond_with_data(PDF, content_type='application/pdf')
        yield server


def received_by(server: HTTPServer) -> str:
    return '\n'.join(f'{request.url}\n{request.headers}\n{request.get_data()}' for request, _ in server.log)


def test_token_and_cookies_do_not_reach_the_site_that_moodle_redirects_to(
    workdir, fake_moodle, other_site, monkeypatch
):
    fake_moodle.enable_web_login()
    add_courses_with_files(fake_moodle, courses=1, files=2)
    address = other_site.url_for('/slides.pdf')
    link = {'type': 'url', 'filename': 'Link', 'filepath': '/', 'filesize': 0, 'fileurl': address}
    fake_moodle.course_contents[101][0]['modules'].append(
        {'id': 900, 'name': 'Link', 'modname': 'url', 'url': '', 'contents': [link]}
    )
    monkeypatch.setattr(FakeMoodle, '_handle_file', lambda _site, _request: redirect(address))
    config, opts = load_configured(workdir, fake_moodle, download_also_with_cookie=True, download_linked_files=True)

    _, failed = sync(config, opts)

    assert failed == []
    assert SESSION_COOKIE in (workdir / 'Cookies.txt').read_text(encoding='utf-8')
    assert len([request for request, _ in other_site.log if request.method == 'GET']) == 3
    assert TOKEN not in received_by(other_site)
    assert SESSION_COOKIE not in received_by(other_site)


@pytest.mark.parametrize('status', [301, 302, 303, 307, 308])
def test_a_web_service_call_does_not_follow_a_redirect_to_another_site(workdir, fake_moodle, other_site, status):
    other_site.expect_request('/server.php').respond_with_json([])
    add_courses_with_files(fake_moodle, courses=1)
    fake_moodle.ws['core_course_get_contents'] = lambda _form: redirect(other_site.url_for('/server.php'), status)

    with pytest.raises(MovedMoodleError, match=f'localhost:{other_site.port}'):
        sync(*load_configured(workdir, fake_moodle))

    assert other_site.log == []


class AnswersHeadWithContent(socketserver.StreamRequestHandler):
    "Wrong, but it happens. The content arrives at the worst moment, after the next request."

    content = b''
    disable_nagle_algorithm = True

    def handle(self):
        late_content = b''
        while request := self.rfile.readline():
            while self.rfile.readline().strip():
                pass
            self.wfile.write(late_content)
            self.wfile.write(
                b'HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\nContent-Length: %d\r\n\r\n' % len(self.content)
            )
            if request.startswith(b'HEAD'):
                late_content = self.content
            else:
                self.wfile.write(self.content)
                late_content = b''


def answer_with_the_file_before(monkeypatch, contents: dict[str, bytes]) -> list[str]:
    "On a used connection, the server sends each time what the request before asked for."
    last_paths = {}
    requested = []

    def answer(request):
        requested.append(request.path)
        connection = connection_of(request)
        path = last_paths.get(connection, request.path)
        last_paths[connection] = request.path
        return Response(contents[path], content_type='application/pdf')

    monkeypatch.setattr(FakeMoodle, '_handle_file', lambda _site, request: answer(request))
    return requested


@pytest.mark.usefixtures('unused_connections_stay_open')
@pytest.mark.parametrize('is_size_listed', [True, False])
def test_a_file_never_gets_the_content_of_another_one(workdir, fake_moodle, monkeypatch, is_size_listed):
    modules, contents = [], {}
    for number in range(30):
        content = PDF + b'x' * number
        url = fake_moodle.add_file(f'{number}/mod_resource/content/1/{number}.pdf', content)
        contents[f'/webservice/pluginfile.php/{number}/mod_resource/content/1/{number}.pdf'] = content
        size = len(content) if is_size_listed else 0
        modules.append(resource_module(500 + number, f'File {number}', url, f'{number}.pdf', size, 1))
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', modules)])
    requested = answer_with_the_file_before(monkeypatch, contents)

    _, failed = sync(*load_configured(workdir, fake_moodle))

    assert failed == []
    assert {path.name: path.read_bytes() for path in workdir.rglob('*.pdf')} == {
        path.rpartition('/')[2]: content for path, content in contents.items()
    }
    assert (len(requested) > 30) == is_size_listed


def test_a_redirect_that_belongs_to_another_file_is_noticed(workdir, fake_moodle, monkeypatch):
    contents = {f'/{number}.pdf': PDF + b'x' * number for number in range(40)}
    last_names = {}

    def redirect_like_the_request_before(_site, request):
        name = '/' + request.path.rpartition('/')[2]
        connection = connection_of(request)
        redirected_name = last_names.get(connection, name)
        last_names[connection] = name
        return redirect(storage.url_for(redirected_name))

    monkeypatch.setattr(FakeMoodle, '_handle_file', redirect_like_the_request_before)
    modules = []
    for number, content in enumerate(contents.values()):
        url = fake_moodle.add_file(f'{number}/mod_resource/content/1/{number}.pdf', content)
        modules.append(resource_module(500 + number, f'File {number}', url, f'{number}.pdf', len(content), 1))
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', modules)])
    with HTTPServer(host='localhost', port=0) as storage:
        for name, content in contents.items():
            storage.expect_request(name).respond_with_data(content, headers={'Connection': 'close'})

        _, failed = sync(*load_configured(workdir, fake_moodle))

    assert failed == []
    assert {'/' + path.name: path.read_bytes() for path in workdir.rglob('*.pdf')} == contents


@pytest.fixture
def wait_until_arrived(monkeypatch):
    "aiohttp drops bytes that nobody has read when the connection breaks, so a server waits before it breaks one."
    bytes_of_file = Counter()
    changed = threading.Condition()
    report_received_bytes = Task.report_received_bytes

    def report_and_tell(task, bytes_received):
        report_received_bytes(task, bytes_received)
        with changed:
            bytes_of_file[task.filename] = task.status.bytes_downloaded
            changed.notify_all()

    monkeypatch.setattr(Task, 'report_received_bytes', report_and_tell)

    def wait(name: str, count: int) -> None:
        with changed:
            changed.wait_for(lambda: bytes_of_file[name] >= count, LIMIT_SECONDS)

    return wait


def answer_range(content: bytes, wanted: str) -> Response:
    start, _, end = wanted.removeprefix('bytes=').partition('-')
    part = content[int(start) : int(end) + 1 if end else None]
    last = int(start) + len(part) - 1
    return Response(
        part, 206, {'Content-Range': f'bytes {start}-{last}/{len(content)}'}, content_type='application/pdf'
    )


@pytest.mark.parametrize('sign', ['no length', 'other length', 'other type'])
def test_a_broken_download_never_continues_the_start_of_another_file(
    workdir, fake_moodle, monkeypatch, wait_until_arrived, sign
):
    contents = {}
    for number in range(30):
        size = 9000 if sign == 'other type' else 9000 + number
        contents[f'{number}.pdf'] = (PDF + b' %d' % number * 9000)[:size]
    last_names = {}

    def answer(_site, request):
        "On a used connection, the start of the file before arrives, and then the connection breaks."
        name = request.path.rpartition('/')[2]
        name_before = last_names.get(connection_of(request))
        last_names[connection_of(request)] = name
        if wanted := request.headers.get('Range'):
            return answer_range(contents[name], wanted)
        if name_before is None:
            return Response(contents[name], content_type='application/pdf')
        content = contents[name_before]

        def start():
            # A chunk of HTTP, without the last one that would end the answer
            yield b'1388\r\n' + content[:5000] + b'\r\n' if sign == 'no length' else content[:5000]
            wait_until_arrived(name, 5000)

        length = {'Transfer-Encoding': 'chunked'} if sign == 'no length' else {'Content-Length': str(len(content))}
        return Response(
            start(), headers=length, content_type='text/html' if sign == 'other type' else 'application/pdf'
        )

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer)
    modules = []
    for number, (name, content) in enumerate(contents.items()):
        url = fake_moodle.add_file(f'{number}/mod_resource/content/1/{name}', content)
        modules.append(resource_module(500 + number, f'File {number}', url, name, len(content), 1))
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', modules)])

    _, failed = sync(*load_configured(workdir, fake_moodle))

    assert failed == []
    assert {path.name: path.read_bytes() for path in workdir.rglob('*.pdf')} == contents


@pytest.mark.usefixtures('unused_connections_stay_open')
@pytest.mark.parametrize('can_continue', [True, False])
@pytest.mark.parametrize(('listed_size', 'doubtful_requests'), [(15000, 0), (0, 0), (14000, 1)])
def test_a_download_that_breaks_each_time_ends(
    workdir, fake_moodle, monkeypatch, wait_until_arrived, can_continue, listed_size, doubtful_requests
):
    content = bytes(range(250)) * 60
    ranges = []

    def send_5000_bytes(_site, request):
        name = request.path.rpartition('/')[2]
        if name == 'first.pdf':
            return Response(PDF)
        wanted = request.headers.get('Range')
        ranges.append(wanted)
        if len(ranges) > 20:
            return Response('Too many', 404)
        if wanted and not can_continue:
            return Response(content, content_type='application/pdf')
        if wanted == 'bytes=0-4':
            return answer_range(content, wanted)
        response = answer_range(content, wanted) if wanted else Response(content, content_type='application/pdf')
        position = int(wanted.removeprefix('bytes=').rstrip('-')) if wanted else 0
        part = response.get_data()[:5000]

        def start():
            yield part
            wait_until_arrived(name, position + len(part))

        response.response = start()
        return response

    monkeypatch.setattr(FakeMoodle, '_handle_file', send_5000_bytes)
    modules = []
    for number, (name, size) in enumerate({'first.pdf': len(PDF), 'breaks.pdf': listed_size}.items()):
        url = fake_moodle.add_file(f'{number}/mod_resource/content/1/{name}', b'')
        modules.append(resource_module(500 + number, name, url, name, size, 1))
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', modules)])
    config, opts = load_configured(workdir, fake_moodle)
    opts.max_parallel_downloads = 1

    _, failed = sync(config, opts)

    arrived = [path.read_bytes() for path in workdir.rglob('breaks.pdf')]
    if can_continue:
        assert (failed, arrived) == ([], [content])
        assert ranges == [None] * doubtful_requests + [None, 'bytes=0-4', 'bytes=5000-', 'bytes=10000-']
    else:
        assert (len(failed), arrived) == (1, [])
        assert ranges == [None] * doubtful_requests + [None, 'bytes=0-4', None, None]


@pytest.mark.usefixtures('unused_connections_stay_open')
@pytest.mark.parametrize('error', [file_error('dbconnectionfailed'), Response('Busy', 429)], ids=['Moodle', '429'])
def test_an_error_on_a_kept_connection_is_asked_for_again_as_often_as_on_a_new_one(
    workdir, fake_moodle, monkeypatch, error
):
    monkeypatch.setattr(Task, 'SECONDS_BEFORE_RETRIES', (0, 0))
    add_courses_with_files(fake_moodle, courses=1, files=2)
    requests = []

    def answer(_site, request):
        requests.append(connection_of(request))
        return Response(PDF) if len(requests) == 1 or len(requests) > 20 else error

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer)
    config, opts = load_configured(workdir, fake_moodle)
    opts.max_parallel_downloads = 1

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert requests[0] == requests[1]
    assert len(requests) == 1 + Task.MAX_DL_RETRIES


def test_a_compressed_answer_that_looks_too_short_is_not_requested_without_end(workdir, fake_moodle, monkeypatch):
    "aiohttp unpacks it, and then it can have fewer bytes than announced."
    add_courses_with_files(fake_moodle, courses=1, files=2)
    requests = []

    def answer(_site, request):
        requests.append(request.path)
        if len(requests) > 20:
            return Response('Too many', 404)
        return (
            Response(gzip.compress(PDF), headers={'Content-Encoding': 'gzip'}) if len(requests) > 1 else Response(PDF)
        )

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer)
    config, opts = load_configured(workdir, fake_moodle)
    opts.max_parallel_downloads = 1

    sync(config, opts)

    assert Counter(requests).most_common(1)[0][1] <= 5


def test_a_file_of_another_size_arrives_after_two_refusals(workdir, fake_moodle, monkeypatch):
    monkeypatch.setattr(Task, 'SECONDS_BEFORE_RETRIES', (0, 0))
    add_courses_with_files(fake_moodle, courses=1, files=15)
    requests_of_path = Counter()

    def answer(_site, request):
        requests_of_path[request.path] += 1
        return Response('Busy', 503) if requests_of_path[request.path] < 3 else Response(PDF * 2)

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer)

    _, failed = sync(*load_configured(workdir, fake_moodle))

    assert failed == []
    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [PDF * 2] * 15


def test_a_file_whose_size_moodle_lists_wrongly_arrives_after_one_more_request(workdir, fake_moodle, monkeypatch):
    add_courses_with_files(fake_moodle, courses=1, files=30)
    for file in fake_moodle.files.values():
        file.content = PDF * 2
    handle_file = FakeMoodle._handle_file

    def refuse_endless_requests(site, request):
        return Response('Too many', 404) if len(site.downloads) >= 60 else handle_file(site, request)

    monkeypatch.setattr(FakeMoodle, '_handle_file', refuse_endless_requests)

    _, failed = sync(*load_configured(workdir, fake_moodle))

    assert failed == []
    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [PDF * 2] * 30
    assert len(fake_moodle.downloads) <= 60


def test_each_linked_file_is_loaded_on_a_connection_of_its_own(workdir, fake_moodle):
    connections = []

    def answer(request):
        connections.append(connection_of(request))
        return Response(PDF, content_type='application/pdf')

    with HTTPServer(host='127.0.0.1', port=0) as site:
        site.expect_request(re.compile('.*')).respond_with_handler(answer)
        modules = []
        # More than downloads at the same time, otherwise no connection could be used again
        for number in range(30):
            address = site.url_for(f'/{number}.pdf')
            link = {'type': 'url', 'filename': 'Link', 'filepath': '/', 'filesize': 0, 'fileurl': address}
            modules.append({'id': number, 'name': f'Link {number}', 'modname': 'url', 'url': '', 'contents': [link]})
        fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', modules)])

        _, failed = sync(*load_configured(workdir, fake_moodle, download_linked_files=True))

    assert failed == []
    # HEAD and GET for each
    assert len(connections) == len(set(connections)) == 60


# The second content would pass for an answer itself.
@pytest.mark.parametrize('content', [PDF, b'HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nWRONG'])
def test_a_linked_file_arrives_from_a_server_that_answers_head_with_content(workdir, fake_moodle, monkeypatch, content):
    monkeypatch.setattr(AnswersHeadWithContent, 'content', content)
    with socketserver.ThreadingTCPServer(('127.0.0.1', 0), AnswersHeadWithContent) as server:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, args=(0.01,)).start()
        address = f'http://127.0.0.1:{server.server_address[1]}/slides.pdf'
        link = {'type': 'url', 'filename': 'Link', 'filepath': '/', 'filesize': 0, 'fileurl': address}
        module = {'id': 900, 'name': 'Link', 'modname': 'url', 'url': '', 'contents': [link]}
        fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [module])])

        try:
            _, failed = sync(*load_configured(workdir, fake_moodle, download_linked_files=True))
        finally:
            server.shutdown()

    assert failed == []
    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [content]


def test_a_cookie_that_moodle_sets_for_one_file_is_not_sent_with_the_next(workdir, fake_moodle, monkeypatch):
    # The default cookie jar takes no cookies from IP addresses.
    fake_moodle.base_url = fake_moodle.base_url.replace('127.0.0.1', 'localhost')
    add_courses_with_files(fake_moodle, courses=1, files=6)
    received = []

    def answer(_site, request):
        received.append(request.cookies.to_dict())
        response = Response(PDF)
        response.set_cookie('MoodleSession', 'guest')
        return response

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer)

    sync(*load_configured(workdir, fake_moodle))

    assert received == [{}] * 6


@pytest.fixture
def leaks(caplog):
    "Names every connection that was not closed. asyncio and aiohttp tell it when the object is deleted."
    # What earlier tests left behind does not count.
    gc.collect()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always', ResourceWarning)

        def find() -> list[str]:
            gc.collect()
            messages = [str(warning.message) for warning in caught if warning.category is ResourceWarning]
            messages += [
                record.getMessage()
                for record in caplog.records
                if record.name == 'asyncio' and record.levelno >= logging.WARNING
            ]
            # Databases are left to the garbage collector.
            return [message for message in messages if 'sqlite3' not in message]

        yield find


def test_a_finished_sync_leaves_no_connection_open(workdir, fake_moodle, leaks):
    add_courses_with_files(fake_moodle)

    sync(*load_configured(workdir, fake_moodle))

    assert leaks() == []


def test_a_failed_scan_stops_the_other_calls_and_closes_all_connections(workdir, fake_moodle, leaks, caplog):
    caplog.set_level('DEBUG')
    add_courses_with_files(fake_moodle, courses=30)
    may_answer = threading.Event()

    def contents(form):
        if form['courseid'] == '101':
            return {'exception': 'x', 'errorcode': 'sitemaintenance', 'message': 'x'}
        may_answer.wait(LIMIT_SECONDS)
        return []

    fake_moodle.ws['core_course_get_contents'] = contents
    config, opts = load_configured(workdir, fake_moodle)

    try:
        with pytest.raises(Exception, match='rejected'):
            asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts)))
        assert len(fake_moodle.calls_of('core_course_get_contents')) <= opts.max_parallel_api_calls + 1
    finally:
        may_answer.set()
    assert leaks() == []
    assert 'retrying' not in caplog.text


@pytest.mark.parametrize('phase', ['scan', 'download'])
def test_a_cancelled_run_closes_all_connections(workdir, fake_moodle, leaks, monkeypatch, phase):
    add_courses_with_files(fake_moodle)
    is_asked, may_answer = threading.Event(), threading.Event()

    def wait(*_):
        is_asked.set()
        may_answer.wait(LIMIT_SECONDS)
        return Response(PDF)

    if phase == 'scan':
        fake_moodle.ws['core_course_get_contents'] = wait
    else:
        monkeypatch.setattr(FakeMoodle, '_handle_file', wait)
    config, opts = load_configured(workdir, fake_moodle)
    services = []

    async def run():
        database = StateRecorder(config, opts)
        changes = await MoodleService(config, opts).fetch_state(database)
        services.append(DownloadService(changes, config, opts, database))
        await services[0].run()

    async def cancel():
        work = asyncio.create_task(run())
        await wait_until_async(is_asked.is_set)
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work

    try:
        asyncio.run(cancel())
    finally:
        may_answer.set()

    assert leaks() == []
    assert not list(workdir.rglob('*.pdf'))
    # A cancelled download is no failed one, which would be reported.
    assert [service.get_failed_tasks() for service in services] == ([] if phase == 'scan' else [[]])


def test_a_cancelled_run_also_ends_downloads_that_use_no_connection_at_that_moment(workdir, fake_moodle, monkeypatch):
    add_courses_with_files(fake_moodle, courses=1, files=2)
    started, cancelled = [], []

    async def wait(task):
        started.append(task)
        try:
            await wait_to_be_cancelled()
        except asyncio.CancelledError:
            cancelled.append(task)
            raise

    monkeypatch.setattr(Task, 'real_run', wait)
    config, opts = load_configured(workdir, fake_moodle)

    async def cancel():
        database = StateRecorder(config, opts)
        changes = await MoodleService(config, opts).fetch_state(database)
        work = asyncio.create_task(DownloadService(changes, config, opts, database).run())
        await wait_until_async(lambda: len(started) == 2)
        work.cancel()
        await asyncio.wait({work})
        assert len(cancelled) == 2

    asyncio.run(cancel())


def test_two_syncs_in_two_threads_do_not_disturb_each_other(tmp_path, fake_moodle, leaks):
    add_courses_with_files(fake_moodle)
    results = {'one': [], 'two': []}

    def run(name):
        folder = tmp_path / name
        folder.mkdir()
        config, opts = load_configured(folder, fake_moodle)
        # Each sync has event loops of its own, like each scan in the GUI.
        for _ in range(2):
            results[name].append(sync(config, opts)[1])

    threads = [threading.Thread(target=run, args=(name,)) for name in results]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert results == {'one': [[], []], 'two': [[], []]}
    assert len(list(tmp_path.rglob('*.pdf'))) == 72
    assert leaks() == []


@pytest.mark.parametrize('other_option', [None, 'allow_insecure_ssl', 'use_all_ciphers'])
def test_a_self_signed_certificate_is_accepted_on_kept_connections_only_with_the_option(
    workdir, https_moodle, connections, leaks, other_option
):
    add_courses_with_files(https_moodle)
    # With these two values, the first call is an asynchronous one.
    config, opts = load_configured(workdir, https_moodle, use_http=False, userid=7, version=2024100700)
    if other_option is None:
        with pytest.raises(Exception, match='certificate verify failed'):
            sync(config, opts)
    else:
        setattr(opts, other_option, True)

    opts.skip_cert_verify = True
    _, failed = sync(config, opts)

    assert failed == []
    assert len(https_moodle.downloads) == 36
    assert len(connections['pluginfile.php']) <= opts.max_parallel_downloads
    assert leaks() == []


def test_a_broken_download_goes_on_with_a_self_signed_certificate(
    workdir, https_moodle, monkeypatch, wait_until_arrived
):
    content = bytes(range(256)) * 40
    ranges = []

    def break_the_first_answer(_site, request):
        if wanted := request.headers.get('Range'):
            ranges.append(wanted)
            return answer_range(content, wanted)

        def first_part():
            yield content[:5000]
            wait_until_arrived('slides0.pdf', 5000)

        return Response(first_part(), headers={'Content-Length': str(len(content))}, content_type='application/pdf')

    monkeypatch.setattr(FakeMoodle, '_handle_file', break_the_first_answer)
    add_courses_with_files(https_moodle, courses=1, files=1)
    config, opts = load_configured(workdir, https_moodle, use_http=False)
    opts.skip_cert_verify = True

    _, failed = sync(config, opts)

    assert failed == []
    assert ranges == ['bytes=0-4', 'bytes=5000-']
    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [content]
