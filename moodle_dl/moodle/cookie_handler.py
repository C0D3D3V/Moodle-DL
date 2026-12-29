import logging
import os
from http.cookiejar import LoadError
from pathlib import Path
from urllib.parse import urlsplit

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.page_guard import LOGIN_CHECK_PAGE, MoodlePageRefusedError
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError
from moodle_dl.private_file import replace_private_file
from moodle_dl.types import MoodleDlOpts, MoodleURL
from moodle_dl.utils import MoodleDLCookieJar
from moodle_dl.utils import PathTools as PT


def remove_cookies_of(moodle_url: MoodleURL, misc_files_path: str) -> None:
    "Removes every cookie that a browser would send to this Moodle. The user can have added cookies of other sites."
    path = Path(PT.get_cookies_path(misc_files_path))
    if not path.is_file():
        return
    host = urlsplit(moodle_url.url_base).hostname or ''
    if '.' not in host:
        # As http.cookiejar names such a host in the file
        host += '.local'
    # The file is edited by hand, so it can have any bytes.
    lines = path.read_bytes().splitlines(keepends=True)
    others = [line for line in lines if not _is_cookie_for(host, line.decode('utf-8', errors='replace'))]
    if any(line.strip() and not line.lstrip(b'\xef\xbb\xbf').startswith(b'# ') for line in others):
        if others != lines:
            replace_private_file(path, b''.join(others))
    else:
        path.unlink()


def _is_cookie_for(host: str, line: str) -> bool:
    domain, tab, _ = line.removeprefix(MoodleDLCookieJar.HTTPONLY_PREFIX).partition('\t')
    domain = domain.strip().lstrip('.').lower()
    return bool(tab and domain) and f'.{host}'.endswith((f'.{domain}', f'.{domain}.local'))


class CookieHandler:
    """
    Fetches and saves the cookies of Moodle.
    """

    def __init__(self, request_helper: RequestHelper, version: int, config: ConfigHelper, opts: MoodleDlOpts):
        self.client = request_helper
        self.version = version
        self.config = config
        self.opts = opts
        self.cookies_path = PT.get_cookies_path(config.get_misc_files_path())

        self.moodle_test_url = self.client.url_base + LOGIN_CHECK_PAGE

    def fetch_autologin_key(self, privatetoken: str) -> dict[str, str]:
        if self.version < 2016120500:  # 3.2
            return None

        logging.info('Downloading autologin key')

        extra_data = {'privatetoken': privatetoken}

        try:
            autologin_key_result = self.client.post('tool_mobile_get_autologin_key', extra_data)
            return autologin_key_result
        except RequestRejectedError as e:
            logging.debug("Cookie lockout: %s", e)
            return None

    def test_cookies(self) -> bool:
        """
        Test if cookies are valid
        @return: True if valid, False also if the cookie file can not be read
        """
        try:
            return self._is_logged_in_with_cookies()
        except (LoadError, UnicodeDecodeError) as err:
            logging.debug('%s can not be read: %s', self.cookies_path, err)
            return False

    def _is_logged_in_with_cookies(self) -> bool:
        logging.debug('Testing cookies using this URL: %s', self.moodle_test_url)

        try:
            response, _ = self.client.get_URL(self.moodle_test_url, self.cookies_path)
        except MoodlePageRefusedError as err:
            logging.debug('The cookies are not valid, Moodle redirected the test: %s', err)
            return False

        response_text = response.text

        if response_text.find('login/logout.php') >= 0:
            return True
        return False

    def check_and_fetch_cookies(self, privatetoken: str, userid: str) -> bool:
        "Return whether there is a valid cookie. A problem with it is logged and never stops the run."
        try:
            return self._check_and_fetch_cookies(privatetoken, userid)
        except OSError as err:
            logging.warning('The Moodle cookie could not be checked or fetched: %s', err)
            return False

    def _check_and_fetch_cookies(self, privatetoken: str, userid: str) -> bool:
        if os.path.exists(self.cookies_path):
            try:
                has_valid_cookies = self._is_logged_in_with_cookies()
            except (LoadError, UnicodeDecodeError) as err:
                logging.error('No Moodle cookies are fetched, because %s can not be read: %s', self.cookies_path, err)
                return False
            if has_valid_cookies:
                logging.debug('Cookies are still valid')
                return True

            logging.info('Moodle cookie has expired, an attempt is made to generate a new cookie.')

        if privatetoken is None:
            error_msg = (
                'Moodle Cookies are not retrieved because no private token is set.'
                + ' To set a private token, use the `--new-token` option (if necessary also with `--sso`).'
            )
            logging.debug(error_msg)
            return False

        autologin_key = self.fetch_autologin_key(privatetoken)

        if not isinstance(autologin_key, dict) or not autologin_key.get('autologinurl'):
            logging.debug('Failed to download autologin key!')
            return False

        logging.info('Downloading cookies')

        post_data = {'key': autologin_key.get('key', ''), 'userid': userid}
        self.client.post_URL(autologin_key['autologinurl'], post_data, self.cookies_path)

        if self.test_cookies():
            return True

        logging.debug('Failed to generate cookies!')
        return False
