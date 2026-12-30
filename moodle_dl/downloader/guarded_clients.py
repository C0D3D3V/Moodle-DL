import functools
from collections.abc import Callable
from urllib.parse import urljoin

import aiohttp
from yt_dlp import YoutubeDL
from yt_dlp.networking.exceptions import RequestError
from yt_dlp.postprocessor import FFmpegPostProcessor
from yt_dlp.utils import DownloadCancelled

from moodle_dl.moodle.page_guard import MoodlePageGuard, MoodlePageRefusedError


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

    def __init__(self, params: dict, guard: MoodlePageGuard, is_skipped: Callable[[], bool] = lambda: False):
        "@param is_skipped: Asked before each request, because yt-dlp itself looks at a wish to stop only with new data"
        # The constructor of YoutubeDL can already use the cookie jar.
        self._guard = guard
        self._is_skipped = is_skipped
        super().__init__(params)

    def download(self, url_list):
        # Some parts of yt-dlp ask for ffmpeg without these params. The value counts only for this thread.
        FFmpegPostProcessor._ffmpeg_location.set(self.params.get('ffmpeg_location'))
        return super().download(url_list)

    def urlopen(self, req):
        if self._is_skipped():
            raise DownloadCancelled
        self._check(req if isinstance(req, str) else getattr(req, 'url', None) or req.full_url)
        return super().urlopen(req)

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
