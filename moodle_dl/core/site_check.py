"""
Finds the Moodle behind an address that a student typed or copied, and what its login offers. The only secret that is
sent is a password for the web server itself, if the address has one, and only to the host that was typed.
Ported from the Moodle app 5.3.0: src/core/services/sites.ts, checkSite() and checkSiteWithProtocol().
"""

import base64
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any

from moodle_dl.core.public_settings import (
    LAUNCH_PAGE,
    IdentityProvider,
    TypeOfLogin,
    find_launch_page,
    is_under_maintenance,
    lets_apps_in,
    read_forgotten_password_url,
    read_maintenance_text,
    read_providers,
    read_site_name,
    read_type_of_login,
    shows_password_form,
)
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.failures import RunFailureKind, classify_failed_run
from moodle_dl.moodle.error_answers import CALLED_BY_ANOTHER_NAME, CODES_OF_MAINTENANCE
from moodle_dl.moodle.hosts import (
    ascii_host,
    host_and_port,
    is_other_server,
    is_same_host,
    is_same_moodle,
    port_of,
    with_or_without_www,
    without_password,
)
from moodle_dl.moodle.login_guard import UnencryptedMoodleError
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
)
from moodle_dl.types import MoodleURL

LOGIN_PAGE = 'login/index.php'
_SCHEME = re.compile(r'[a-z][a-z0-9+.-]*://', re.IGNORECASE)
# Redirects count too.
MOST_REQUESTS = 6
_MOST_FOLDERS = 3
# Of a Moodle that names another one, which names another one and so on
_MOST_ADDRESSES = 3
_TOKEN_ALONE = re.compile('[A-Za-z0-9]{32}|[A-Za-z0-9]{64}')
# Pages of a Moodle that a student can see are in one of these folders, or in a script beside them.
_FOLDERS_OF_MOODLE = frozenset(
    'admin auth availability badges blocks blog cache calendar cohort comment competency contentbank course enrol'
    ' files filter grade group h5p lib local login message mod my notes payment pix portfolio question rating report'
    ' reportbuilder repository rss search tag theme user webservice'.split()
)


@dataclass(frozen=True)
class SiteCheck:
    # The address that the Moodle itself uses
    site: MoodleURL
    # The same as the Moodle writes it, which is a part of its signature
    wwwroot: str
    name: str
    # The user accepts pages without encryption, because the Moodle has no others.
    may_be_unencrypted: bool = False
    # False if only the public settings are blocked. Then all fields below have the values of a new Moodle.
    are_ways_known: bool = True
    type_of_login: TypeOfLogin = TypeOfLogin.APP
    # Below the address of the site
    launch_page: str = LAUNCH_PAGE
    shows_password_form: bool = True
    # Shibboleth or CAS, which only the login page of the Moodle leads to
    has_login_of_the_university: bool = False
    providers: tuple[IdentityProvider, ...] = ()
    # Empty if the Moodle has no page of its own for it
    forgotten_password_url: str = ''

    @property
    def host(self) -> str:
        return host_and_port(self.site)


class SiteCheckKind(Enum):
    NOT_AN_ADDRESS = auto()
    # A token, or an address with one
    KEY_TO_AN_ACCOUNT = auto()
    NOT_REACHABLE = auto()
    CERTIFICATE = auto()
    NO_MOODLE = auto()
    APPS_OFF = auto()
    MAINTENANCE = auto()
    SERVER_PROBLEM = auto()
    # The user has to decide about these two. Until then nothing else may be sent.
    OTHER_ADDRESS = auto()
    ONLY_HTTP = auto()


class SiteCheckError(Exception):
    _TEXTS = {
        SiteCheckKind.NOT_AN_ADDRESS: 'This is not an address of a Moodle. Copy it from your browser.',
        SiteCheckKind.KEY_TO_AN_ACCOUNT: (
            'This is a key to your account and not an address. Show it to nobody. Enter the address of your Moodle'
            ' here.'
        ),
        SiteCheckKind.NOT_REACHABLE: 'Nothing answers at this address. Check the address and your internet connection.',
        SiteCheckKind.CERTIFICATE: 'The connection to this Moodle is not safe: its certificate is not valid.',
        SiteCheckKind.NO_MOODLE: 'A website answers at this address, but it is not a Moodle that allows apps.',
        SiteCheckKind.APPS_OFF: 'This Moodle does not let apps in, so Moodle-DL can not log in either.',
        SiteCheckKind.MAINTENANCE: 'This Moodle is under maintenance. Try again later.',
        SiteCheckKind.SERVER_PROBLEM: 'Moodle has a problem at the moment. Try again later.',
        SiteCheckKind.OTHER_ADDRESS: (
            'This Moodle has another address than the one you entered: {host}. Go on only if you know it.'
        ),
        SiteCheckKind.ONLY_HTTP: (
            'This Moodle does not encrypt the connection. Others in the same network could read your password.'
            ' Nothing has been sent yet.'
        ),
    }

    def __init__(self, kind: SiteCheckKind, details: str = '', address: str = '', host: str = ''):
        """
        @param details: A technical text, or for MAINTENANCE what the Moodle says about it
        @param address: Of OTHER_ADDRESS, the one that the Moodle names. A check of it raises no OTHER_ADDRESS.
        @param host: The host of `address`, with the port if it is a special one
        """
        text = self._TEXTS[kind].format(host=host)
        super().__init__(f'{text}\n{details}' if details else text)
        self.kind = kind
        self.details = details
        self.address = address
        self.host = host


