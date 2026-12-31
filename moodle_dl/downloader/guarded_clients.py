import functools
from collections.abc import MutableMapping
from typing import Any

import aiohttp
from requests.exceptions import InvalidURL
from yt_dlp import YoutubeDL
from yt_dlp.downloader import HttpFD, get_suitable_downloader
from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import RequestError
from yt_dlp.postprocessor import FFmpegPostProcessor
from yt_dlp.utils import DownloadError

from moodle_dl.moodle.login_guard import RefusedFileError, find_target_of_redirect
from moodle_dl.moodle.page_guard import MoodlePageGuard, MoodlePageRefusedError


def trace_config_of_guard(guard: MoodlePageGuard) -> aiohttp.TraceConfig:
    "Checks every request of an aiohttp session, including each redirect, before it is sent."

    async def check_request(_session, _context, params: aiohttp.TraceRequestStartParams):
        guard.check(str(params.url))

    async def check_redirect(_session, _context, params: aiohttp.TraceRequestRedirectParams):
        headers = params.response.headers
        location = headers.get('Location') or headers.get('URI') or ''
        guard.check(find_target_of_redirect(str(params.response.url), location))

    trace_config = aiohttp.TraceConfig()
    trace_config.on_request_start.append(check_request)
    trace_config.on_request_redirect.append(check_redirect)
    return trace_config


class GuardedYoutubeDL(YoutubeDL):
    "Checks every request of yt-dlp and its extractors, including each redirect, before it is sent."

    def __init__(self, params: dict, guard: MoodlePageGuard):
        # The constructor of YoutubeDL can already use the cookie jar.
        self._guard = guard
        super().__init__(params)

    def download(self, url_list):
        # Some parts of yt-dlp ask for ffmpeg without these params. The value counts only for this thread.
        FFmpegPostProcessor._ffmpeg_location.set(self.params.get('ffmpeg_location'))
        return super().download(url_list)

    def urlopen(self, req):
        if isinstance(req, str):
            # Has the address as yt-dlp asks for it. It has a rule of its own for letters outside of ASCII.
            req = Request(req)
        self._check(getattr(req, 'url', None) or req.full_url)
        self._remove_token_from(req.headers)
        if self._guard.is_token_in(str(getattr(req, 'data', None) or '')):
            raise RequestError('A page wanted to send the token with a form')
        return super().urlopen(req)

    def process_info(self, info_dict):
        # Can be written into the video, by a program whose arguments every user of the computer can see.
        for key in ('webpage_url', 'original_url'):
            if self._guard.is_token_in(str(info_dict.get(key) or '')):
                info_dict[key] = self._without_token(info_dict[key])
        return super().process_info(info_dict)

    def dl(self, name, info, subtitle=False, test=False):
        "Starts each download, also those of ffmpeg, which gets the headers and the address as arguments."
        parts = (info, *(info.get('requested_formats') or ()))
        for part in parts:
            if part.get('http_headers'):
                self._remove_token_from(part['http_headers'])
        if any(self._guard.is_token_in(part.get('url') or '') for part in parts):
            if get_suitable_downloader(info, self.params, to_stdout=name == '-') is not HttpFD:
                raise DownloadError('This kind of video can not be loaded from Moodle without showing the token')
        return super().dl(name, info, subtitle, test)

    def sanitize_info(self, info_dict, remove_private_keys=False):
        "For everything that yt-dlp writes down about a video, for example with the option `writeinfojson`."
        return self._without_token_anywhere(super().sanitize_info(info_dict, remove_private_keys))

    def _without_token_anywhere(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {key: self._without_token_anywhere(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._without_token_anywhere(item) for item in value]
        return self._without_token(value) if isinstance(value, str) and self._guard.is_token_in(value) else value

    def _remove_token_from(self, headers: MutableMapping[str, str]) -> None:
        for name, value in list(headers.items()):
            if self._guard.is_token_in(str(value)):
                headers[name] = self._without_token(str(value))

    def _without_token(self, address: str) -> str:
        address = address.partition('?')[0]
        return '' if self._guard.is_token_in(address) else address

    @functools.cached_property
    def cookiejar(self):
        jar = super().cookiejar
        extract_cookies = jar.extract_cookies

        # The urllib and the requests client of yt-dlp both hand each response to the jar before they follow its
        # redirect. yt-dlp offers no other hook for redirects.
        def extract_cookies_and_check_redirect(response, request):
            extract_cookies(response, request)
            headers = response.info()
            locations = headers.get_all('Location') or headers.get_all('URI') or []
            if len(locations) > 1:
                # One client takes the first, another one joins them.
                raise RequestError('The server leads to several addresses at once')
            for location in locations:
                self._check(location, request.get_full_url())

        jar.extract_cookies = extract_cookies_and_check_redirect
        return jar

    def _check(self, url: str, redirected_from: str | None = None):
        try:
            self._guard.check(url if redirected_from is None else find_target_of_redirect(redirected_from, url))
        except (MoodlePageRefusedError, RefusedFileError, InvalidURL) as err:
            # Only a RequestError stops yt-dlp from trying the request again with its next client.
            raise RequestError(str(err)) from err
