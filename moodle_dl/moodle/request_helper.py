import asyncio
import json
import logging
import os
import urllib
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from time import sleep
from typing import Any

import aiohttp
import requests
from requests.exceptions import InvalidURL, RequestException, TooManyRedirects
from urllib3.exceptions import LocationValueError

from moodle_dl.censoring import censor, censor_fields
from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_address, describe_answer, describe_error
from moodle_dl.http_connections import HttpConnections
from moodle_dl.moodle.error_answers import REFUSED_ACCESS, UNKNOWN_TOKEN
from moodle_dl.moodle.login_guard import (
    UnencryptedMoodleError,
    check_that_login_may_go_to,
    find_target_of_redirect,
    leads_to_http,
)
from moodle_dl.moodle.page_guard import MoodlePageGuard
from moodle_dl.types import MoodleDlOpts, MoodleURL
from moodle_dl.utils import MoodleDLCookieJar, SslHelper
from moodle_dl.utils import PathTools as PT


def replace_lone_surrogates(value: Any) -> Any:
    """
    JSON can escape half of a surrogate pair. Python accepts that, but file names and SQLite do not.
    @param value: Parsed JSON
    @return: The same structure, with a question mark for each lone surrogate.
    """
    if isinstance(value, str):
        return value.encode('utf-8', errors='replace').decode('utf-8')
    if isinstance(value, list):
        return [replace_lone_surrogates(item) for item in value]
    if isinstance(value, dict):
        return {replace_lone_surrogates(key): replace_lone_surrogates(item) for key, item in value.items()}
    return value


# Time limit of a web service call.
CALL_TIMEOUT_SECONDS = 60
# To connect, and between two parts of the answer. A login asks several addresses, and most of them can be wrong.
_TIMEOUTS_WITHOUT_LOGIN = (15, 60)
# The public settings have some kilobytes.
_MOST_BYTES_WITHOUT_LOGIN = 1_000_000

# The key of the autologin. In answers, `key` is also the name of harmless fields.
_SECRET_FIELDS_OF_REQUESTS = frozenset({'key'})


_TEMPORARY_REDIRECTS = (HTTPStatus.FOUND, HTTPStatus.SEE_OTHER, HTTPStatus.TEMPORARY_REDIRECT)


def _keep_body(status: int) -> int:
    """
    Both clients go on after 301 and 302 with a GET without the token, and Moodle would take the login for expired.
    They look at the status after the check of the redirect.
    """
    keeps_body = {
        HTTPStatus.MOVED_PERMANENTLY: HTTPStatus.PERMANENT_REDIRECT,
        HTTPStatus.FOUND: HTTPStatus.TEMPORARY_REDIRECT,
    }
    return int(keeps_body.get(status, status))


def _fix_target(response: requests.Response) -> str:
    "@return: Where the redirect leads to. requests gets this address instead of the one that the server sent."
    try:
        location = requests.Session().get_redirect_target(response) or ''
    except ValueError:
        # Its text would repeat the address.
        raise InvalidURL() from None
    target = find_target_of_redirect(response.url, location)
    if location:
        # requests reads the header as UTF-8 in the form of latin-1.
        response.headers['Location'] = target.encode().decode('latin-1')
    return target


