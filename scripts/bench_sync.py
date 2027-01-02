"""Measure a first and a repeated sync of many courses against the fake Moodle site.

    uv run python scripts/bench_sync.py --courses 50 --files 2000
    uv run python scripts/bench_sync.py --courses 50 --files 2000 --latency-ms 50

Every course gets resource files, a page whose content links to external pages, a URL module, a section
summary with a link, a forum with discussions and an assignment with a submitted file. External links are
served by the same local server under a second host name, so HEAD requests and yt-dlp stay on the machine.
The server runs in its own process, so it does not compete with Moodle-DL for the GIL.

Reports wall time per phase, web service calls per function, HTTP requests per kind, TCP connections,
YoutubeDL instances, and the cProfile top functions of a second, profiled pair of syncs.
"""

import argparse
import asyncio
import cProfile
import io
import json
import logging
import multiprocessing
import pstats
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yt_dlp
from werkzeug import Request, Response
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.core.run_control import RunControl  # noqa: E402
from moodle_dl.core.session import Session  # noqa: E402
from moodle_dl.core.sync import download, plan_sync  # noqa: E402
from tests.conftest import make_opts, write_config  # noqa: E402
from tests.fake_moodle import FakeMoodle, resource_module, section  # noqa: E402
from tests.keep_alive import KeepAliveRequestHandler  # noqa: E402

LARGE_FILE_BYTES = 10_000_000
MODULES_PER_SECTION = 8
DISCUSSIONS_PER_FORUM = 2
TIMEMODIFIED = 1_700_000_000
STATS_PATH = '/_bench/stats'
EXTERNAL_HTML = b'<html><head><title>Article</title></head><body><p>No video here.</p></body></html>'


@dataclass
class Scenario:
    resource_files: int = 0
    pages: list[dict] = field(default_factory=list)
    forums: list[dict] = field(default_factory=list)
    assignments_by_course: dict[int, list[dict]] = field(default_factory=dict)
    submission_urls: dict[int, str] = field(default_factory=dict)
    external_links: int = 0

    def summary(self) -> str:
        assignment_count = sum(len(items) for items in self.assignments_by_course.values())
        return (
            f'{self.resource_files} resource files, {len(self.pages)} pages,'
            f' {len(self.forums)} forums with {DISCUSSIONS_PER_FORUM} discussions each,'
            f' {assignment_count} assignments with a submission, {self.external_links} external links'
        )


def build_scenario(
    site: FakeMoodle,
    course_count: int,
    file_count: int,
    file_size: int,
    external_base: str,
    with_links: bool,
    large_file_count: int = 0,
) -> Scenario:
    scenario = Scenario()
    next_id = iter(range(10_000, 10_000_000))
    small_content = b'%PDF-1.4 ' + b'x' * max(0, file_size - 9)
    large_content = b'%PDF-1.4 ' + b'x' * LARGE_FILE_BYTES
    files_per_large_file = file_count // large_file_count if large_file_count else file_count + 1
    file_number = 0

    for course_index in range(course_count):
        course_id = 100 + course_index
        resource_count = file_count // course_count + (1 if course_index < file_count % course_count else 0)
        modules = []
        for file_index in range(resource_count):
            module_id = next(next_id)
            filename = f'slides{file_index:03d}.pdf'
            file_number += 1
            content = large_content if file_number % files_per_large_file == 0 else small_content
            url = site.add_file(f'{module_id}/mod_resource/content/1/{filename}', content)
            modules.append(
                resource_module(module_id, f'Lecture {file_index}', url, filename, len(content), TIMEMODIFIED)
            )
        scenario.resource_files += resource_count

        summary = ''
        if with_links:
            modules.append(page_module(scenario, course_id, next(next_id), next(next_id), external_base))
            modules.append(url_module(next(next_id), f'{external_base}/external/c{course_id}/reading.html'))
            summary = f'<p>Read <a href="{external_base}/external/c{course_id}/welcome.html">this</a>.</p>'
            scenario.external_links += 4
        modules.append(forum_module(scenario, course_id, next(next_id), next(next_id)))
        modules.append(assign_module(site, scenario, course_id, next(next_id), next(next_id)))

        sections = []
        for number, start in enumerate(range(0, len(modules), MODULES_PER_SECTION)):
            sections.append(
                section(next(next_id), f'Week {number}', modules[start : start + MODULES_PER_SECTION], number)
            )
        sections[0]['summary'] = summary
        site.add_course(course_id, f'Course {course_index:03d}', sections)

    install_mod_answers(site, scenario)
    return scenario


