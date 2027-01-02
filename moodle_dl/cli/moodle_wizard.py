import sqlite3
import sys
from collections.abc import Callable
from dataclasses import replace
from getpass import getpass
from typing import NoReturn, TextIO

from moodle_dl.cli.prompts import Cutie
from moodle_dl.config import ConfigHelper
from moodle_dl.core.errors import LoggedOutError, LoginNeededError, RefusedRedirectError, RequestRejectedError
from moodle_dl.core.login import (
    CheckedLogin,
    OldCookiesError,
    RefusedTokenError,
    check_password,
    check_token,
    find_former_moodle,
    has_another_user_id,
    is_of_another_account,
    leads_to_login,
    log_out,
    save_checked_login,
)
from moodle_dl.core.login_ways import LoginWay, find_login_ways
from moodle_dl.core.moved_moodle import name_both, read_former_address
from moodle_dl.core.public_settings import IdentityProvider
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import SiteCheck, SiteCheckError, SiteCheckKind, check_site
from moodle_dl.core.web_login import WebAnswerError, WebLogin, check_web_answer, start_web_login
from moodle_dl.error_text import describe_error
from moodle_dl.types import MoodleDlOpts, MoodleURL
from moodle_dl.utils import Log

# Where no address can be typed
_DECIDE_IN_A_TERMINAL = 'To decide that, run moodle-dl --new-token once in a terminal.'

# Nobody may see the question, for example in a console of the task planner of Windows, and the run holds the
# lock of the folder while it asks.
_MINUTES_TO_ANSWER = 2

_FAILURES_OF_A_LOGIN = (RequestRejectedError, RefusedRedirectError, ValueError, RuntimeError, ConnectionError)


def _is_terminal() -> bool:
    # A program without an input has None here.
    return all(stream is not None and stream.isatty() and _is_console(stream) for stream in (sys.stdin, sys.stdout))