class RequestHelper:
    """
    Functions for sending out requests to the Moodle System.
    """

    RQ_HEADER = {
        'User-Agent': (
            'Mozilla/5.0 (Linux; Android 7.1.1; Moto G Play Build/NPIS26.48-43-2; wv) AppleWebKit/537.36'
            + ' (KHTML, like Gecko) Version/4.0 Chrome/71.0.3578.99 Mobile Safari/537.36 MoodleMobile'
        ),
        'Content-Type': 'application/x-www-form-urlencoded',
    }
    MAX_RETRIES = 5
    RETRYABLE_MOODLE_ERRORS = {'ex_unabletolock'}
    RETRYABLE_STATUSES = (HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.CONFLICT, HTTPStatus.TOO_MANY_REQUESTS)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, moodle_url: MoodleURL, token: str):
        self.token = token
        self.moodle_url = moodle_url
        self.config = config
        self.opts = opts

        self.url_base = moodle_url.url_base
        # Whether a question without a login may be led from https to http
        self.may_be_unencrypted = moodle_url.use_http
        # Of the last question without a login: how many requests it took, and where the last redirect led to
        self.sent_requests = 0
        # The caller of a function can treat this answer like one missing part, see check_that_login_is_valid().
        self.has_doubt_about_token = False
        self.last_target = ''
        # What the Moodle lets apps call, None as long as it is not known
        self.offered_functions: frozenset[str] | None = None
        self._reported_functions: set[str] = set()

        # Must be open during async requests. The blocking ones do not use them.
        self.connections = HttpConnections(opts.max_parallel_api_calls, opts)

        self.log_responses_to = None
        if opts.log_responses:
            self.log_responses_to = PT.make_path(
                config.folder_of_responses_log or config.get_misc_files_path(), 'responses.log'
            )
            with open(self.log_responses_to, 'w', encoding='utf-8') as response_log_file:
                response_log_file.write('JSON Log:\n\n')

    def post_URL(self, url: str, data: dict[str, str] = None, cookie_jar_path: str = None):
        """
        Sends a POST request to a specific URL, including saving of cookies in cookie jar.
        Redirects are not followed: after the autologin they lead to a page that logs a view. MoodlePageGuard is not
        asked, because the only URL is the autologin script that Moodle names, and sites can rename its directory.
        @param url: The url to which the request is sent. (the moodle base url is not added to the given URL)
        @param data: The optional data is added to the POST body.
        @param cookie_jar_path: Path to the cookies file.
        @return: The resulting response object and the session object.
        """

        data_urlencoded = ""
        if data is not None:
            data_urlencoded = self.recursive_urlencode(data)

        session = SslHelper.custom_requests_session(
            self.opts.skip_cert_verify, self.opts.allow_insecure_ssl, self.opts.use_all_ciphers
        )
        if cookie_jar_path is not None:
            session.cookies = MoodleDLCookieJar(cookie_jar_path)

            if os.path.exists(cookie_jar_path):
                session.cookies.load(ignore_discard=True, ignore_expires=True)
        try:
            response = session.post(
                url, data=data_urlencoded, headers=self.RQ_HEADER, timeout=60, allow_redirects=False
            )
        except RequestException as error:
            self.log_failed_request(url, data)
            raise ConnectionError(f"Connection error: {describe_error(error)}") from None

        if cookie_jar_path is not None:
            for cookie in session.cookies:
                cookie.expires = 2147483647

            session.cookies.save(ignore_discard=True, ignore_expires=True)

        return response, session

    def get_URL(self, url: str, cookie_jar_path: str = None):
        """
        Sends a GET request to a specific URL of the Moodle system, including additional cookies
        (cookies are updated after the request). Raises MoodlePageRefusedError if the URL or a redirect leads to a
        page that can log a view.
        @param url: The url to which the request is sent. (the moodle base url is not added to the given URL)
        @param cookie_jar_path: The optional cookies to add to the request
        @return: The resulting Response object.
        """

        session = SslHelper.custom_requests_session(
            self.opts.skip_cert_verify, self.opts.allow_insecure_ssl, self.opts.use_all_ciphers
        )
        if cookie_jar_path is not None:
            session.cookies = MoodleDLCookieJar(cookie_jar_path)

            if os.path.exists(cookie_jar_path):
                session.cookies.load(ignore_discard=True, ignore_expires=True)
            session.cookies = session.cookies
        guard = MoodlePageGuard(self.moodle_url)

        def check_redirect(response, **_):
            if response.is_redirect:
                target = _fix_target(response)
                guard.check(target)
                # The cookies themselves know their host, but not every one of them asks for encryption.
                self._refuse_to_give_up_encryption(response.url, target)

        guard.check(url)
        try:
            response = session.get(url, headers=self.RQ_HEADER, timeout=60, hooks={'response': check_redirect})
        except RequestException as error:
            self.log_failed_request(url, None)
            raise ConnectionError(f"Connection error: {describe_error(error)}") from None

        if cookie_jar_path is not None:
            session.cookies.save(ignore_discard=True, ignore_expires=True)

        return response, session

    def offers(self, function: str) -> bool:
        "Whether the Moodle says that it has this web service function"
        return self.offered_functions is not None and function in self.offered_functions

    def lacks(self, function: str) -> bool:
        "Whether the Moodle says that it does not have this web service function"
        return self.offered_functions is not None and function not in self.offered_functions

    def lacks_activity_type(self, mod_name: str) -> bool:
        "Whether the Moodle says that it has no web service function of this type of activity"
        return self.offered_functions is not None and not any(
            function.startswith(f'mod_{mod_name}_') for function in self.offered_functions
        )

    def _report_if_not_offered(self, function: str) -> None:
        if not self.lacks(function) or function in self._reported_functions:
            return
        self._reported_functions.add(function)
        logging.warning(
            'The Moodle does not offer the function %s to apps, so something can be missing in this run', function
        )

    async def async_post(
        self,
        function: str,
        data: dict[str, str] = None,
        timeout: int = CALL_TIMEOUT_SECONDS,
        most_tries_without_answer: int | None = None,
    ) -> dict:
        """
        Sends async a POST request to the REST endpoint of the Moodle system
        @param function: The Web service function to be called.
        @param data: The optional data is added to the POST body.
        @param most_tries_without_answer: See async_post_with_server_time()
        @return: The JSON response returned by the Moodle system, already checked for errors..
        """
        answer, _ = await self.async_post_with_server_time(
            function, data, timeout, most_tries_without_answer=most_tries_without_answer
        )
        return answer

    async def async_post_with_server_time(
        self,
        function: str,
        data: dict[str, str] = None,
        timeout: int = CALL_TIMEOUT_SECONDS,
        on_start: Callable[[], None] = lambda: None,
        is_sent_only_once: bool = False,
        most_tries_without_answer: int | None = None,
    ) -> tuple[dict, int | None]:
        """
        Like async_post(), and also returns when the server answered (Unix seconds of its own clock), None if the
        server does not say it.
        @param on_start: Is called when the request is sent. Before that, it can wait for other requests. If it
            raises an exception, nothing is sent.
        @param is_sent_only_once: For a call that could change something. It is never repeated and follows no redirect.
            on_start is called a second time when the connection is open, right before the first byte is sent.
        @param most_tries_without_answer: Each one can take until the time limit. None for the usual number. A Moodle
            that says that it is overloaded is still asked as often as usual.
        """

        if self.token is None:
            raise ValueError('The required token is not set!')

        self._report_if_not_offered(function)
        data = self._get_POST_DATA(function, self.token, data)
        data_urlencoded = self.recursive_urlencode(data)
        url = self._get_REST_POST_URL(self.url_base, function)

        error_ctr = 0
        max_tries = 1 if is_sent_only_once else self.MAX_RETRIES
        trace_config = aiohttp.TraceConfig()
        trace_config.on_request_redirect.append(self._check_redirect_of_call)
        if is_sent_only_once:

            async def check_again(*_) -> None:
                on_start()

            # Despite its name, aiohttp calls it before it sends the headers.
            trace_config.on_request_headers_sent.append(check_again)
        async with (
            self.connections.open_session(trace_configs=[trace_config]) as session,
            self.connections.request_slots,
        ):
            on_start()
            while error_ctr < max_tries:
                try:
                    async with session.request(
                        'POST',
                        url,
                        data=data_urlencoded,
                        headers=self.RQ_HEADER,
                        timeout=timeout,
                        raise_for_status=True,
                        # HttpSession sends a request again if its kept connection was dead.
                        on_new_connection=is_sent_only_once,
                        allow_redirects=not is_sent_only_once,
                    ) as resp:
                        resp_json = replace_lone_surrogates(await resp.json())
                        server_time = self._parse_server_time(resp.headers.get('Date'))
                    self.check_json_for_moodle_error(resp_json, url, data)
                    break
                except (
                    aiohttp.client_exceptions.ClientError,
                    asyncio.exceptions.TimeoutError,
                    OSError,
                    ValueError,
                    RetryableRequestError,
                ) as req_err:
                    if isinstance(req_err, aiohttp.ContentTypeError):
                        raise NoWebServiceError() from None
                    is_bad_status = isinstance(req_err, aiohttp.ClientResponseError)
                    if is_bad_status and req_err.status not in self.RETRYABLE_STATUSES:
                        raise BadStatusError(req_err.status, url) from None

                    error_ctr += 1
                    is_overload = isinstance(req_err, RetryableRequestError) or (
                        is_bad_status and req_err.status == HTTPStatus.TOO_MANY_REQUESTS
                    )
                    is_given_up = (
                        most_tries_without_answer is not None
                        and error_ctr >= most_tries_without_answer
                        and not is_overload
                    )
                    if error_ctr < max_tries and not is_given_up:
                        logging.debug(
                            "The %sth connection error occurred, retrying. %s", error_ctr, describe_error(req_err)
                        )
                        await asyncio.sleep(1)
                        continue
                    if is_bad_status:
                        raise BadStatusError(req_err.status, url) from None
                    if isinstance(req_err, json.JSONDecodeError):
                        raise NoWebServiceError() from None
                    if isinstance(req_err, RetryableRequestError):
                        raise BusyMoodleError(str(req_err)) from None
                    raise ConnectionError(f"Connection error: {describe_error(req_err)}") from None

        self.log_response(function, data, str(resp.url), resp_json)
        return resp_json, server_time

    @staticmethod
    def _parse_server_time(date_header: str | None) -> int | None:
        try:
            date = parsedate_to_datetime(date_header)
            # Python would read a time without a zone in the zone of this computer.
            return int(date.timestamp()) if date.tzinfo is not None else None
        except (TypeError, ValueError, OverflowError):
            return None

    def post(self, function: str, data: dict[str, str] = None, timeout: int = 60) -> dict:
        """
        Sends a POST request to the REST endpoint of the Moodle system
        @param function: The Web service function to be called.
        @param data: The optional data is added to the POST body.
        @return: The JSON response returned by the Moodle system, already checked for errors..
        """

        if self.token is None:
            raise ValueError('The required Token is not set!')

        self._report_if_not_offered(function)
        data = self._get_POST_DATA(function, self.token, data)
        data_urlencoded = self.recursive_urlencode(data)
        url = self._get_REST_POST_URL(self.url_base, function)

        session = SslHelper.custom_requests_session(
            self.opts.skip_cert_verify, self.opts.allow_insecure_ssl, self.opts.use_all_ciphers
        )
        error_ctr = 0
        while error_ctr <= self.MAX_RETRIES:
            try:
                response = session.post(
                    url,
                    data=data_urlencoded,
                    headers=self.RQ_HEADER,
                    timeout=timeout,
                    hooks={'response': self._check_redirect_of_login},
                )
                json_result = self._initial_parse(response, url, data)
                break
            except RetryableRequestError as req_err:
                error_ctr += 1
                if error_ctr < self.MAX_RETRIES:
                    logging.debug(
                        "Retryable Moodle error (attempt %s), retrying. %s", error_ctr, describe_error(req_err)
                    )
                    sleep(1)
                    continue
                raise
            except (requests.ConnectionError, requests.Timeout) as req_err:
                # We treat requests.ConnectionErrors here specially, since they normally mean,
                # that something went wrong, which could be fixed by a restart.
                error_ctr += 1
                if error_ctr < self.MAX_RETRIES:
                    logging.debug(
                        "The %sth Connection Error occurred, retrying. %s", error_ctr, describe_error(req_err)
                    )
                    sleep(1)
                    continue
                raise ConnectionError(f"Connection error: {describe_error(req_err)}") from None
            except RequestException as req_err:
                raise ConnectionError(f"Connection error: {describe_error(req_err)}") from None

        self.log_response(function, data, response.url, json_result)

        return json_result

    def log_response(self, function: str, data: dict[str, str], url: str, json_result: dict):
        if self.opts.log_responses and function not in ['tool_mobile_get_autologin_key']:
            with open(self.log_responses_to, 'a', encoding='utf-8') as response_log_file:
                response_log_file.write(f'URL: {censor(url)}\n')
                response_log_file.write(f'Function: {function}\n\n')
                response_log_file.write(f'Data: {censor_fields(data, _SECRET_FIELDS_OF_REQUESTS)}\n\n')
                response_log_file.write(json.dumps(censor_fields(json_result), indent=4, ensure_ascii=False))
                response_log_file.write('\n\n\n')

    @staticmethod
    def _get_REST_POST_URL(url_base: str, function: str) -> str:
        """
        Generates an URL for a REST-POST request
        @params: The necessary parameters for a REST URL
        @return: A formatted URL
        """
        url = f'{url_base}webservice/rest/server.php?moodlewsrestformat=json&wsfunction={function}'

        return url

    @staticmethod
    def _get_POST_DATA(function: str, token: str, data_obj: str) -> str:
        """
        Generates the data for a REST-POST request
        @params: The necessary parameters for a REST URL
        @return: A URL-encoded data string
        """
        data = {'moodlewssettingfilter': 'true', 'moodlewssettingfileurl': 'true'}

        if data_obj is not None:
            data.update(data_obj)

        data.update({'wsfunction': function, 'wstoken': token})

        return data

    def get_login(self, data: dict[str, str]) -> object:
        """
        Sends a POST request to the login endpoint of the Moodle system to
        obtain a token in JSON format.
        @param data: The data is inserted into the Post-Body as arguments. This
        should contain the login data.
        @return: The JSON response returned by the Moodle System, already
        checked for errors.
        """
        session = SslHelper.custom_requests_session(
            self.opts.skip_cert_verify, self.opts.allow_insecure_ssl, self.opts.use_all_ciphers
        )
        try:
            response = session.post(
                f'{self.url_base}login/token.php',
                data=urllib.parse.urlencode(data),
                headers=self.RQ_HEADER,
                timeout=60,
                hooks={'response': self._check_redirect_of_login},
            )
        except RequestException as error:
            raise ConnectionError(f"Connection error: {describe_error(error)}") from None

        return self._initial_parse(response, f'{self.url_base}login/token.php', data)

    def fetch_public_config(self, most_redirects: int = requests.models.DEFAULT_REDIRECT_LIMIT) -> dict[str, Any]:
        "What Moodle tells everybody about its login. It needs no token."
        function = 'tool_mobile_get_public_config'
        # Moodle takes the arguments of a GET too. Unlike a POST, it arrives unchanged after a redirect.
        query = {'info': function, 'args': json.dumps([{'index': 0, 'methodname': function, 'args': {}}])}
        url = f'{self.url_base}lib/ajax/service-nologin.php'
        response = self._get_without_login(f'{url}?{urllib.parse.urlencode(query)}', most_redirects)
        answers = self._initial_parse(response, url, {})
        answer = answers[0] if isinstance(answers, list) and answers else None
        if not isinstance(answer, dict):
            raise NoWebServiceError()
        if isinstance(answer.get('exception'), dict):
            self.check_json_for_moodle_error({'exception': '', **answer['exception']}, url, {})
        if not isinstance(answer.get('data'), dict):
            raise NoWebServiceError()
        return answer['data']

    def fetch_target(self, page: str) -> str:
        "@return: Where the page leads to, without going there. Empty if it leads nowhere"
        self._get_without_login(self.url_base + page, needs_content=False)
        return self.last_target

    def has_web_service(self) -> bool:
        "Whether a Moodle answers there. It complains about the missing token."
        try:
            answer = self._get_without_login(
                f'{self.url_base}webservice/rest/server.php?moodlewsrestformat=json'
            ).json()
        except (ConnectionError, ValueError, RecursionError):
            return False
        return isinstance(answer, dict) and isinstance(answer.get('errorcode'), str) and answer['errorcode'] != ''

    def _get_without_login(self, url: str, most_redirects: int = 0, needs_content: bool = True) -> requests.Response:
        "Any server can be asked, so its answer is read only up to a limit."
        self.sent_requests, self.last_target = 1, ''
        session = SslHelper.custom_requests_session(
            self.opts.skip_cert_verify, self.opts.allow_insecure_ssl, self.opts.use_all_ciphers
        )
        # requests also counts a redirect that it does not follow.
        session.max_redirects = max(1, most_redirects)
        try:
            with session.get(
                url,
                headers=self.RQ_HEADER,
                timeout=_TIMEOUTS_WITHOUT_LOGIN,
                allow_redirects=most_redirects > 0,
                hooks={'response': self._note_redirect},
                stream=True,
            ) as response:
                # The rest of the program takes the content from the response.
                response._content = self._read_with_limit(response) if needs_content else b''
                response._content_consumed = True
                return response
        except TooManyRedirects:
            raise NoWebServiceError() from None
        except LocationValueError:
            # Its text repeats the address.
            raise ConnectionError('Connection error: The address is not valid') from None
        except RequestException as error:
            raise ConnectionError(f"Connection error: {describe_error(error)}") from None
        finally:
            self.sent_requests = min(self.sent_requests, most_redirects + 1)

    @staticmethod
    def _read_with_limit(response: requests.Response) -> bytes:
        content = b''
        for chunk in response.iter_content(_MOST_BYTES_WITHOUT_LOGIN // 10):
            content += chunk
            if len(content) > _MOST_BYTES_WITHOUT_LOGIN:
                raise NoWebServiceError()
        return content

    def _note_redirect(self, response: requests.Response, **_) -> None:
        if not response.is_redirect:
            return
        # Otherwise requests reads its content to the end.
        response.close()
        self.last_target = _fix_target(response)
        self.sent_requests += 1
        self._refuse_to_give_up_encryption(response.url, self.last_target)

    def _check_redirect_of_login(self, response: requests.Response, **_) -> None:
        "Runs before a redirect is followed, also one that would drop the body: the user has to know where it leads."
        if response.is_redirect:
            address = _fix_target(response)
            check_that_login_may_go_to(address, self.moodle_url, response.status_code in _TEMPORARY_REDIRECTS)
            response.status_code = _keep_body(response.status_code)

    async def _check_redirect_of_call(self, _session, _context, params: aiohttp.TraceRequestRedirectParams) -> None:
        "Like _check_redirect_of_login()"
        headers = params.response.headers
        # aiohttp follows both.
        address = find_target_of_redirect(str(params.response.url), headers.get('Location') or headers.get('URI') or '')
        check_that_login_may_go_to(address, self.moodle_url, params.response.status in _TEMPORARY_REDIRECTS)
        params.response.status = _keep_body(params.response.status)

    def _refuse_to_give_up_encryption(self, address: str, target: str) -> None:
        if not self.may_be_unencrypted and address.startswith('https://') and leads_to_http(target):
            raise UnencryptedMoodleError(target)

    @staticmethod
    def _check_response_code(response):
        # Normally Moodle answer with response 200
        if response.status_code != 200:
            raise BadStatusError(response.status_code, response.url, describe_answer(response))

    def _initial_parse(self, response, url: str, data: dict) -> object:
        """
        The first time parsing the result of a REST request.
        It is checked for known errors.
        @param response: The JSON response of the Moodle system
        @return: The parsed JSON object
        """

        self._check_response_code(response)

        # Try to parse the JSON
        try:
            resp_json = replace_lone_surrogates(response.json())
        except ValueError:
            raise NoWebServiceError() from None
        except Exception as error:
            raise RequestRejectedError(
                'An Unexpected Error occurred while trying'
                + ' to parse the json response! Moodle'
                + f' answer: {describe_answer(response)}.\nError: {describe_error(error)}'
            ) from None

        self.check_json_for_moodle_error(resp_json, url, data)
        return resp_json

    def log_failed_request(self, url: str, data: dict):
        logging.debug(
            'Details about the failed request:\nURL: %s\nBody: %s',
            describe_address(url),
            censor_fields(data, _SECRET_FIELDS_OF_REQUESTS),
        )

    def check_json_for_moodle_error(self, resp_json: Any, url: str, data: dict):
        if not isinstance(resp_json, dict):
            return
        error_code = resp_json.get('errorcode')
        error_code = error_code if isinstance(error_code, str) else ''
        if error_code in (UNKNOWN_TOKEN, REFUSED_ACCESS):
            self.has_doubt_about_token = True
        if 'error' in resp_json:
            self.log_failed_request(url, data)
            error_msg = (
                'The Moodle System rejected the Request.'
                + f" Details: {resp_json.get('error', '')} (Error code: {error_code})"
            )
            if error_code in self.RETRYABLE_MOODLE_ERRORS:
                raise RetryableRequestError(error_msg, error_code)
            raise RequestRejectedError(error_msg, error_code)

        if 'exception' in resp_json:
            self.log_failed_request(url, data)
            if error_code == UNKNOWN_TOKEN:
                raise RequestRejectedError(
                    'Your Moodle token has expired.'
                    + ' To create a new one run "moodle-dl -nt -u USERNAME -pw PASSWORD" or "moodle-dl -nt -sso"',
                    error_code,
                )

            error_msg = (
                'The Moodle System rejected the Request.'
                + f" Details: {resp_json.get('exception', '')} (Error code: {error_code},"
                + f" Message: {resp_json.get('message', '')})"
            )
            if error_code in self.RETRYABLE_MOODLE_ERRORS:
                raise RetryableRequestError(error_msg, error_code)
            raise RequestRejectedError(error_msg, error_code)

    @staticmethod
    def recursive_urlencode(data):
        """URL-encode a multidimensional dictionary.
        @param data: the data to be encoded
        @return: the url encoded data
        """

        def recursion(data, base=None):
            if base is None:
                base = []
            pairs = []

            for key, value in data.items():
                new_base = base + [key]
                if hasattr(value, 'values'):
                    pairs += recursion(value, new_base)
                else:
                    new_pair = None
                    if len(new_base) > 1:
                        first = urllib.parse.quote(new_base.pop(0))
                        rest = map(urllib.parse.quote, new_base)
                        new_pair = f"{first}[{']['.join(rest)}]={urllib.parse.quote(str(value))}"
                    else:
                        new_pair = f'{urllib.parse.quote(str(key))}={urllib.parse.quote(str(value))}'
                    pairs.append(new_pair)
            return pairs

        return '&'.join(recursion(data))


class RequestRejectedError(Exception):
    """An Exception which gets thrown if the Moodle-System answered with an
    Error to our Request"""

    def __init__(self, message: str, error_code: str = ''):
        "@param error_code: The error code of Moodle, empty if the answer has none"
        super().__init__(message)
        self.error_code = error_code


class NoWebServiceError(ConnectionError):
    "The answer is no JSON, so the web service for apps is switched off or blocked."

    def __init__(self):
        super().__init__('The Moodle Mobile API does not appear to be available at this time.')


class BusyMoodleError(ConnectionError):
    "Moodle answered every try with an error that passes by itself."


class BadStatusError(ConnectionError):
    "The answer has an HTTP status that Moodle never sends with an answer of a web service."

    def __init__(self, status: int, url: str, answer: str = ''):
        "@param answer: What describe_answer() says about it"
        text = f'The server answered with the HTTP status {status}. Address: {describe_address(url)}'
        super().__init__(f'{text}. Answer: {answer}' if answer else text)
        self.status = status


class RetryableRequestError(RequestRejectedError):
    """A Moodle error that is transient and should be retried."""
