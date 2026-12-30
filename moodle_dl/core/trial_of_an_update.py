"""
Runs in the second process of a package that tries an update for videos. Its yt_dlp is the one of the update, see
part_for_videos.py.
"""

import faulthandler
import os
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NoReturn

import yt_dlp
import yt_dlp_ejs
from yt_dlp.extractor.youtube import YoutubeIE
from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP
from yt_dlp.networking.exceptions import RequestError

from moodle_dl.downloader.extractors import add_additional_extractors
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL
from moodle_dl.error_text import describe_error_with_type
from moodle_dl.moodle.page_guard import MoodlePageGuard
from moodle_dl.part_for_videos import check_version
from moodle_dl.types import MoodleURL

# For a process that hangs while Moodle-DL is gone and can not stop it.
SECONDS_UNTIL_THE_TRIAL_ENDS_ITSELF = 600
_VIEW_PAGE = '/mod/page/view.php?id=1'
_VIDEO = b'\x00\x00\x00\x18ftypmp42' + bytes(5000)


class TrialError(Exception):
    "The update must not be used."


def try_update(folder: Path) -> None:
    "Raises any error if the update in the folder does not work. It asks only servers of its own."
    _check_origin(folder)
    with _serve({}) as moodle, _serve({'/short': f'{moodle.url}{_VIEW_PAGE}'}) as other_site:
        guard = MoodlePageGuard(MoodleURL(use_http=True, domain=moodle.host, path='/'))
        clients = _find_web_clients(guard)
        for client in clients:
            _check_guard(guard, client, [f'{moodle.url}{_VIEW_PAGE}', f'{other_site.url}/short'])
        if moodle.requests:
            raise TrialError('A page of Moodle was opened that logs a view')
        if other_site.requests != ['/short'] * len(clients):
            raise TrialError('The redirect to a page of Moodle was not tried')
        _check_download(guard, f'{other_site.url}/lecture.mp4')


def run_trial(folder: str) -> NoReturn:
    "Ends the process, with status 0 if the update works."
    faulthandler.dump_traceback_later(SECONDS_UNTIL_THE_TRIAL_ENDS_ITSELF, exit=True, file=open(os.devnull, 'w'))
    try:
        try_update(Path(folder))
    except BaseException as error:
        print(describe_error_with_type(error), file=sys.stderr, flush=True)
        os._exit(1)
    # A normal end waits for the threads of yt-dlp.
    os._exit(0)


def _check_origin(folder: Path) -> None:
    for module in (yt_dlp, yt_dlp_ejs):
        if not Path(module.__file__).is_relative_to(folder):
            raise TrialError(f'{module.__name__} was loaded from {module.__file__}')
    [wheel] = folder.glob('yt_dlp-*.whl')
    check_version(wheel.name.split('-')[1])
    if yt_dlp_ejs.version != EJSBaseJCP._SCRIPT_VERSION:
        raise TrialError(f'yt-dlp needs yt-dlp-ejs {EJSBaseJCP._SCRIPT_VERSION}, not {yt_dlp_ejs.version}')
    if not YoutubeIE.suitable('https://www.youtube.com/watch?v=BaW_jenozKc'):
        raise TrialError('yt-dlp does not know YouTube')


def _find_web_clients(guard: MoodlePageGuard) -> list[str]:
    """
    All that yt-dlp could choose for a page, also one that no version had before. Raises TrialError if there is none, or
    one that can not be tried, because the servers of the trial have no certificate.
    """
    clients = []
    with _create_youtube_dl(guard) as ydl:
        for name, client in ydl._request_director.handlers.items():
            schemes = client._SUPPORTED_URL_SCHEMES
            if schemes is None or 'http' in schemes:
                clients.append(name)
            elif 'https' in schemes:
                raise TrialError(f'{name} can not be tried, because it opens only https')
    if not clients:
        raise TrialError('yt-dlp has no client for web pages')
    return clients


def _check_guard(guard: MoodlePageGuard, client: str, addresses: list[str]) -> None:
    with _create_youtube_dl(guard) as ydl:
        handlers = ydl._request_director.handlers
        for name in set(handlers) - {client}:
            del handlers[name]
        for address in addresses:
            try:
                ydl.urlopen(address)
            except RequestError as error:
                if 'was not opened' in str(error):
                    continue
                raise
            raise TrialError(f'{client} was not stopped from opening {address}')


def _check_download(guard: MoodlePageGuard, address: str) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        with _create_youtube_dl(guard, outtmpl=os.path.join(folder, 'video.%(ext)s')) as ydl:
            add_additional_extractors(ydl)
            ydl.download([address])
        if [file.read_bytes() for file in Path(folder).iterdir()] != [_VIDEO]:
            raise TrialError('A video was not downloaded')


def _create_youtube_dl(guard: MoodlePageGuard, **options) -> GuardedYoutubeDL:
    # Without the proxy and the cache of the user
    return GuardedYoutubeDL({'quiet': True, 'noprogress': True, 'proxy': '', 'cachedir': False, **options}, guard)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, redirects: dict[str, str]) -> None:
        super().__init__(('127.0.0.1', 0), _Answer)
        self.redirects = redirects
        self.requests: list[str] = []
        self.host = f'127.0.0.1:{self.server_port}'
        self.url = f'http://{self.host}'


class _Answer(BaseHTTPRequestHandler):
    server: _Server

    def do_HEAD(self) -> None:
        self.server.requests.append(self.path)
        target = self.server.redirects.get(self.path)
        self.send_response(302 if target else 200)
        if target:
            self.send_header('Location', target)
        self.send_header('Content-Type', 'video/mp4')
        self.send_header('Content-Length', str(0 if target else len(_VIDEO)))
        self.end_headers()

    def do_GET(self) -> None:
        self.do_HEAD()
        if self.path not in self.server.redirects:
            self.wfile.write(_VIDEO)

    def log_message(self, format, *args) -> None:  # noqa: A002
        "Nothing on the console"


@contextmanager
def _serve(redirects: dict[str, str]) -> Iterator[_Server]:
    server = _Server(redirects)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