def page_module(scenario: Scenario, course_id: int, module_id: int, instance_id: int, external_base: str) -> dict:
    links = (
        f'<p>See <a href="{external_base}/external/c{course_id}/article.html">the article</a>'
        f' and <a href="{external_base}/external/c{course_id}/handout.pdf">the handout</a>.</p>'
    )
    scenario.pages.append(
        {
            'id': instance_id,
            'coursemodule': module_id,
            'course': course_id,
            'name': 'Reading list',
            'intro': '',
            'content': links,
            'contentfiles': [],
            'introfiles': [],
            'timemodified': TIMEMODIFIED,
        }
    )
    return {'id': module_id, 'name': 'Reading list', 'modname': 'page', 'url': '', 'contents': []}


def url_module(module_id: int, external_url: str) -> dict:
    return {
        'id': module_id,
        'name': 'Reading',
        'modname': 'url',
        'url': '',
        'contents': [{'type': 'url', 'filename': 'Reading', 'filepath': '/', 'fileurl': external_url, 'filesize': 0}],
    }


def forum_module(scenario: Scenario, course_id: int, module_id: int, instance_id: int) -> dict:
    scenario.forums.append(
        {'id': instance_id, 'cmid': module_id, 'course': course_id, 'name': 'Announcements', 'intro': ''}
    )
    return {'id': module_id, 'name': 'Announcements', 'modname': 'forum', 'url': '', 'contents': []}


def assign_module(site: FakeMoodle, scenario: Scenario, course_id: int, module_id: int, instance_id: int) -> dict:
    scenario.assignments_by_course.setdefault(course_id, []).append(
        {'id': instance_id, 'cmid': module_id, 'name': 'Exercise 1', 'intro': '', 'introattachments': []}
    )
    scenario.submission_urls[instance_id] = site.add_file(
        f'{instance_id}/assignsubmission_file/submission_files/1/solution.pdf', b'%PDF-1.4 solution\n'
    )
    return {'id': module_id, 'name': 'Exercise 1', 'modname': 'assign', 'url': '', 'contents': []}


def install_mod_answers(site: FakeMoodle, scenario: Scenario) -> None:
    base = site.base_url.rstrip('/')
    site.ws['mod_page_get_pages_by_courses'] = {'pages': scenario.pages, 'warnings': []}
    site.ws['mod_forum_get_forums_by_courses'] = scenario.forums
    site.ws['mod_assign_get_assignments'] = {
        'courses': [
            {'id': course_id, 'assignments': items} for course_id, items in scenario.assignments_by_course.items()
        ],
        'warnings': [],
    }
    site.ws['mod_assign_get_submissions'] = {'assignments': [], 'warnings': []}

    def forum_discussions(form):
        if form.get('page', '0') != '0':
            return {'discussions': []}
        forum_id = int(form.get('forumid', 0))
        return {
            'discussions': [
                {
                    'discussion': forum_id * 100 + index,
                    'subject': f'News {index}',
                    'timemodified': TIMEMODIFIED + index,
                    'modified': TIMEMODIFIED + index,
                    'created': TIMEMODIFIED,
                }
                for index in range(DISCUSSIONS_PER_FORUM)
            ]
        }

    def discussion_posts(form):
        discussion_id = int(form.get('discussionid', 0))
        return {
            'posts': [
                {
                    'id': discussion_id,
                    'parentid': 0,
                    'author': {'fullname': 'Teacher'},
                    'timecreated': TIMEMODIFIED,
                    'message': '<p>Lecture moved to room 2.</p>',
                    'attachments': [],
                    'urls': {'view': f'{base}/mod/forum/discuss.php?d={discussion_id}'},
                }
            ]
        }

    def submission_status(form):
        submitted = {
            'filename': 'solution.pdf',
            'filepath': '/',
            'filesize': 18,
            'fileurl': scenario.submission_urls.get(int(form.get('assignid', 0)), ''),
            'timemodified': TIMEMODIFIED,
            'mimetype': 'application/pdf',
        }
        return {
            'lastattempt': {'submission': {'plugins': [{'type': 'file', 'fileareas': [{'files': [submitted]}]}]}},
            'feedback': {},
        }

    site.ws['mod_forum_get_forum_discussions'] = forum_discussions
    site.ws['mod_forum_get_discussion_posts'] = discussion_posts
    site.ws['mod_assign_get_submission_status'] = submission_status


