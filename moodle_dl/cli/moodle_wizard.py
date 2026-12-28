import sys
from getpass import getpass

from moodle_dl.config import ConfigHelper
from moodle_dl.core.login import NoTokenInAnswerError, log_in_with_password, log_in_with_sso_answer, save_login
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestRejectedError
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
            Log.warning('Please use the Chrome browser for the following procedure')
            print('1. Log into your Moodle Account')
            print('2. Open the developer console (press F12) and go to the Network tab')
            print('3. Then visit the following URL in the same browser tab you have logged in:')

            print(
                moodle_url.url_base
                + 'admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=12345&urlscheme=moodledl'
            )
            print()
            print(
                'If you open the link, no web page should load, instead an error will occur.'
                + ' In the Network tab of the developer console you opened before there should be an error entry.'
            )

            print('The script expects a URL that looks something like this:')
            Log.info('moodledl://token=$apptoken')
            print(
                ' Where $apptoken looks random and "moodledl" can also be a different url scheme '
                + ' like "moodlemobile". In reality $apptoken is a Base64 string containing the token to access moodle.'
            )

            print(
                '4. Copy the link address of the website that could not be loaded'
                + ' (right click the list entry, then click on Copy, then click on copy link address)'
            )

            token_address = input('Then insert the link address here:   ')

            try:
                log_in_with_sso_answer(self.session, moodle_url, token_address)
            except NoTokenInAnswerError:
                raise ValueError('Invalid URL!') from None

        Log.success('Token successfully saved!')
