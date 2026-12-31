import logging
import os
from http.cookiejar import LoadError

from requests.exceptions import InvalidURL

from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_error
from moodle_dl.moodle.cookie_file import remove_cookies_of
from moodle_dl.moodle.hosts import is_same_account
from moodle_dl.moodle.login_guard import RefusedRedirectError, UnencryptedMoodleError, check_that_login_may_go_to
from moodle_dl.moodle.page_guard import LOGIN_CHECK_PAGE, MoodlePageRefusedError
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError
from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import PathTools as PT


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
        except (MoodlePageRefusedError, UnencryptedMoodleError) as err:
            logging.debug('The cookies are not valid, Moodle redirected the test: %s', err)
            return False

        response_text = response.text

        if response_text.find('login/logout.php') >= 0:
            return True
        return False

    def check_and_fetch_cookies(self, privatetoken: str, userid: str) -> bool:
        "Return whether there is a valid cookie. A problem with it is logged and never stops the run."
        try:
            has_valid_cookies = self._check_and_fetch_cookies(privatetoken, userid)
        except OSError as err:
            logging.warning('The Moodle cookie could not be checked or fetched: %s', err)
            has_valid_cookies = False
        # Only after the last write, because a logout looks for cookies once more after it has changed the config.
        if self._has_login_ended(userid):
            self._remove_own_cookies()
            return False
        return has_valid_cookies

    def _has_login_ended(self, userid: int) -> bool:
        "A logout, or a login of another account, in another thread or program. A new token alone is none."
        saved = self.config.load_login_from_disk()
        if saved is None:
            return False
        site, token, saved_userid = saved
        if token == self.client.token:
            return False
        is_logged_in_again = (
            token and site is not None and is_same_account(site, saved_userid, self.client.moodle_url, userid)
        )
        return not is_logged_in_again

    def _remove_own_cookies(self) -> None:
        logging.info('The login of this run has ended, so its Moodle cookies are removed.')
        try:
            remove_cookies_of(self.client.moodle_url, self.config.get_misc_files_path())
        except OSError as err:
            logging.error('The Moodle cookies could not be removed: %s', err)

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

        address = autologin_key.get('autologinurl') if isinstance(autologin_key, dict) else None
        if not isinstance(address, str) or not address:
            logging.debug('Failed to download autologin key!')
            return False

        # The key opens the account. Cookies of another server would not help, because this one does not get them.
        try:
            check_that_login_may_go_to(address, self.client.moodle_url)
        except (RefusedRedirectError, InvalidURL) as err:
            logging.warning('No Moodle cookies are fetched: %s', describe_error(err))
            return False

        logging.info('Downloading cookies')

        post_data = {'key': autologin_key.get('key', ''), 'userid': userid}
        self.client.post_URL(address, post_data, self.cookies_path)
        # Before the slow test, because nobody removes the cookie if the program ends during it.
        if self._has_login_ended(userid):
            self._remove_own_cookies()
            return False

        if self.test_cookies():
            return True

        logging.debug('Failed to generate cookies!')
        return False
