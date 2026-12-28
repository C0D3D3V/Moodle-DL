import sys
from getpass import getpass

from moodle_dl.config import ConfigHelper
from moodle_dl.core.login import log_in_with_password, save_login
from moodle_dl.core.session import Session
from moodle_dl.core.web_login import WebAnswerError, WebLogin, log_in_with_web_answer, start_web_login
from moodle_dl.error_text import describe_error
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestRejectedError, UnencryptedMoodleError
from moodle_dl.types import MoodleDlOpts, MoodleURL
from moodle_dl.utils import Log


class MoodleWizard:
    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts):
        self.config = config
        self.opts = opts
        self.session = Session(opts, config)

    def interactively_acquire_token(self, use_stored_url: bool = False) -> None:
        if self.opts.sso or self.opts.token is not None:
            self.interactively_acquire_sso_token(use_stored_url=use_stored_url)
        else:
            self.interactively_acquire_normal_token(use_stored_url=use_stored_url)

    def interactively_get_moodle_url(self, use_stored_url: bool) -> MoodleURL:
        if use_stored_url:
            return self.config.get_moodle_URL()

        while True:
            moodle_url = input('URL of Moodle:   ')

            if moodle_url.startswith('http://'):
                Log.warning(
                    'Warning: You have entered an insecure URL! Are you sure that the Moodle is'
                    + ' not accessible via `https://`? All your data will be transferred'
                    + ' insecurely! If your Moodle is accessible via `https://`, then run'
                    + ' the process again using `https://` to protect your data.'
                )
            elif not moodle_url.startswith('https://'):
                Log.error('The url of your moodle must start with `https://`')
                continue

            try:
                return MoodleService.parse_moodle_url(moodle_url)
            except ValueError as error:
                Log.error(str(error))

    def interactively_acquire_normal_token(self, use_stored_url: bool = False) -> None:
        """
        Walks the user through executing a login into the Moodle-System to get
        the Token and saves it.
        """

        automated = False
        automatic_run_once = False
        if self.opts.username is not None and self.opts.password is not None:
            automated = True

        if not automated:
            print('[The following Credentials are not saved, it is only used temporarily to generate a login token.]')

        is_logged_in = False
        while not is_logged_in and not automatic_run_once:
            moodle_url = self.interactively_get_moodle_url(use_stored_url)

            if automated:
                automatic_run_once = True

            if self.opts.username is not None:
                moodle_username = self.opts.username
            else:
                moodle_username = input('Username for Moodle:   ')

            if self.opts.password is not None:
                moodle_password = self.opts.password
            else:
                moodle_password = getpass('Password for Moodle [no output]:   ')

            try:
                log_in_with_password(self.session, moodle_url, moodle_username, moodle_password)
                is_logged_in = True

            except RequestRejectedError as error:
                Log.error(f'Login Failed! ({describe_error(error)}) Please try again.')
            except UnencryptedMoodleError as error:
                Log.error(describe_error(error))
            except (ValueError, RuntimeError) as error:
                Log.error(
                    f'Error while communicating with the Moodle System! ({describe_error(error)}) Please try again.'
                )
            except ConnectionError as error:
                Log.error(describe_error(error))

        if not is_logged_in:
            sys.exit(1)

        Log.success('Token successfully saved!')

    def interactively_acquire_sso_token(self, use_stored_url: bool = False) -> None:
        """
        Walks the user through the receiving of a SSO token and saves it.
        """

        moodle_url = self.interactively_get_moodle_url(use_stored_url)

        if self.opts.token is not None:
            save_login(self.session, moodle_url, self.opts.token)
        else:
            try:
                web_login = start_web_login(self.session, moodle_url)
                self._explain_web_login(web_login)
                answer = getpass('Paste the address of the link here [no output]:   ')
                log_in_with_web_answer(self.session, web_login, answer)
            except WebAnswerError as error:
                Log.error(
                    f'{describe_error(error)} Nothing was saved. Start again and copy the link with a right click.'
                )
                sys.exit(1)
            except UnencryptedMoodleError as error:
                Log.error(describe_error(error))
                sys.exit(1)
            except (RequestRejectedError, ValueError, ConnectionError) as error:
                Log.error(f'The login is not possible. ({describe_error(error)})')
                sys.exit(1)

        Log.success('Token successfully saved!')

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
