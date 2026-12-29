"""
Finds the Moodle behind an address that a student typed or copied, and what its login offers. Nothing secret is sent.
Ported from the Moodle app 5.3.0: src/core/services/sites.ts, checkSite() and checkSiteWithProtocol().
"""

import html
import re
import unicodedata
from dataclasses import dataclass
from enum import Enum, IntEnum, auto
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.failures import RunFailureKind, classify_failed_run
from moodle_dl.moodle.error_answers import CODES_OF_MAINTENANCE
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
    UnencryptedMoodleError,
)
from moodle_dl.types import MoodleURL

LOGIN_PAGE = 'login/index.php'
_LAUNCH_PAGE = 'admin/tool/mobile/launch.php'
# Sites can rename the folder `admin`.
_LAUNCH_PAGE_OF_A_SITE = re.compile(r'[\w.-]+(/[\w.-]+)*/tool/mobile/launch\.php')
_SCHEME = re.compile(r'[a-z][a-z0-9+.-]*://', re.IGNORECASE)
# Redirects count too.
MOST_REQUESTS = 6
_MOST_FOLDERS = 3
# Pages of a Moodle that a student can see are in one of these folders, or in a script beside them.
_FOLDERS_OF_MOODLE = frozenset(
    'admin auth availability badges blocks blog cache calendar cohort comment competency contentbank course enrol'
    ' files filter grade group h5p lib local login message mod my notes payment pix portfolio question rating report'
    ' reportbuilder repository rss search tag theme user webservice'.split()
)
_PROVIDERS_ARE_OFF = 'NoDelegate_IdentityProviders'
_PROVIDER_IS_OFF = 'NoDelegate_IdentityProvider_'
_LONGEST_NAME = 80
_LONGEST_MAINTENANCE_TEXT = 200


class TypeOfLogin(IntEnum):
    "The setting typeoflogin of the Moodle, which says how the Moodle app logs in"

    # A form of the app
    APP = 1
    BROWSER = 2
    EMBEDDED_BROWSER = 3


@dataclass(frozen=True)
class IdentityProvider:
    "Another service whose account opens this Moodle, like Microsoft or Google"

    name: str
    oauth_id: int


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
    launch_page: str = _LAUNCH_PAGE
    shows_password_form: bool = True
    # Shibboleth or CAS, which only the login page of the Moodle leads to
    has_login_of_the_university: bool = False
    providers: tuple[IdentityProvider, ...] = ()
    # Empty if the Moodle has no page of its own for it
    forgotten_password_url: str = ''

    @property
    def host(self) -> str:
        "In ASCII, so that letters that only look alike can be told apart"
        return _host_of(self.site)