def parse_address(address: str) -> MoodleURL:
    "@raise SiteCheckError: NOT_AN_ADDRESS or KEY_TO_AN_ACCOUNT. Without the text, which can be a token."
    if not isinstance(address, str):
        raise ValueError('address must be a text')
    address = address.strip()
    if _opens_an_account(address):
        raise SiteCheckError(SiteCheckKind.KEY_TO_AN_ACCOUNT)
    try:
        site = MoodleService.parse_moodle_url(address if _SCHEME.match(address) else f'https://{address}')
    except ValueError:
        site = None
    if site is None or not ascii_host(site):
        raise SiteCheckError(SiteCheckKind.NOT_AN_ADDRESS)
    return site


def name_host(address: str) -> str:
    "In ASCII, so that letters that only look alike can be seen, and with a special port. Raises like parse_address()."
    return host_and_port(parse_address(address))


def _opens_an_account(text: str) -> bool:
    if 'token=' in text.lower() or _TOKEN_ALONE.fullmatch(text):
        return True
    try:
        # The answer of a login without its beginning
        return b':::' in base64.b64decode(text, validate=True)
    except ValueError:
        return False


class CheckStoppedError(Exception):
    "The user does not wait for the result any more."


@dataclass(frozen=True)
class FoundMoodle:
    site_check: SiteCheck
    # The user typed the address of another host, and has to see the real one before anything secret is sent.
    is_at_another_address: bool


def find_moodle(
    session: Session, address: str, *, allow_http: bool = False, has_to_stop: Callable[[], bool] = lambda: False
) -> FoundMoodle:
    """
    Like check_site(), and also asks the other address that a Moodle names. `allow_http` counts for both, but only
    where https does not lead to the Moodle.
    @raise SiteCheckError: Never OTHER_ADDRESS
    @raise CheckStoppedError: At the next request after `has_to_stop` has become true
    """
    is_at_another_address = False
    for _ in range(_MOST_ADDRESSES):
        try:
            site_check = _check_with_https_first(session, address, allow_http, has_to_stop)
            return FoundMoodle(site_check, is_at_another_address)
        except SiteCheckError as error:
            if error.kind is not SiteCheckKind.OTHER_ADDRESS:
                raise
            address, is_at_another_address = error.address, True
    raise SiteCheckError(SiteCheckKind.NO_MOODLE)


def _check_with_https_first(
    session: Session, address: str, allow_http: bool, has_to_stop: Callable[[], bool]
) -> SiteCheck:
    try:
        return check_site(session, address, has_to_stop=has_to_stop)
    except SiteCheckError as error:
        if error.kind is not SiteCheckKind.ONLY_HTTP or not allow_http:
            raise
    return check_site(session, address, allow_http=True, has_to_stop=has_to_stop)


def check_site(
    session: Session, address: str, *, allow_http: bool = False, has_to_stop: Callable[[], bool] = lambda: False
) -> SiteCheck:
    """
    Sends at most MOST_REQUESTS requests. Without `allow_http`, only one of them has no encryption. It asks the typed
    host for the public settings, after https did not lead to a Moodle, and never after a bad certificate.
    @param address: As the user typed it: also without a scheme, and of any page of the Moodle
    @param allow_http: The user accepts a connection without encryption to this address.
    @raise SiteCheckError: See SiteCheckKind
    @raise CheckStoppedError: At the next request after `has_to_stop` has become true
    """
    typed = parse_address(address)
    return _read_answer(_Search(session, typed, allow_http, has_to_stop).find(), typed, allow_http)


