import functools
from collections.abc import Callable
from urllib.parse import urljoin

import aiohttp
import urllib3
from yt_dlp import YoutubeDL
from yt_dlp.networking import Response
from yt_dlp.networking.exceptions import RequestError
from yt_dlp.postprocessor import FFmpegPostProcessor

from moodle_dl.moodle.page_guard import MoodlePageGuard, MoodlePageRefusedError

_LARGEST_PIECE_BYTES = 1 << 16


def trace_config_of_guard(guard: MoodlePageGuard) -> aiohttp.TraceConfig:
    "Checks every request of an aiohttp session, including each redirect, before it is sent."

    async def check_request(_session, _context, params: aiohttp.TraceRequestStartParams):
        guard.check(str(params.url))

    async def check_redirect(_session, _context, params: aiohttp.TraceRequestRedirectParams):
        headers = params.response.headers
        guard.check(urljoin(str(params.response.url), headers.get('Location') or headers.get('URI') or ''))

    trace_config = aiohttp.TraceConfig()
    trace_config.on_request_start.append(check_request)
    trace_config.on_request_redirect.append(check_redirect)
    return trace_config


class GuardedYoutubeDL(YoutubeDL):
    "Checks every request of yt-dlp and its extractors, including each redirect, before it is sent."

    def __init__(
        self,
        params: dict,
        guard: MoodlePageGuard,
        check_skip: Callable[[], None] = lambda: None,
        before_first_request: Callable[[], None] = lambda: None,
    ):
        """
        @param check_skip: Raises DownloadCancelled if the user has skipped the video. Called before each request and
        after each piece of an answer, because yt-dlp itself looks at a wish to stop only after a whole block of a file
        @param before_first_request: If it raises an error, the request is not sent
        """
        # The constructor of YoutubeDL can already use the cookie jar.
        self._guard = guard
        self._check_skip = check_skip
        self._before_first_request = before_first_request
        self._has_sent_request = False
        super().__init__(params)

    def download(self, url_list):
        # Some parts of yt-dlp ask for ffmpeg without these params. The value counts only for this thread.
        FFmpegPostProcessor._ffmpeg_location.set(self.params.get('ffmpeg_location'))
        return super().download(url_list)

    def urlopen(self, req):
        self._check_skip()
        self._check(req if isinstance(req, str) else getattr(req, 'url', None) or req.full_url)
        if not self._has_sent_request:
            self._before_first_request()
            self._has_sent_request = True
        response = super().urlopen(req)
        self._check_skip_while_reading(response)
        return response

    def _check_skip_while_reading(self, response: Response) -> None:
        raw = getattr(response, 'fp', None)
        # What yt-dlp opens without the requests library is a local file, or is already complete.
        if not isinstance(raw, urllib3.HTTPResponse):
            return

        # read() of urllib3 waits until it has everything it was asked for, read1() only for the next data.
        def read_in_pieces(amt: int | None = None, decode_content: bool | None = None) -> bytes:
            pieces = []
            missing = amt
            while missing is None or missing > 0:
                size = _LARGEST_PIECE_BYTES if missing is None else min(missing, _LARGEST_PIECE_BYTES)
                piece = raw.read1(size, decode_content=decode_content)
                self._check_skip()
                if not piece:
                    break
                pieces.append(piece)
                if missing is not None:
                    missing -= len(piece)
            return b''.join(pieces)

        raw.read = read_in_pieces

    @functools.cached_property
    def cookiejar(self):
        jar = super().cookiejar
        extract_cookies = jar.extract_cookies

        # The urllib and the requests client of yt-dlp both hand each response to the jar before they follow its
        # redirect. yt-dlp offers no other hook for redirects.
        def extract_cookies_and_check_redirect(response, request):
            extract_cookies(response, request)
            location = response.info().get('Location')
            if location:
                self._check(urljoin(request.get_full_url(), location))

        jar.extract_cookies = extract_cookies_and_check_redirect
        return jar

    def _check(self, url: str):
        try:
            self._guard.check(url)
        except MoodlePageRefusedError as err:
            # Only a RequestError stops yt-dlp from trying the request again with its next client.
            raise RequestError(str(err)) from err