class SilentRequestHandler(KeepAliveRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


class Line:
    "The bandwidth that all connections share."

    CHUNK_BYTES = 64 * 1024

    def __init__(self, bytes_per_second: float):
        self._bytes_per_second = bytes_per_second
        self._free_at = 0.0
        self._lock = threading.Lock()

    def send(self, content):
        for part in content:
            for start in range(0, len(part), self.CHUNK_BYTES):
                chunk = part[start : start + self.CHUNK_BYTES]
                with self._lock:
                    self._free_at = max(self._free_at, time.monotonic()) + len(chunk) / self._bytes_per_second
                    wait_seconds = self._free_at - time.monotonic()
                if wait_seconds > 0.001:
                    time.sleep(wait_seconds)
                yield chunk


@dataclass
class RequestCounter:
    "WSGI app around the fake site: adds latency, serves external links and counts what the client asked for."

    latency_seconds: float
    handshake_seconds: float = 0.0
    line: Line | None = None
    site: FakeMoodle = None
    requests: Counter = field(default_factory=Counter)
    connections: set[socket.socket] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def take_stats(self) -> dict:
        with self.lock:
            stats = {
                'ws_calls': Counter(call.get('wsfunction', '') for call in self.site.calls),
                'requests': [[kind, method, count] for (kind, method), count in self.requests.items()],
                'connections': len(self.connections),
            }
            self.requests.clear()
            self.connections.clear()
            self.site.calls.clear()
            self.site.downloads.clear()
        return stats

    def __call__(self, environ, start_response):
        request = Request(environ)
        if request.path == STATS_PATH:
            return Response(json.dumps(self.take_stats()), content_type='application/json')(environ, start_response)
        # Not the port of the client: a new connection can get the one of a closed connection.
        connection = environ['werkzeug.socket']
        with self.lock:
            is_new_connection = connection not in self.connections
            self.connections.add(connection)
            self.requests[(request_kind(request.path), request.method)] += 1
        delay_seconds = self.latency_seconds + (self.handshake_seconds if is_new_connection else 0.0)
        if delay_seconds > 0:
            time.sleep(delay_seconds)
        if request.path.startswith('/external/'):
            response = external_response(request.path)
        else:
            response = self.site.handle(request)
        content = response(environ, start_response)
        return self.line.send(content) if self.line else content


def request_kind(path: str) -> str:
    if path.endswith('/webservice/rest/server.php'):
        return 'web service'
    if path.startswith('/webservice/pluginfile.php/'):
        return 'pluginfile'
    if path.startswith('/external/'):
        return 'external link'
    return 'other'


def external_response(path: str) -> Response:
    if path.endswith('.pdf'):
        return Response(b'%PDF-1.4 external handout\n', content_type='application/pdf')
    return Response(EXTERNAL_HTML, content_type='text/html; charset=utf-8')


def serve_fake_site(settings: dict, ready) -> None:
    """Build the scenario and serve it until the process is terminated.

    The IPv6 wildcard also accepts 127.0.0.1, which gives two host names on one port: 127.0.0.1 for Moodle
    and localhost for the external links.
    """
    counter = RequestCounter(
        latency_seconds=settings['latency_ms'] / 1000,
        handshake_seconds=settings['handshake_ms'] / 1000,
        line=Line(settings['mbit'] * 1_000_000 / 8) if settings['mbit'] else None,
    )
    try:
        server = make_server('::', 0, counter, threaded=True, request_handler=SilentRequestHandler)
        external_host = 'localhost'
    except OSError:
        server = make_server('127.0.0.1', 0, counter, threaded=True, request_handler=SilentRequestHandler)
        external_host = '127.0.0.1'
    base_url = f'http://127.0.0.1:{server.server_port}/'
    counter.site = FakeMoodle(base_url=base_url)
    scenario = build_scenario(
        counter.site,
        settings['courses'],
        settings['files'],
        settings['file_size'],
        f'http://{external_host}:{server.server_port}',
        settings['with_links'],
        settings['large_files'],
    )
    ready.put({'base_url': base_url, 'scenario': scenario.summary()})
    server.serve_forever()


def take_server_stats(base_url: str) -> dict:
    "Return what the server counted since the last call and reset its counters."
    with urllib.request.urlopen(base_url.rstrip('/') + STATS_PATH, timeout=30) as response:
        return json.loads(response.read())


@dataclass
class YoutubeDlUsage:
    instances: int = 0
    construct_seconds: float = 0.0


def count_youtube_dl_instances(usage: YoutubeDlUsage) -> None:
    original = yt_dlp.YoutubeDL

    class CountingYoutubeDL(original):
        def __init__(self, *args, **kwargs):
            started = time.perf_counter()
            super().__init__(*args, **kwargs)
            usage.instances += 1
            usage.construct_seconds += time.perf_counter() - started

    yt_dlp.YoutubeDL = CountingYoutubeDL


@dataclass
class SyncResult:
    fetch_seconds: float
    download_seconds: float
    changed_files: int
    failed_tasks: int
    ws_calls: Counter
    requests: Counter
    connections: int
    youtube_dl_instances: int
    youtube_dl_construct_seconds: float
    profile_text: str = ''

    @property
    def total_seconds(self) -> float:
        return self.fetch_seconds + self.download_seconds


def run_sync(workdir: Path, base_url: str, usage: YoutubeDlUsage, extra_args: list[str], profile_top: int):
    take_server_stats(base_url)
    usage.instances, usage.construct_seconds = 0, 0.0
    opts = make_opts(workdir, *extra_args)
    config = ConfigHelper(opts)
    config.load()
    profiler = cProfile.Profile() if profile_top > 0 else None
    if profiler:
        profiler.enable()

    started = time.perf_counter()
    session, control = Session(opts, config), RunControl()
    plan = asyncio.run(plan_sync(session, control))
    fetched = time.perf_counter()
    failed_downloads = asyncio.run(download(session, plan, control))
    finished = time.perf_counter()

    profile_text = ''
    if profiler:
        profiler.disable()
        stream = io.StringIO()
        pstats.Stats(profiler, stream=stream).sort_stats('cumulative').print_stats(profile_top)
        pstats.Stats(profiler, stream=stream).sort_stats('tottime').print_stats(profile_top)
        profile_text = stream.getvalue()
    stats = take_server_stats(base_url)

    return SyncResult(
        fetch_seconds=fetched - started,
        download_seconds=finished - fetched,
        changed_files=sum(len(course.files) for course in plan.courses),
        failed_tasks=len(failed_downloads),
        ws_calls=Counter(stats['ws_calls']),
        requests=Counter({(kind, method): count for kind, method, count in stats['requests']}),
        connections=stats['connections'],
        youtube_dl_instances=usage.instances,
        youtube_dl_construct_seconds=usage.construct_seconds,
        profile_text=profile_text,
    )


def run_first_and_second_sync(
    base_url: str, usage: YoutubeDlUsage, extra_args: list[str], parent_dir: str, profile_top: int
) -> tuple[SyncResult, SyncResult]:
    with tempfile.TemporaryDirectory(prefix='moodle-dl-bench-', dir=parent_dir) as temp_dir:
        workdir = Path(temp_dir)
        write_config(
            workdir,
            FakeMoodle(base_url=base_url),
            download_submissions=True,
            download_forums=True,
            download_descriptions=True,
            download_links_in_descriptions=True,
            download_linked_files=True,
        )
        first = run_sync(workdir, base_url, usage, extra_args, profile_top)
        second = run_sync(workdir, base_url, usage, extra_args, profile_top)
    return first, second


def print_result(title: str, result: SyncResult, course_count: int) -> None:
    print(f'\n=== {title} ===')
    print(
        f'wall time: {result.total_seconds:.2f}s'
        f' (scan {result.fetch_seconds:.2f}s, download {result.download_seconds:.2f}s)'
    )
    print(f'changed files: {result.changed_files}, failed tasks: {result.failed_tasks}')
    total_calls = sum(result.ws_calls.values())
    print(f'web service calls: {total_calls} ({total_calls / max(1, course_count):.1f} per course)')
    for function, count in sorted(result.ws_calls.items(), key=lambda item: (-item[1], item[0])):
        print(f'  {count:6d}  {function}')
    print('HTTP requests by kind and method:')
    for (kind, method), count in sorted(result.requests.items()):
        print(f'  {count:6d}  {kind} {method}')
    print(f'TCP connections opened: {result.connections}')
    print(
        f'YoutubeDL instances: {result.youtube_dl_instances}'
        f' ({result.youtube_dl_construct_seconds:.2f}s spent in the constructors)'
    )


def measure_yt_dlp_startup() -> str:
    "Time a cold `import yt_dlp` and YoutubeDL constructions in a fresh interpreter."
    probe = (
        'import time\n'
        'started = time.perf_counter()\n'
        'import yt_dlp\n'
        'imported = time.perf_counter()\n'
        'yt_dlp.YoutubeDL({"quiet": True})\n'
        'first = time.perf_counter()\n'
        'yt_dlp.YoutubeDL({"quiet": True})\n'
        'second = time.perf_counter()\n'
        'from moodle_dl.downloader.extractors import add_additional_extractors\n'
        'ydl = yt_dlp.YoutubeDL({"quiet": True})\n'
        'before_extractors = time.perf_counter()\n'
        'add_additional_extractors(ydl)\n'
        'extractors = time.perf_counter()\n'
        'print(f"import yt_dlp {imported - started:.3f}s, first YoutubeDL {first - imported:.3f}s,'
        ' next YoutubeDL {second - first:.3f}s, add_additional_extractors {extractors - before_extractors:.3f}s")\n'
    )
    root = Path(__file__).resolve().parent.parent
    completed = subprocess.run(
        [sys.executable, '-c', probe], cwd=root, capture_output=True, text=True, check=False, timeout=120
    )
    return (completed.stdout or completed.stderr).strip()


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--courses', type=int, default=50)
    parser.add_argument('--files', type=int, default=2000, help='resource files over all courses')
    parser.add_argument('--file-size', type=int, default=2048, help='bytes per resource file')
    parser.add_argument(
        '--large-files', type=int, default=0, help=f'how many of the resource files have {LARGE_FILE_BYTES} bytes'
    )
    parser.add_argument('--mbit', type=float, default=0.0, help='bandwidth of the server, 0 for no limit')
    parser.add_argument('--latency-ms', type=float, default=0.0, help='delay added to every HTTP request')
    parser.add_argument(
        '--handshake-ms',
        type=float,
        default=0.0,
        help='extra delay for the first request on a new connection, like a TCP and TLS handshake',
    )
    parser.add_argument('--no-external-links', action='store_true', help='leave out pages, URLs and summaries')
    parser.add_argument('--profile-top', type=int, default=25, help='cProfile rows to print, 0 to skip profiling')
    parser.add_argument('--workdir', default=None, help='parent folder for the temporary download folder')
    parser.add_argument('--max-parallel-api-calls', type=int, default=None)
    parser.add_argument('--max-parallel-downloads', type=int, default=None)
    parser.add_argument('--verbose', action='store_true', help='show the Moodle-DL log')
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.CRITICAL)
    extra_args = []
    if args.max_parallel_api_calls is not None:
        extra_args += ['--max-parallel-api-calls', str(args.max_parallel_api_calls)]
    if args.max_parallel_downloads is not None:
        extra_args += ['--max-parallel-downloads', str(args.max_parallel_downloads)]

    settings = {
        'courses': args.courses,
        'files': args.files,
        'file_size': args.file_size,
        'large_files': args.large_files,
        'mbit': args.mbit,
        'latency_ms': args.latency_ms,
        'handshake_ms': args.handshake_ms,
        'with_links': not args.no_external_links,
    }
    context = multiprocessing.get_context('spawn')
    ready = context.Queue()
    server_process = context.Process(target=serve_fake_site, args=(settings, ready), daemon=True)
    server_process.start()
    try:
        server = ready.get(timeout=120)
        base_url = server['base_url']
        usage = YoutubeDlUsage()
        count_youtube_dl_instances(usage)

        print(f'Python {sys.version.split()[0]} on {sys.platform}')
        print(
            f'scenario: {args.courses} courses, {server["scenario"]}, latency {args.latency_ms:g} ms per request'
            f' plus {args.handshake_ms:g} ms per new connection'
        )
        print('yt-dlp startup: ' + measure_yt_dlp_startup())

        first, second = run_first_and_second_sync(base_url, usage, extra_args, args.workdir, profile_top=0)
        print_result('first sync', first, args.courses)
        print_result('second sync (nothing changed on Moodle)', second, args.courses)
        if args.profile_top > 0:
            first, second = run_first_and_second_sync(
                base_url, usage, extra_args, args.workdir, profile_top=args.profile_top
            )
            print(f'\n=== cProfile of the first sync (wall time {first.total_seconds:.2f}s with profiler) ===')
            print(first.profile_text)
            print(f'\n=== cProfile of the second sync (wall time {second.total_seconds:.2f}s with profiler) ===')
            print(second.profile_text)
    finally:
        server_process.terminate()
    return 0


if __name__ == '__main__':
    sys.exit(main())