@dataclass(frozen=True)
class _Answer:
    site: MoodleURL
    # None if a Moodle answered, but not with its public settings
    config: dict[str, Any] | None


class _Reaction(Enum):
    "What became of one request for the public settings"

    MOODLE = auto()
    # A Moodle that is called by a name that is not its own
    MOODLE_ELSEWHERE = auto()
    WEBSITE = auto()
    # A redirect that was not followed, or whose end is a website
    LEADS_ELSEWHERE = auto()
    # From https to http, which was not followed
    LEADS_TO_HTTP = auto()
    NOBODY = auto()


@dataclass(frozen=True)
class _Result:
    reaction: _Reaction
    config: dict[str, Any] | None = None
    # Of the two that lead somewhere
    target: str = ''
    error: Exception | None = None


class _Search:
    def __init__(self, session: Session, typed: MoodleURL, allow_http: bool, has_to_stop: Callable[[], bool]):
        self._session = session
        self._has_to_stop = has_to_stop
        self._typed = typed
        self._allow_http = allow_http
        self._requests_left = MOST_REQUESTS
        self._asked: set[str] = set()
        self._has_https_website = False
        self._has_http_website = False
        self._is_certificate_refused = False
        # Of the addresses that should have answered
        self._first_error: Exception | None = None

    def find(self) -> _Answer:
        folders = _possible_folders(self._typed.path, self._is_typed_address_saved())
        home = MoodleURL(False, self._typed.domain, folders[0])
        answer = self._look_over_http(folders) if self._allow_http else None
        for folder in folders:
            answer = answer or self._look_at(MoodleURL(False, self._typed.domain, folder))
            if answer is None and not self._has_https_website:
                break
        if self._has_https_website:
            answer = answer or self._look_for_web_service(home) or self._look_where_it_leads(home)
        else:
            answer = answer or self._look_at(with_or_without_www(home))
        if not self._allow_http:
            answer = answer or self._ask_once_over_http(home)
        if answer is None:
            answer = self._look_at_other_name(home)
        return answer

    def _look_at_other_name(self, home: MoodleURL) -> _Answer:
        "A fault there does not explain why nothing was found at the typed name."
        failure = self._explain_failure()
        try:
            answer = self._look_at(with_or_without_www(home))
        except SiteCheckError as error:
            if error.kind in (SiteCheckKind.ONLY_HTTP, SiteCheckKind.OTHER_ADDRESS):
                raise
            raise failure from None
        if answer is None:
            raise failure
        return answer

    def _is_typed_address_saved(self) -> bool:
        try:
            return is_same_moodle(self._session.config.get_moodle_URL(), self._typed)
        except ValueError:
            return False

    def _explain_failure(self) -> SiteCheckError:
        if self._is_certificate_refused:
            return SiteCheckError(SiteCheckKind.CERTIFICATE)
        if self._first_error is None or self._has_http_website:
            return SiteCheckError(SiteCheckKind.NO_MOODLE)
        return SiteCheckError(SiteCheckKind.NOT_REACHABLE, describe_error(self._first_error))

    # --- Steps. Each gives None if there is no Moodle. ---

    def _look_at(self, site: MoodleURL | None) -> _Answer | None:
        "Also goes where the address leads to."
        if site is None or site.url_base in self._asked:
            return None
        result = self._ask(site)
        if result.reaction is _Reaction.MOODLE:
            return _Answer(site, result.config)
        if result.reaction is _Reaction.LEADS_TO_HTTP:
            raise self._question_about(result.target)
        if result.reaction is _Reaction.NOBODY:
            self._first_error = self._first_error or result.error
            return None
        if result.reaction is _Reaction.MOODLE_ELSEWHERE:
            answer = self._look_at(self._find_real_site(site))
            if answer is None:
                raise SiteCheckError(SiteCheckKind.SERVER_PROBLEM, describe_error(result.error))
            return answer
        if site.use_http:
            self._has_http_website = result.reaction is _Reaction.WEBSITE
        else:
            self._has_https_website = True
        return self._look_at(self._find_home(result.target))

    def _look_over_http(self, folders: list[str]) -> _Answer | None:
        sites = [MoodleURL(True, self._typed.domain, folder) for folder in folders]
        for site in sites:
            answer = self._look_at(site)
            if answer is None and not self._has_http_website:
                break
            if answer is not None:
                return answer
        self._first_error = None
        return self._look_for_web_service(sites[0]) if self._has_http_website else None

    def _ask_once_over_http(self, home: MoodleURL) -> _Answer | None:
        "Before the user agrees, nothing that this answer names is asked over http."
        # Whoever fakes a certificate would also answer over http.
        if self._is_certificate_refused or self._requests_left < 1:
            return None
        site = MoodleURL(True, without_password(home.domain), home.path)
        result = self._ask(site, most_redirects=0)
        if result.reaction is _Reaction.MOODLE:
            return _Answer(site, result.config)
        if result.reaction is _Reaction.MOODLE_ELSEWHERE:
            raise SiteCheckError(SiteCheckKind.ONLY_HTTP)
        self._has_http_website = result.reaction is _Reaction.WEBSITE
        target = self._find_home(result.target)
        if target is None:
            return None
        if target.use_http or _needs_a_question(self._typed, target):
            raise self._question_about(result.target)
        return self._look_at(target)

    def _look_for_web_service(self, home: MoodleURL) -> _Answer | None:
        "A firewall can block the public settings and let the web service through."
        if self._requests_left < 1:
            return None
        self._requests_left -= 1
        return _Answer(home, None) if self._new_client(home).has_web_service() else None

    def _look_where_it_leads(self, home: MoodleURL) -> _Answer | None:
        "A short address of a university often leads to the Moodle, but none of the pages below it does."
        return self._look_at(self._find_home(self._fetch_target(home, '')))

    # --- Requests ---

    def _ask(self, site: MoodleURL, most_redirects: int = MOST_REQUESTS) -> _Result:
        "@raise SiteCheckError: A server answers that it can not work now."
        if self._requests_left < 1:
            return _Result(_Reaction.WEBSITE)
        self._asked.add(site.url_base)
        client = self._new_client(site)
        try:
            config = client.fetch_public_config(most_redirects=min(most_redirects, self._requests_left - 1))
            return _Result(_Reaction.MOODLE, config)
        except UnencryptedMoodleError as error:
            return _Result(_Reaction.LEADS_TO_HTTP, target=error.address)
        except RequestRejectedError as error:
            return _read_error_of_moodle(error)
        except (NoWebServiceError, BadStatusError) as error:
            _raise_if_it_passes(error)
            is_led_elsewhere = client.last_target != ''
            return _Result(
                _Reaction.LEADS_ELSEWHERE if is_led_elsewhere else _Reaction.WEBSITE, target=client.last_target
            )
        except ConnectionError as error:
            if classify_failed_run(error) is RunFailureKind.CERTIFICATE:
                self._is_certificate_refused = True
            return _Result(_Reaction.NOBODY, error=error)
        finally:
            self._requests_left -= client.sent_requests

    def _fetch_target(self, site: MoodleURL, page: str) -> str:
        "@return: Where the page leads to, empty if it leads nowhere"
        if self._requests_left < 1:
            return ''
        self._requests_left -= 1
        try:
            return self._new_client(site).fetch_target(page)
        except UnencryptedMoodleError as error:
            raise self._question_about(error.address) from None
        except ConnectionError:
            return ''

    def _find_real_site(self, site: MoodleURL) -> MoodleURL | None:
        "The Moodle has another address. Only its pages say which one."
        address = self._fetch_target(site, LOGIN_PAGE)
        real_site = _parse_address_of_a_server(address.removesuffix(LOGIN_PAGE))
        if real_site is None:
            return None
        # If only the scheme is wrong, Moodle leads to its home page. Every other page can belong to something else.
        if address.endswith('/' + LOGIN_PAGE) or is_same_moodle(real_site, site):
            return _keep_password_of_the_web_server(self._typed, real_site)
        return None

    def _new_client(self, site: MoodleURL) -> RequestHelper:
        if self._has_to_stop():
            raise CheckStoppedError
        client = RequestHelper(self._session.config, self._session.opts, site, None)
        client.may_be_unencrypted = self._allow_http
        return client

    def _find_home(self, address: str) -> MoodleURL | None:
        "The most likely address of the Moodle that has this page. None if it is no address of a server."
        site = _parse_address_of_a_server(address)
        if site is None:
            return None
        home = MoodleURL(site.use_http, site.domain, _possible_folders(site.path)[0])
        return _keep_password_of_the_web_server(self._typed, home)

    def _question_about(self, address: str) -> SiteCheckError:
        "@param address: With http, or of another host"
        site = _parse_address_of_a_server(address)
        if site is None:
            return SiteCheckError(SiteCheckKind.NO_MOODLE)
        home = MoodleURL(site.use_http, site.domain, _possible_folders(site.path)[0])
        if _needs_a_question(self._typed, home):
            return SiteCheckError(SiteCheckKind.OTHER_ADDRESS, address=home.url_base, host=host_and_port(home))
        return SiteCheckError(SiteCheckKind.ONLY_HTTP)


