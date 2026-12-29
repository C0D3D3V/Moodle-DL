import sys
from getpass import getpass
from typing import NoReturn

from moodle_dl.cli.prompts import Cutie
from moodle_dl.config import ConfigHelper
from moodle_dl.core.login import OldCookiesError, RefusedTokenError, log_in_with_password, log_out, save_login
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import SiteCheck, SiteCheckError, SiteCheckKind, check_site
from moodle_dl.core.web_login import WebAnswerError, WebLogin, log_in_with_web_answer, start_web_login
from moodle_dl.error_text import describe_error
from moodle_dl.moodle.request_helper import RequestRejectedError, UnencryptedMoodleError
from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import Log

# Where no address can be typed
_DECIDE_IN_A_TERMINAL = 'To decide that, run moodle-dl --new-token once in a terminal.'


def _is_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _end_with_error(text: str) -> NoReturn:
    Log.error(text)
    sys.exit(1)


def _ask_to_go_on(warning: SiteCheckError, question: str, way_without_a_terminal: str) -> None:
    text = describe_error(warning)
    if not _is_terminal():
        _end_with_error(f'{text} {way_without_a_terminal}')
    Log.warning(text)
    if not Cutie.prompt_yes_or_no(question):
        _end_with_error('Nothing was changed.')


class MoodleWizard:
    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts):
        self.config = config
        self.opts = opts
        self.session = Session(opts, config)

    def interactively_acquire_token(self, use_stored_url: bool = False) -> None:
        site_check = self._check_saved_address() if use_stored_url else self._interactively_find_moodle()
        host = site_check.host
        Log.info(f'Found: {site_check.name}, {host}' if site_check.name != host else f'Found: {host}')

        if self.opts.token is not None:
            self._save_given_token(site_check)
        elif self.opts.sso:
            self._interactively_log_in_on_a_web_page(site_check)
        else:
            self._interactively_log_in_with_password(site_check)
        Log.success('Token successfully saved!')

    def log_out(self) -> None:
        try:
            was_logged_in = log_out(self.session)
        except OSError as error:
            _end_with_error(
                'You are still logged in. The login could not be removed from this computer: ' + describe_error(error)
            )
        if was_logged_in:
            Log.success('You are logged out. Your files and settings stay on this computer.')
        else:
            Log.info('You were not logged in. Nothing was changed.')

    def _check_saved_address(self) -> SiteCheck:
        saved = self.config.get_moodle_URL()
        try:
            return self._check_address(saved.url_base, allow_http=saved.use_http, is_saved=True)
        except SiteCheckError as error:
            _end_with_error(describe_error(error))

    def _interactively_find_moodle(self) -> SiteCheck:
        while True:
            address = input('URL of Moodle:   ')
            # Without a terminal nobody can be asked, and http:// was typed on purpose.
            allow_http = not _is_terminal() and address.strip().lower().startswith('http://')
            try:
                return self._check_address(address, allow_http)
            except SiteCheckError as error:
                if not _is_terminal():
                    _end_with_error(describe_error(error))
                Log.error(describe_error(error))

    def _check_address(self, address: str, allow_http: bool, is_saved: bool = False) -> SiteCheck:
        "Asks the user about everything that he has to decide. A No ends the program."
        while True:
            try:
                return check_site(self.session, address, allow_http=allow_http)
            except SiteCheckError as error:
                if error.kind is SiteCheckKind.ONLY_HTTP:
                    way_on = 'To accept that, begin the address with http://.'
                    _ask_to_go_on(error, 'Continue without encryption?', _DECIDE_IN_A_TERMINAL if is_saved else way_on)
                    allow_http = True
                elif error.kind is SiteCheckKind.OTHER_ADDRESS:
                    way_on = 'If you know it, use this address.'
                    _ask_to_go_on(error, 'Continue?', _DECIDE_IN_A_TERMINAL if is_saved else way_on)
                    # The first answer was not about this address.
                    address, allow_http = error.address, False
                else:
                    raise

    def _interactively_log_in_with_password(self, site_check: SiteCheck) -> None:
        is_automated = self.opts.username is not None and self.opts.password is not None
        if not is_automated:
            print('[The following Credentials are not saved, it is only used temporarily to generate a login token.]')

        while True:
            username = self.opts.username
            if username is None:
                username = input('Username for Moodle:   ')
            password = self.opts.password
            if password is None:
                password = getpass('Password for Moodle [no output]:   ')

            try:
                log_in_with_password(self.session, site_check.site, username, password)
                return
            except OldCookiesError as error:
                _end_with_error(describe_error(error))
            except RequestRejectedError as error:
                Log.error(f'Login Failed! ({describe_error(error)}) Please try again.')
            except (UnencryptedMoodleError, RefusedTokenError, ConnectionError) as error:
                Log.error(describe_error(error))
            except (ValueError, RuntimeError) as error:
                Log.error(
                    f'Error while communicating with the Moodle System! ({describe_error(error)}) Please try again.'
                )
            if is_automated:
                sys.exit(1)

    def _save_given_token(self, site_check: SiteCheck) -> None:
        try:
            save_login(self.session, site_check.site, self.opts.token)
        except (OldCookiesError, RequestRejectedError, ValueError, RuntimeError, ConnectionError) as error:
            _end_with_error(describe_error(error))

    def _interactively_log_in_on_a_web_page(self, site_check: SiteCheck) -> None:
        try:
            web_login = start_web_login(site_check)
            self._explain_web_login(web_login)
            answer = getpass('Paste the address of the link here [no output]:   ')
            log_in_with_web_answer(self.session, web_login, answer)
        except OldCookiesError as error:
            _end_with_error(describe_error(error))
        except WebAnswerError as error:
            _end_with_error(
                f'{describe_error(error)} Nothing was saved. Start again and copy the link with a right click.'
            )
        except (RequestRejectedError, ValueError, RuntimeError, ConnectionError) as error:
            _end_with_error(f'The login is not possible. ({describe_error(error)})')

    @staticmethod
    def _explain_web_login(web_login: WebLogin) -> None:
        print('You log in with your normal browser. It can also run on another computer.')
        print()
        print('1. Open this address in the browser:')
        Log.info(web_login.start_address)
        if web_login.shows_an_error_first:
            print('   This Moodle probably shows an error there ("Plugin not enabled or configured").')
            print('   That is expected. Then open this address in the same tab:')
            Log.info(web_login.login_address)
            print('   If you are already logged in, log out first and begin with the first address again.')
        print('2. Log in as always, also on the page of your university.')
        print('3. At the end, Moodle shows a page with the link "Click here if the app does not open automatically",')
        print('   in the language of your Moodle. The page can also say that a registration was confirmed.')
        print('   If the browser asks whether it may open an app, refuse.')
        print('4. Click on the link with the right mouse button and copy its address. It looks like this:')
        Log.info('moodlemobile://token=...')
        print('   This address is a key to your account. Give it to nobody, and copy something else afterwards.')
        print()