class SiteCheckKind(Enum):
    NOT_AN_ADDRESS = auto()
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
        @param host: The host of `address`
        """
        text = self._TEXTS[kind].format(host=host)
        super().__init__(f'{text}\n{details}' if details else text)
        self.kind = kind
        self.details = details
        self.address = address
        self.host = host


def parse_address(address: str) -> MoodleURL:
    "@raise SiteCheckError: NOT_AN_ADDRESS. The error does not repeat it, because it can be a token."
    if not isinstance(address, str):
        raise ValueError('address must be a text')
    address = address.strip()
    try:
        return MoodleService.parse_moodle_url(address if _SCHEME.match(address) else f'https://{address}')
    except ValueError:
        raise SiteCheckError(SiteCheckKind.NOT_AN_ADDRESS) from None


def check_site(session: Session, address: str, *, allow_http: bool = False) -> SiteCheck:
    """
    Sends at most MOST_REQUESTS requests. Without `allow_http`, the only one without encryption asks for the public
    settings, after https did not lead to a Moodle.
    @param address: As the user typed it: also without a scheme, and of any page of the Moodle
    @param allow_http: The user accepts a connection without encryption to this address.
    @raise SiteCheckError: See SiteCheckKind
    """
    typed = parse_address(address)
    search = _Search(session, typed, allow_http)
    return _read_answer(search.find(), typed, allow_http)


@dataclass(frozen=True)
class _Answer:
    site: MoodleURL
    # None if a Moodle answered, but not with its public settings
    config: dict[str, Any] | None


class _Search:
    "Each step returns None if something answered that is no Moodle, and raises a ConnectionError if nothing did."

    def __init__(self, session: Session, typed: MoodleURL, allow_http: bool):
        self._session = session
        self._typed = typed
        self._allow_http = allow_http
        self._requests_left = MOST_REQUESTS
        self._asked: set[str] = set()
        self._is_website_over_http = False

    def find(self) -> _Answer:
        folders = _possible_folders(self._typed.path)
        home = MoodleURL(False, self._typed.domain, folders[0])
        if self._allow_http:
            answer = self._ask_over_http(home)
            if answer is None and self._is_website_over_http:
                answer = self._ask_web_service(MoodleURL(True, home.domain, home.path))
            if answer:
                return answer
        try:
            for folder in folders:
                if answer := self._ask(MoodleURL(False, self._typed.domain, folder)):
                    return answer
        except ConnectionError as error:
            return self._find_after_no_answer(home, error)
        answer = self._ask_web_service(home) or self._ask_where_it_leads(home) or self._ask_over_http(home)
        if answer is None:
            raise SiteCheckError(SiteCheckKind.NO_MOODLE)
        return answer

    def _find_after_no_answer(self, home: MoodleURL, error: ConnectionError) -> _Answer:
        answer = None
        try:
            answer = self._ask(_with_or_without_www(home))
        except ConnectionError:
            pass
        is_certificate_refused = classify_failed_run(error) is RunFailureKind.CERTIFICATE
        # Whoever fakes a certificate would also answer over http.
        if answer is None and not is_certificate_refused:
            answer = self._ask_over_http(home)
        if answer is None and self._is_website_over_http:
            raise SiteCheckError(SiteCheckKind.NO_MOODLE) from None
        if answer is None:
            kind = SiteCheckKind.CERTIFICATE if is_certificate_refused else SiteCheckKind.NOT_REACHABLE
            raise SiteCheckError(kind, describe_error(error)) from None
        return answer

    def _ask_over_http(self, home: MoodleURL) -> _Answer | None:
        domain = home.domain if self._allow_http else _without_password(home.domain)
        try:
            return self._ask(MoodleURL(True, domain, home.path))
        except ConnectionError:
            return None

    def _ask(self, site: MoodleURL) -> _Answer | None:
        if self._requests_left < 1 or site.url_base in self._asked:
            return None
        self._asked.add(site.url_base)
        client = self._new_client(site)
        try:
            return _Answer(site, client.fetch_public_config(most_redirects=self._requests_left - 1))
        except (UnencryptedMoodleError, RequestRejectedError, ConnectionError) as error:
            problem = error
        finally:
            self._requests_left -= max(1, len(client.visited_addresses))
        if isinstance(problem, UnencryptedMoodleError):
            raise self._ask_the_user_about(problem.address)
        if isinstance(problem, RequestRejectedError):
            return self._go_on_after_an_error_of_moodle(site, problem)
        if isinstance(problem, (NoWebServiceError, BadStatusError)):
            _raise_if_it_passes(problem)
            self._is_website_over_http = self._is_website_over_http or site.use_http
            has_led_elsewhere = len(client.visited_addresses) > 1
            real_site = _find_home(client.visited_addresses[-1]) if has_led_elsewhere else None
            return self._ask(real_site) if real_site else None
        if self._requests_left < 1:
            return None
        raise problem

    def _go_on_after_an_error_of_moodle(self, site: MoodleURL, error: RequestRejectedError) -> _Answer:
        if str(error.error_code) in CODES_OF_MAINTENANCE:
            raise SiteCheckError(SiteCheckKind.MAINTENANCE)
        if error.error_code != 'redirecterrordetected':
            return _Answer(site, None)
        # The Moodle has another address. Only its pages say which one.
        real_site = self._find_real_site(site)
        answer = self._ask(real_site) if real_site else None
        if answer is None:
            raise SiteCheckError(SiteCheckKind.SERVER_PROBLEM, describe_error(error))
        return answer

    def _find_real_site(self, site: MoodleURL) -> MoodleURL | None:
        address = self._fetch_target(site, LOGIN_PAGE)
        real_site = _parse_address_of_a_server(address.removesuffix(LOGIN_PAGE)) if address else None
        if real_site is None:
            return None
        # If only the scheme is wrong, Moodle leads to its home page. Every other page can belong to something else.
        has_only_another_scheme = (_host_and_port(real_site), real_site.path) == (_host_and_port(site), site.path)
        return real_site if address.endswith('/' + LOGIN_PAGE) or has_only_another_scheme else None

    def _ask_web_service(self, home: MoodleURL) -> _Answer | None:
        "A firewall can block the public settings and let the web service through."
        if self._requests_left < 1:
            return None
        self._requests_left -= 1
        is_there = self._new_client(home).has_web_service()
        return _Answer(home, None) if is_there else None

    def _ask_where_it_leads(self, home: MoodleURL) -> _Answer | None:
        "A short address of a university often leads to the Moodle, but none of the pages below it does."
        address = self._fetch_target(home, '')
        real_site = _find_home(address) if address else None
        return self._ask(real_site) if real_site else None

    def _fetch_target(self, site: MoodleURL, page: str) -> str:
        "@return: Where the page leads to, empty if it leads nowhere"
        if self._requests_left < 1:
            return ''
        self._requests_left -= 1
        try:
            status, location = self._new_client(site).fetch_redirect(page)
        except UnencryptedMoodleError as error:
            raise self._ask_the_user_about(error.address) from None
        except ConnectionError:
            return ''
        return '' if status == HTTPStatus.OK or not location else urljoin(site.url_base + page, location)

    def _new_client(self, site: MoodleURL) -> RequestHelper:
        client = RequestHelper(self._session.config, self._session.opts, site, None)
        client.may_be_unencrypted = site.use_http or self._allow_http
        return client

    def _ask_the_user_about(self, address: str) -> SiteCheckError:
        "A redirect leads from https to this address with http."
        site = _find_home(address)
        if site is None:
            return SiteCheckError(SiteCheckKind.NO_MOODLE)
        if _is_other_host(self._typed, site):
            return SiteCheckError(SiteCheckKind.OTHER_ADDRESS, address=site.url_base, host=_host_of(site))
        return SiteCheckError(SiteCheckKind.ONLY_HTTP)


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
    if any(_is_off(config.get(switch)) for switch in ('enablewebservices', 'enablemobilewebservice')):
        raise SiteCheckError(SiteCheckKind.APPS_OFF)
    if str(config.get('maintenanceenabled')) in ('1', 'True'):
        text = _plain_text(config.get('maintenancemessage'), _LONGEST_MAINTENANCE_TEXT)
        raise SiteCheckError(SiteCheckKind.MAINTENANCE, text)
    if _is_other_host(typed, site):
        raise SiteCheckError(SiteCheckKind.OTHER_ADDRESS, address=site.url_base, host=_host_of(site))
    if site.use_http and not allow_http:
        raise SiteCheckError(SiteCheckKind.ONLY_HTTP)
    providers, has_login_of_the_university = _read_providers(config, wwwroot)
    forgotten_password_url = config.get('forgottenpasswordurl')
    is_web_page = isinstance(forgotten_password_url, str) and forgotten_password_url.startswith(('https://', 'http://'))
    return SiteCheck(
        site=_keep_password_of_the_web_server(typed, site),
        wwwroot=wwwroot.rstrip('/'),
        name=_plain_text(config.get('sitename'), _LONGEST_NAME) or _host_of(site),
        may_be_unencrypted=site.use_http,
        are_ways_known=answer.config is not None,
        type_of_login=_read_type_of_login(config.get('typeoflogin')),
        launch_page=_find_launch_page(config.get('launchurl'), wwwroot),
        shows_password_form=not _is_off(config.get('showloginform')),
        has_login_of_the_university=has_login_of_the_university,
        providers=providers,
        forgotten_password_url=forgotten_password_url if is_web_page else '',
    )


def _is_off(setting: Any) -> bool:
    return str(setting) in ('0', 'False')


def _read_providers(config: dict[str, Any], wwwroot: str) -> tuple[tuple[IdentityProvider, ...], bool]:
    "@return: Those that launch.php can start, and whether there are others"
    disabled_features = str(config.get('tool_mobile_disabledfeatures') or '').split(',')
    entries = config.get('identityproviders')
    providers, has_others = [], False
    for entry in entries if isinstance(entries, list) else []:
        address = entry.get('url') if isinstance(entry, dict) else None
        if not isinstance(address, str) or not address:
            continue
        if not address.partition('://')[2].startswith(wwwroot.rstrip('/').partition('://')[2] + '/auth/oauth2/'):
            has_others = True
            continue
        oauth_id = parse_qs(urlsplit(address).query).get('id', [''])[0]
        is_disabled = _PROVIDERS_ARE_OFF in disabled_features or _PROVIDER_IS_OFF + oauth_id in disabled_features
        name = _plain_text(entry.get('name'), _LONGEST_NAME)
        if re.fullmatch('[0-9]{1,18}', oauth_id) and name and not is_disabled:
            providers.append(IdentityProvider(name, int(oauth_id)))
    return tuple(providers), has_others


def _plain_text(value: Any, longest: int) -> str:
    "One line. Signs that nobody sees are left out, because some of them turn the text around them."
    if not isinstance(value, str):
        return ''
    text = html.unescape(re.sub(r'<[^<>]*>', ' ', value))
    visible = ''.join(' ' if sign.isspace() else sign for sign in text if sign.isspace() or not _is_invisible(sign))
    text = ' '.join(visible.split())
    return text if len(text) <= longest else text[: longest - 3] + '...'


def _is_invisible(sign: str) -> bool:
    return unicodedata.category(sign) in ('Cc', 'Cf', 'Cs', 'Co', 'Cn')


def _possible_folders(path: str) -> list[str]:
    "The folder of the Moodle that has this page, the most likely one first. It ends with a slash."
    parts = [part for part in path.split('/') if part]
    is_of_moodle = (index for index, part in enumerate(parts) if part in _FOLDERS_OF_MOODLE or part.endswith('.php'))
    parts = parts[: next(is_of_moodle, len(parts))]
    folders = ['/' + ''.join(f'{part}/' for part in parts[:length]) for length in range(len(parts), -1, -1)]
    return folders if len(folders) <= _MOST_FOLDERS else [folders[0], *folders[1 - _MOST_FOLDERS :]]


def _find_home(address: str) -> MoodleURL | None:
    "The most likely address of the Moodle that has this page. None if it is no address of a server."
    site = _parse_address_of_a_server(address)
    return MoodleURL(site.use_http, site.domain, _possible_folders(site.path)[0]) if site else None


def _parse_address_of_a_server(address: str) -> MoodleURL | None:
    "None also with a user name, because https://moodle.example@evil.example looks like the first one."
    try:
        site = MoodleService.parse_moodle_url(address)
    except ValueError:
        return None
    return None if '@' in site.domain else site


def _with_or_without_www(site: MoodleURL) -> MoodleURL:
    domain = _without_password(site.domain)
    other = domain[4:] if domain.lower().startswith('www.') else f'www.{domain}'
    return MoodleURL(site.use_http, other, site.path)


def _without_password(domain: str) -> str:
    return domain.rpartition('@')[2]


def _keep_password_of_the_web_server(typed: MoodleURL, real: MoodleURL) -> MoodleURL:
    user, at_sign, _ = typed.domain.rpartition('@')
    if not at_sign or _host_and_port(typed) != _host_and_port(real):
        return real
    return MoodleURL(real.use_http, f'{user}@{real.domain}', real.path)


def _host_and_port(site: MoodleURL) -> tuple[str | None, int | None]:
    "@return: The port is None if it is the one of the scheme."
    parts = urlsplit(site.url_base)
    return parts.hostname, None if parts.port == (80 if site.use_http else 443) else parts.port


def _host_of(site: MoodleURL) -> str:
    host = urlsplit(site.url_base).hostname or ''
    try:
        return host.encode('idna').decode('ascii')
    except UnicodeError:
        return host.encode('ascii', errors='backslashreplace').decode('ascii')


def _is_other_host(typed: MoodleURL, real: MoodleURL) -> bool:
    return _host_of(typed).removeprefix('www.') != _host_of(real).removeprefix('www.')


def _read_type_of_login(value: Any) -> TypeOfLogin:
    return next((type_ for type_ in TypeOfLogin if str(type_.value) == str(value)), TypeOfLogin.APP)


def _find_launch_page(launch_address: Any, wwwroot: str) -> str:
    below = wwwroot.rstrip('/') + '/'
    if isinstance(launch_address, str) and launch_address.startswith(below):
        page = launch_address.removeprefix(below)
        if _LAUNCH_PAGE_OF_A_SITE.fullmatch(page) and '..' not in page:
            return page
    return _LAUNCH_PAGE