def _read_error_of_moodle(error: RequestRejectedError) -> _Result:
    if error.error_code in CODES_OF_MAINTENANCE:
        raise SiteCheckError(SiteCheckKind.MAINTENANCE) from None
    if error.error_code == CALLED_BY_ANOTHER_NAME:
        return _Result(_Reaction.MOODLE_ELSEWHERE, error=error)
    # Without a code it can be any other program.
    return _Result(_Reaction.MOODLE if error.error_code else _Reaction.WEBSITE)


def _raise_if_it_passes(error: ConnectionError) -> None:
    kind = classify_failed_run(error)
    if kind is RunFailureKind.MAINTENANCE:
        raise SiteCheckError(SiteCheckKind.MAINTENANCE) from None
    if kind is RunFailureKind.MOODLE_PROBLEM:
        raise SiteCheckError(SiteCheckKind.SERVER_PROBLEM, describe_error(error)) from None


def _read_answer(answer: _Answer, typed: MoodleURL, allow_http: bool) -> SiteCheck:
    config = answer.config or {}
    wwwroot = answer.site.url_for_links
    if answer.config is not None:
        wwwroot = config.get('httpswwwroot') or config.get('wwwroot')
    site = _parse_address_of_a_server(wwwroot) if isinstance(wwwroot, str) else None
    if site is None:
        raise SiteCheckError(SiteCheckKind.NO_MOODLE)
    if not lets_apps_in(config):
        raise SiteCheckError(SiteCheckKind.APPS_OFF)
    if is_under_maintenance(config):
        raise SiteCheckError(SiteCheckKind.MAINTENANCE, read_maintenance_text(config))
    if _needs_a_question(typed, site):
        raise SiteCheckError(SiteCheckKind.OTHER_ADDRESS, address=site.url_base, host=host_and_port(site))
    if site.use_http and not allow_http:
        raise SiteCheckError(SiteCheckKind.ONLY_HTTP)
    providers, has_login_of_the_university = read_providers(config, wwwroot)
    return SiteCheck(
        site=_keep_password_of_the_web_server(typed, site),
        wwwroot=wwwroot.rstrip('/'),
        name=read_site_name(config) or host_and_port(site),
        may_be_unencrypted=site.use_http,
        are_ways_known=answer.config is not None,
        type_of_login=read_type_of_login(config.get('typeoflogin')),
        launch_page=find_launch_page(config.get('launchurl'), wwwroot),
        shows_password_form=shows_password_form(config),
        has_login_of_the_university=has_login_of_the_university,
        providers=providers,
        forgotten_password_url=read_forgotten_password_url(config),
    )