def _is_console(stream: TextIO) -> bool:
    "On Windows, isatty() is true for every device, also for NUL."
    if sys.platform != 'win32':
        return True
    import ctypes
    import msvcrt
    from ctypes import wintypes

    get_console_mode = ctypes.WinDLL('kernel32').GetConsoleMode
    get_console_mode.argtypes = [wintypes.HANDLE, wintypes.LPDWORD]
    mode = wintypes.DWORD()
    return bool(get_console_mode(msvcrt.get_osfhandle(stream.fileno()), ctypes.byref(mode)))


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
        # Of the option --moodle-moved-from
        self.former_address: MoodleURL | None = None

    def interactively_acquire_token(self, use_stored_url: bool = False) -> None:
        try:
            self._interactively_log_in(use_stored_url)
        except EOFError:
            message = 'The login has ended, because an answer is missing.'
            if not _is_terminal():
                message += ' Without a terminal, use --username and --password, or --token.'
            _end_with_error(message)

    def _interactively_log_in(self, use_stored_url: bool) -> None:
        site_check = self._check_saved_address() if use_stored_url else self._interactively_find_moodle()
        host = site_check.host
        Log.info(f'Found: {site_check.name}, {host}' if site_check.name != host else f'Found: {host}')

        if self.opts.moodle_moved_from is not None:
            try:
                self.former_address = read_former_address(self.session, self.opts.moodle_moved_from, site_check.site)
            except (ValueError, sqlite3.Error) as error:
                _end_with_error(describe_error(error))
        if self.opts.token is not None:
            self._save_given_token(site_check)
        elif self.opts.sso:
            self._interactively_log_in_on_a_web_page(site_check)
        elif self.opts.username is not None or self.opts.password is not None or not _is_terminal():
            self._interactively_log_in_with_password(site_check)
        else:
            self._interactively_choose_a_way(site_check)
        Log.success('Token successfully saved!')

    def log_in_again(self, reason: LoginNeededError) -> bool:
        """
        After a run has ended because of its login. A No to a question of the login itself ends the program.
        @return: Whether the run can go on. Without a terminal, nobody is asked. No answer is a No.
        """
        if not _is_terminal():
            return False
        if isinstance(reason, RefusedRedirectError):
            Log.warning(f'{reason.explanation} Your files and settings stay.')
        elif isinstance(reason, LoggedOutError):
            Log.warning('Nobody is logged in any more. Your files and settings stay.')
        else:
            Log.warning('Your login has expired. That is normal after some weeks. Your files and settings stay.')
        question = f'Log in again now? This question waits {_MINUTES_TO_ANSWER} minutes.'
        if not Cutie.prompt_yes_or_no(question, default_is_yes=True, seconds_to_answer=_MINUTES_TO_ANSWER * 60):
            return False
        self.interactively_acquire_token(use_stored_url=True)
        return True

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
            Log.info('You were not logged in.')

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

    def _interactively_choose_a_way(self, site_check: SiteCheck) -> None:
        if not site_check.are_ways_known:
            Log.info('This Moodle does not say how you can log in. Try what you do in the browser.')
        ways = self._name_ways(site_check)
        chosen = 0
        while True:
            print('How do you want to log in?')
            chosen = Cutie.select([name for name, _ in ways], selected_index=chosen)
            try:
                ways[chosen][1]()
                return
            except OldCookiesError as error:
                _end_with_error(describe_error(error))
            except WebAnswerError as error:
                Log.error(f'{describe_error(error)} Nothing was saved. Copy the link with a right click.')
            except _FAILURES_OF_A_LOGIN as error:
                Log.error(self._explain_failure(error, is_asked_again=True))

    def _name_ways(self, site_check: SiteCheck) -> list[tuple[str, Callable[[], None]]]:
        "In the order of the window. The login page needs the normal browser here, so both are one way."
        ways = find_login_ways(site_check)
        named = []
        for way in dict.fromkeys(
            LoginWay.NORMAL_BROWSER if way is LoginWay.LOGIN_PAGE else way for way in (*ways.usual, *ways.others)
        ):
            if way is LoginWay.PROVIDER:
                for provider in site_check.providers:
                    named.append(
                        (
                            f'Log in with {provider.name}',
                            lambda provider=provider: self._log_in_on_a_web_page(site_check, provider),
                        )
                    )
            elif way is LoginWay.PASSWORD:
                named.append(
                    ('Log in with user name and password', lambda: self._log_in_with_password(site_check, may_ask=True))
                )
            elif way is LoginWay.NORMAL_BROWSER:
                named.append(('Log in with my normal browser', lambda: self._log_in_on_a_web_page(site_check)))
            else:
                named.append(
                    (
                        'Log in with a token (only if you already have a key for the Moodle app)',
                        lambda: self._log_in_with_typed_token(site_check),
                    )
                )
        return named

    def _interactively_log_in_with_password(self, site_check: SiteCheck) -> None:
        is_automated = self.opts.username is not None and self.opts.password is not None
        is_asked_again = not is_automated and _is_terminal()
        while True:
            try:
                self._log_in_with_password(site_check, may_ask=not is_automated)
                return
            except OldCookiesError as error:
                _end_with_error(describe_error(error))
            except _FAILURES_OF_A_LOGIN as error:
                explanation = self._explain_failure(error, is_asked_again)
                if not is_asked_again:
                    _end_with_error(explanation)
                Log.error(explanation)

    @staticmethod
    def _explain_failure(error: Exception, is_asked_again: bool) -> str:
        request = ' Please try again.' if is_asked_again else ''
        if isinstance(error, RequestRejectedError):
            return f'Login Failed! ({describe_error(error)}){request}'
        if isinstance(error, RefusedRedirectError):
            return f'{error.explanation} Check the address.'
        if isinstance(error, (RefusedTokenError, ConnectionError)):
            return describe_error(error)
        return f'Error while communicating with the Moodle System! ({describe_error(error)}){request}'

    def _log_in_with_password(self, site_check: SiteCheck, may_ask: bool) -> None:
        username, password = self.opts.username, self.opts.password
        if username is None or password is None:
            print('[The following Credentials are not saved, it is only used temporarily to generate a login token.]')
        if username is None:
            username = input('Username for Moodle:   ')
        if password is None:
            password = getpass('Password for Moodle [no output]:   ')
        self._save(check_password(self.session, site_check.site, username, password), may_ask)

    def _log_in_with_typed_token(self, site_check: SiteCheck) -> None:
        token = getpass('Token [no output]:   ').strip()
        private_token = getpass('Private token, optional [no output]:   ').strip() or None
        self._save(check_token(self.session, site_check.site, token, private_token), may_ask=True)

    def _save_given_token(self, site_check: SiteCheck) -> None:
        try:
            self._save(check_token(self.session, site_check.site, self.opts.token), may_ask=False)
        except (OldCookiesError, *_FAILURES_OF_A_LOGIN) as error:
            _end_with_error(describe_error(error))

    def _save(self, login: CheckedLogin, may_ask: bool) -> None:
        "@param may_ask: Scripts must not stop, so they only get a warning."
        former_site = find_former_moodle(self.session, login)
        if self.former_address is not None:
            if has_another_user_id(self.session, login):
                _end_with_error(
                    'The files in this folder are from another account. Nothing was changed. Use another folder with'
                    ' --path, or log in without --moodle-moved-from.'
                )
            login = replace(login, moved_from=self.former_address)
        elif former_site is not None:
            login = self._ask_about_former_moodle(login, former_site, may_ask and _is_terminal())
        elif is_of_another_account(self.session, login):
            self._warn_of_another_account(login, may_ask and _is_terminal())
        save_checked_login(self.session, login)

    def _ask_about_former_moodle(self, login: CheckedLogin, former_site: MoodleURL, is_question: bool) -> CheckedLogin:
        old, new = name_both(former_site, login.site)
        if not is_question:
            Log.warning(
                f'The files in this folder are from {old}, and this login is at {new}. If your Moodle has only moved,'
                f' run Moodle-DL once with --moodle-moved-from {former_site.url_for_links} before the next run.'
                ' Otherwise things that you already have can arrive once more. For another Moodle, use another folder'
                ' with --path.'
            )
            return login
        hint = (
            ' The old address already leads to the new one.' if leads_to_login(self.session, former_site, login) else ''
        )
        Log.warning(
            f'The files in this folder are from {old}. Now you are logging in at {new}.{hint}\n'
            'Has your university only given its Moodle a new address? Then Moodle-DL goes on with your files.\n'
            'Is it another Moodle, for example the archive of an old semester? Then better use a folder of its own for'
            ' it with --path, otherwise the files get mixed.'
        )
        print('Has your Moodle moved?')
        answer = Cutie.select(
            [
                'Do not log in, I am not sure',
                'Yes, it has moved: go on with my files',
                'No, this is another Moodle',
            ]
        )
        if answer == 0:
            _end_with_error('Nothing was changed.')
        return replace(login, moved_from=former_site) if answer == 1 else login

    def _warn_of_another_account(self, login: CheckedLogin, is_question: bool) -> None:
        way_out = 'For a second account, use another folder with --path.'
        if not is_question:
            name = f': {login.full_name}' if login.full_name else ''
            Log.warning(
                f'This is another account than before{name}. The folder {self.opts.path} still has the files and the'
                f' choice of courses of the old account. {way_out}'
            )
            return
        name = f' You are now {login.full_name}.' if login.full_name else ''
        Log.warning(
            f'This is another account.{name} The folder {self.opts.path} belongs to another account, with its files and'
            f' its choice of courses. Both would be mixed. {way_out}'
        )
        if not Cutie.prompt_yes_or_no('Use this account?'):
            _end_with_error('Nothing was changed.')

    def _interactively_log_in_on_a_web_page(self, site_check: SiteCheck) -> None:
        try:
            self._log_in_on_a_web_page(site_check)
        except OldCookiesError as error:
            _end_with_error(describe_error(error))
        except WebAnswerError as error:
            _end_with_error(
                f'{describe_error(error)} Nothing was saved. Start again and copy the link with a right click.'
            )
        except _FAILURES_OF_A_LOGIN as error:
            _end_with_error(f'The login is not possible. ({describe_error(error)})')

    def _log_in_on_a_web_page(self, site_check: SiteCheck, provider: IdentityProvider | None = None) -> None:
        web_login = start_web_login(site_check, provider)
        self._explain_web_login(web_login)
        answer = getpass('Paste the address of the link here [no output]:   ')
        self._save(check_web_answer(self.session, web_login, answer), may_ask=True)
        web_login.end()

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