def _possible_folders(path: str, is_known_address: bool = False) -> list[str]:
    "Those that can be the one of the Moodle that has this page, the most likely one first. They end with a slash."
    parts = [part for part in path.split('/') if part]
    parts = parts[: next((index for index, part in enumerate(parts) if part.endswith('.php')), len(parts))]
    # The folder of the Moodle can have such a name too.
    cuts = [index for index, part in enumerate(parts) if part in _FOLDERS_OF_MOODLE] or [len(parts)]
    lengths = [*cuts[:1], *cuts[-1:], len(parts), min(1, len(parts)), 0]
    if is_known_address:
        lengths.insert(0, len(parts))
    folders = ['/' + ''.join(f'{part}/' for part in parts[:length]) for length in dict.fromkeys(lengths)]
    return folders[:_MOST_FOLDERS]


def _parse_address_of_a_server(address: str) -> MoodleURL | None:
    "None also with a user name, because https://moodle.example@evil.example looks like the first one."
    try:
        site = MoodleService.parse_moodle_url(address)
    except ValueError:
        return None
    return None if '@' in site.domain or not ascii_host(site) else site


def _keep_password_of_the_web_server(typed: MoodleURL, real: MoodleURL) -> MoodleURL:
    user, at_sign, _ = typed.domain.rpartition('@')
    if not at_sign or (ascii_host(typed), port_of(typed)) != (ascii_host(real), port_of(real)):
        return real
    return MoodleURL(real.use_http, f'{user}@{real.domain}', real.path)


def _needs_a_question(typed: MoodleURL, real: MoodleURL) -> bool:
    "At the normal port of the typed host the owner of the host answers. The user sees the address before he logs in."
    is_at_normal_port = is_same_host(typed, real) and port_of(real) is None
    return is_other_server(typed, real) and not is_at_normal_port
