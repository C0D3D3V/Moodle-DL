"""Which Moodle is found behind an address, what is asked on the way, and when the user has to decide first."""

import json
import logging
import re
import ssl
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from werkzeug import Response

from moodle_dl.core import site_check
from moodle_dl.core.public_settings import IdentityProvider, TypeOfLogin
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import (
    MOST_REQUESTS,
    CheckStoppedError,
    SiteCheckError,
    SiteCheckKind,
    check_site,
    find_moodle,
    parse_address,
)
from moodle_dl.utils import SslHelper
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN
from tests.fake_web_login import PUBLIC_CONFIG, make_answer

JSON_NULL = object()
WEB_SERVICE = '/webservice/rest/server.php'
MISSING_TOKEN = {'exception': 'moodle_exception', 'errorcode': 'invalidtoken', 'message': 'Invalid token'}
LAUNCH_PAGE = 'admin/tool/mobile/launch.php'


def settings_of(address: str, **changes) -> list[dict]:
    data = {
        'wwwroot': address,
        'httpswwwroot': address,
        'sitename': 'University Moodle',
        'enablewebservices': 1,
        'enablemobilewebservice': 1,
        'maintenanceenabled': 0,
        'showloginform': 1,
        'typeoflogin': 1,
        'launchurl': f'{address}/{LAUNCH_PAGE}',
    }
    return [{'error': False, 'data': data | changes}]


def unknown_host() -> requests.ConnectionError:
    return requests.ConnectionError('Name or service not known')


def without_password(address: str) -> str:
    return re.sub('//[^/]*@', '//', address)


class Internet(requests.adapters.BaseAdapter):
    """
    Answers in place of all servers: `pages` by address without its query, else `hosts` by scheme and host. An answer is
    JSON data, a status, an address to lead to, or a function that makes an error. All other hosts can not be reached.
    """

    def __init__(self):
        super().__init__()
        self.pages = {}
        self.hosts = {}
        self.requests = []

    def add_moodle(self, address: str, **settings) -> None:
        parts = urlsplit(address)
        self.hosts.setdefault(f'{parts.scheme}://{parts.netloc}', 404)
        self.pages[address + PUBLIC_CONFIG] = settings_of(address, **settings)

    def send(self, request, **_):
        self.requests.append(request)
        address = without_password(request.url.partition('?')[0])
        host = '/'.join(address.split('/')[:3])
        answer = self.pages.get(address, self.hosts.get(host, unknown_host))
        if callable(answer):
            raise answer()
        response = requests.Response()
        response.request, response.url = request, request.url
        response.raw = SimpleNamespace(_original_response=None)
        response.status_code = 302 if isinstance(answer, str) else answer if isinstance(answer, int) else 200
        if isinstance(answer, str):
            response.headers['Location'] = answer
        response._content = (
            b'<html>Welcome</html>'
            if isinstance(answer, (int, str))
            else answer
            if isinstance(answer, bytes)
            else json.dumps(None if answer is JSON_NULL else answer).encode()
        )
        response._content_consumed = True
        return response

    def close(self):
        pass

    @property
    def addresses(self) -> list[str]:
        return [without_password(request.url.partition('?')[0]) for request in self.requests]


@pytest.fixture
def internet(monkeypatch) -> Internet:
    fake = Internet()

    def open_session(*_):
        session = requests.Session()
        session.trust_env = False
        session.mount('https://', fake)
        session.mount('http://', fake)
        return session

    monkeypatch.setattr(SslHelper, 'custom_requests_session', open_session)
    return fake


@pytest.fixture
def session(configured):
    config, opts = configured
    return Session(opts, config)


@pytest.fixture
def check(session):
    return lambda address, **options: check_site(session, address, **options)


@pytest.fixture
def refusal(check):
    def find_refusal(address: str, **options) -> SiteCheckError:
        with pytest.raises(SiteCheckError) as error:
            check(address, **options)
        return error.value

    return find_refusal


def refused_certificate() -> requests.exceptions.SSLError:
    error = requests.exceptions.SSLError('certificate verify failed')
    error.__context__ = ssl.SSLCertVerificationError('self-signed certificate')
    return error


# --- The address ---

ADDRESSES_OF_ONE_MOODLE = [
    'https://uni.example/moodle',
    'https://uni.example/moodle/',
    '  uni.example/moodle \n',
    'HTTPS://Uni.Example/moodle',
    'uni.example/moodle/login/index.php',
    'uni.example/moodle/course/view.php?id=3#section-2',
    'https://uni.example/moodle/mod/forum/discuss.php?d=7',
    'https://uni.example/moodle/my/',
    'https://uni.example/moodle/pluginfile.php/42/mod_resource/content/1/Week%201.pdf',
    'https://uni.example/moodle/unknown.html',
]


@pytest.mark.parametrize('address', ADDRESSES_OF_ONE_MOODLE)
def test_any_page_of_the_moodle_leads_to_it(internet, check, address):
    internet.add_moodle('https://uni.example/moodle')

    found = check(address)

    assert found.site.url_base == 'https://uni.example/moodle/'
    assert found.name == 'University Moodle'
    assert found.host == 'uni.example'
    assert found.are_ways_known


def test_a_page_with_an_unknown_name_deep_below_the_moodle_leads_to_it(internet, check):
    internet.add_moodle('https://moodle.example')

    assert check('https://moodle.example/a/b/c/d').site.url_base == 'https://moodle.example/'


@pytest.mark.parametrize('folder', ['course', 'my/moodle', 'local/moodle', 'blog', 'portfolio'])
@pytest.mark.parametrize('page', ['', '/', '/course/view.php?id=3'])
def test_the_folder_of_a_moodle_can_be_named_like_one_of_its_own(internet, check, folder, page):
    internet.add_moodle(f'https://uni.example/{folder}')

    assert check(f'uni.example/{folder}{page}').site.url_base == f'https://uni.example/{folder}/'


@pytest.mark.parametrize('typed', ['', '/course/view.php?id=3', '/unknown.html'])
@pytest.mark.parametrize('folder', ['', '/moodle', '/course'])
def test_with_the_consent_every_page_leads_to_the_moodle_over_http_too(internet, session, folder, typed):
    internet.add_moodle(f'http://uni.example{folder}')
    # Older versions saved the address as it was typed.
    session.config.save_login(parse_address(f'http://uni.example{folder}{typed}'), TOKEN, None, 7, 2024100700)

    found = check_site(session, f'http://uni.example{folder}{typed}', allow_http=True)

    assert found.site.url_base == f'http://uni.example{folder}/'


def test_the_saved_address_is_asked_before_a_moodle_above_it(internet, session):
    internet.add_moodle('https://uni.example')
    internet.add_moodle('https://uni.example/course')
    session.config.save_login(parse_address('https://uni.example/course'), TOKEN, None, 7, 2024100700)

    assert check_site(session, 'https://uni.example/course/').site.path == '/course/'


def test_the_page_of_a_course_needs_one_request(internet, check):
    internet.add_moodle('https://uni.example/moodle')

    check('uni.example/moodle/course/view.php?id=3')

    assert internet.addresses == ['https://uni.example/moodle' + PUBLIC_CONFIG]


@pytest.mark.parametrize(('typed', 'real'), [('www.uni.example', 'uni.example'), ('uni.example', 'www.uni.example')])
def test_www_is_added_or_removed_without_a_question(internet, check, typed, real):
    internet.add_moodle(f'https://{real}')

    assert check(typed).site.url_base == f'https://{real}/'


def test_a_website_without_www_does_not_hide_the_moodle(internet, check):
    internet.hosts['https://uni.example'] = 404
    internet.add_moodle('https://www.uni.example')

    assert check('uni.example').site.url_base == 'https://www.uni.example/'


@pytest.mark.parametrize('fault', [refused_certificate, 429, 500, 503], ids=['certificate', '429', '500', '503'])
def test_a_fault_of_the_name_with_www_is_not_the_one_of_the_typed_address(internet, refusal, fault):
    internet.hosts['https://uni.example'] = 404
    internet.hosts['https://www.uni.example'] = fault

    assert refusal('uni.example').kind is SiteCheckKind.NO_MOODLE


ANSWER_OF_A_LOGIN = make_answer('https://uni.example', 'x', TOKEN, PRIVATE_TOKEN)
NO_ADDRESSES = [
    'a' * 64 + '.example',
    'a.' * 200 + 'example',
    'my moodle',
    'ftp://a.b',
    '',
]
KEYS = [
    TOKEN,
    f' {PRIVATE_TOKEN}\n',
    ANSWER_OF_A_LOGIN,
    ANSWER_OF_A_LOGIN.partition('=')[2],
    f'https://uni.example/webservice/pluginfile.php/1/a.pdf?token={TOKEN}',
]


@pytest.mark.parametrize(
    ('pasted', 'kind'),
    [(text, SiteCheckKind.NOT_AN_ADDRESS) for text in NO_ADDRESSES]
    + [(text, SiteCheckKind.KEY_TO_AN_ACCOUNT) for text in KEYS],
)
def test_what_is_no_address_is_neither_sent_nor_repeated(internet, refusal, caplog, pasted, kind):
    caplog.set_level(logging.DEBUG)

    error = refusal(pasted)

    assert error.kind is kind
    assert internet.requests == []
    assert not pasted or pasted not in str(error) + caplog.text


def test_an_address_in_the_query_does_not_count_as_a_scheme():
    site = parse_address('moodle.example/learn/?redirect=https://other.example')

    assert site.url_base == 'https://moodle.example/learn/'


# --- Redirects ---


def test_a_redirect_of_every_page_is_followed_on_the_same_host(internet, check):
    internet.add_moodle('https://uni.example/moodle')
    internet.pages['https://uni.example/learn' + PUBLIC_CONFIG] = '/moodle' + PUBLIC_CONFIG

    assert check('uni.example/learn').site.url_base == 'https://uni.example/moodle/'


def test_a_redirect_that_forgets_the_page_leads_to_the_moodle(internet, check):
    internet.add_moodle('https://www.uni.example/moodle')
    internet.pages['https://www.uni.example/moodle/'] = 200
    internet.hosts['https://uni.example'] = 'https://www.uni.example/moodle/'

    assert check('uni.example').site.url_base == 'https://www.uni.example/moodle/'


def test_a_short_address_leads_to_the_moodle(internet, check):
    internet.add_moodle('https://uni.example/e-learning')
    internet.pages['https://uni.example/moodle/'] = '/e-learning/'

    assert check('uni.example/moodle').site.url_base == 'https://uni.example/e-learning/'


def test_a_moodle_that_is_called_by_another_name_tells_the_real_one(internet, refusal, check):
    internet.add_moodle('https://moodle.example')
    internet.pages['https://old.example' + PUBLIC_CONFIG] = {'error': 'Moved', 'errorcode': 'redirecterrordetected'}
    internet.pages['https://old.example/login/index.php'] = 'https://moodle.example/login/index.php'

    question = refusal('old.example')

    assert (question.kind, question.host) == (SiteCheckKind.OTHER_ADDRESS, 'moodle.example')
    assert check(question.address).site.url_base == 'https://moodle.example/'


@pytest.mark.parametrize('target', ['https://other.example/', 'https://moodle.example/start/', '/', 'javascript:x'])
def test_other_redirects_do_not_name_the_moodle(internet, refusal, target):
    address = 'https://moodle.example/moodle'
    internet.pages[address + PUBLIC_CONFIG] = {'error': 'Moved', 'errorcode': 'redirecterrordetected'}
    internet.pages[address + '/login/index.php'] = target

    assert refusal(address).kind is SiteCheckKind.SERVER_PROBLEM


@pytest.mark.parametrize(
    ('failure', 'kind'),
    [('dead', SiteCheckKind.NOT_REACHABLE), ('certificate', SiteCheckKind.CERTIFICATE)],
)
@pytest.mark.parametrize('leads', ['every page', 'the home page'])
def test_a_university_whose_moodle_does_not_answer_is_no_website_without_a_moodle(
    internet, refusal, failure, kind, leads
):
    if leads == 'every page':
        internet.hosts['https://uni.example'] = 'https://moodle.uni.example/'
    else:
        internet.hosts['https://uni.example'] = 404
        internet.pages['https://uni.example/'] = 'https://moodle.uni.example/'
    if failure == 'certificate':
        internet.hosts['https://moodle.uni.example'] = refused_certificate

    assert refusal('uni.example').kind is kind
    assert failure == 'dead' or all(address.startswith('https://') for address in internet.addresses)


def test_a_redirect_into_nothing_counts_as_a_request(internet, refusal):
    for number in range(9):
        internet.hosts[f'https://a{number}.example'] = f'https://a{number + 1}.example/'
    internet.hosts['https://a5.example'] = unknown_host

    refusal('a0.example')

    assert len(internet.requests) <= MOST_REQUESTS


def test_a_short_address_with_a_password_for_the_web_server_leads_to_the_moodle(internet, check):
    internet.add_moodle('https://uni.example/moodle')
    internet.pages['https://uni.example/'] = '/moodle/'

    assert check('https://u:geheim@uni.example').site.url_base == 'https://u:geheim@uni.example/moodle/'


def test_redirects_in_a_circle_end(internet, refusal):
    internet.hosts['https://uni.example'] = '/again'

    refusal('uni.example')

    assert len(internet.requests) <= MOST_REQUESTS


# --- Decisions of the user ---


@pytest.mark.parametrize('typed', ['uni.example', 'https://uni.example', 'http://uni.example/login/index.php'])
def test_only_http_is_a_question(internet, refusal, check, typed):
    internet.add_moodle('http://uni.example')

    question = refusal(typed)

    assert question.kind is SiteCheckKind.ONLY_HTTP
    found = check(typed, allow_http=True)
    assert found.site.url_base == 'http://uni.example/'
    assert found.may_be_unencrypted


def test_before_the_answer_only_one_question_without_a_secret_goes_over_http(internet, refusal):
    internet.add_moodle('http://uni.example')

    refusal('http://student:geheim@uni.example')

    over_http = [request for request in internet.requests if request.url.startswith('http://')]
    assert [request.url.partition('?')[0] for request in over_http] == ['http://uni.example' + PUBLIC_CONFIG]
    assert not {'Authorization', 'Cookie'} & set(over_http[0].headers)
    assert over_http[0].body is None


ANSWERS_THAT_LEAD_AWAY = {
    'a moodle with another name': {'error': 'Moved', 'errorcode': 'redirecterrordetected'},
    'a redirect': 'http://uni.example/moodle/',
}


@pytest.mark.parametrize('answer', ANSWERS_THAT_LEAD_AWAY.values(), ids=ANSWERS_THAT_LEAD_AWAY)
def test_before_the_answer_nothing_follows_the_question_over_http(internet, refusal, answer):
    internet.add_moodle('http://uni.example/moodle')
    internet.pages['http://uni.example' + PUBLIC_CONFIG] = answer
    internet.pages['http://uni.example/login/index.php'] = 'http://other.example/login/index.php'

    assert refusal('uni.example').kind is SiteCheckKind.ONLY_HTTP

    over_http = [address for address in internet.addresses if address.startswith('http://')]
    assert over_http == ['http://uni.example' + PUBLIC_CONFIG]


def test_a_redirect_over_http_to_another_host_is_a_question_about_that_address(internet, refusal):
    internet.hosts['http://uni.example'] = 'http://other.example/moodle/'
    internet.add_moodle('http://other.example/moodle')

    question = refusal('uni.example')

    assert (question.kind, question.address) == (SiteCheckKind.OTHER_ADDRESS, 'http://other.example/moodle/')
    assert not any('other.example' in address for address in internet.addresses)


def test_a_bad_certificate_with_www_also_ends_the_search(internet, refusal):
    internet.hosts['https://www.uni.example'] = refused_certificate
    internet.add_moodle('http://uni.example')

    assert refusal('uni.example').kind is SiteCheckKind.CERTIFICATE
    assert all(address.startswith('https://') for address in internet.addresses)


@pytest.mark.parametrize(
    ('typed', 'host'), [('uni.example', 'uni.example:8443'), ('uni.example:8080', 'uni.example:8443')]
)
def test_another_port_is_another_address(internet, refusal, typed, host):
    for address in ('https://uni.example', 'https://uni.example:8080'):
        internet.add_moodle(address, httpswwwroot='https://uni.example:8443')

    question = refusal(typed)

    assert (question.kind, question.host) == (SiteCheckKind.OTHER_ADDRESS, host)


@pytest.mark.parametrize('typed', ['uni.example:8080', 'http://uni.example:8080'])
def test_from_a_special_port_to_the_normal_one_there_is_no_question(internet, check, typed):
    internet.add_moodle('https://uni.example:8080', httpswwwroot='https://uni.example')

    assert check(typed).site.url_base == 'https://uni.example/'


@pytest.mark.parametrize('address', ['127.0.0.1', '[::1]', 'localhost', 'moodle:8080'])
def test_a_number_or_a_local_name_has_no_www(internet, refusal, address):
    refusal(address)

    assert not any('www.' in asked for asked in internet.addresses)


def test_a_moodle_that_was_typed_with_http_and_has_https_uses_that_without_a_question(internet, check):
    internet.add_moodle('https://uni.example')

    assert check('http://uni.example').site.url_base == 'https://uni.example/'
    assert all(address.startswith('https://') for address in internet.addresses)


def test_a_consent_to_http_ends_where_the_moodle_has_https(internet, check):
    internet.add_moodle('https://uni.example')
    internet.pages['http://uni.example' + PUBLIC_CONFIG] = settings_of('https://uni.example')

    found = check('http://uni.example', allow_http=True)

    assert found.site.url_base == 'https://uni.example/'
    assert not found.may_be_unencrypted


def test_after_a_bad_certificate_nothing_goes_over_http(internet, refusal):
    internet.hosts['https://uni.example'] = refused_certificate
    internet.add_moodle('http://uni.example')

    assert refusal('http://uni.example').kind is SiteCheckKind.CERTIFICATE
    assert all(address.startswith('https://') for address in internet.addresses)


def test_a_redirect_to_http_is_not_followed(internet, refusal):
    internet.hosts['https://uni.example'] = 'http://uni.example/moodle/'
    internet.add_moodle('http://uni.example/moodle')

    assert refusal('uni.example').kind is SiteCheckKind.ONLY_HTTP
    assert all(address.startswith('https://') for address in internet.addresses)


def test_another_address_and_only_http_are_two_questions(internet, refusal, check):
    internet.hosts['https://old.example'] = 'http://moodle.example/'
    internet.add_moodle('http://moodle.example')

    first = refusal('old.example')
    second = refusal(first.address)

    assert (first.kind, first.host) == (SiteCheckKind.OTHER_ADDRESS, 'moodle.example')
    assert second.kind is SiteCheckKind.ONLY_HTTP
    assert check(first.address, allow_http=True).site.url_base == 'http://moodle.example/'


def test_the_consent_to_http_is_no_consent_to_another_address(internet, refusal):
    internet.add_moodle('http://uni.example', httpswwwroot='http://other.example')

    assert refusal('http://uni.example', allow_http=True).kind is SiteCheckKind.OTHER_ADDRESS


def test_letters_that_look_alike_can_be_told_apart(internet, refusal):
    # The first letter is Cyrillic.
    internet.add_moodle('https://uni.example', httpswwwroot='https://\u0430pple.example')

    assert refusal('uni.example').host == 'xn--pple-43d.example'


def test_the_host_in_the_question_is_the_one_that_would_be_asked(internet, refusal):
    "An older rule for such names turns the sharp s into ss."
    internet.add_moodle('https://uni.example', httpswwwroot='https://pa\u00dfbank.example')
    internet.add_moodle('https://xn--strae-oqa.example', httpswwwroot='https://strasse.example')

    assert refusal('uni.example').host == 'xn--pabank-cta.example'
    assert refusal('stra\u00dfe.example').kind is SiteCheckKind.OTHER_ADDRESS


# --- What is no way in ---


@pytest.mark.parametrize('switch', ['enablewebservices', 'enablemobilewebservice'])
@pytest.mark.parametrize('off', [0, '0', False])
def test_a_moodle_that_allows_no_apps_says_so(internet, refusal, switch, off):
    internet.add_moodle('https://uni.example', **{switch: off})

    assert refusal('uni.example').kind is SiteCheckKind.APPS_OFF


def test_maintenance_has_the_text_of_the_moodle(internet, refusal):
    internet.add_moodle(
        'https://uni.example',
        maintenanceenabled=1,
        maintenancemessage='<p>Until 5&nbsp;pm\u202e</p><b>Sorry</b>' + 'x' * 500,
    )

    error = refusal('uni.example')

    assert error.kind is SiteCheckKind.MAINTENANCE
    assert error.details.startswith('Until 5 pm Sorry')
    assert len(error.details) == 200


FAILURES = {
    'maintenance of the server': (503, SiteCheckKind.MAINTENANCE),
    'maintenance as an error': ({'error': 'x', 'errorcode': 'sitemaintenance'}, SiteCheckKind.MAINTENANCE),
    'server with a problem': (500, SiteCheckKind.SERVER_PROBLEM),
    'no page': (404, SiteCheckKind.NO_MOODLE),
    'web page': (200, SiteCheckKind.NO_MOODLE),
    'nobody': (unknown_host, SiteCheckKind.NOT_REACHABLE),
    'too slow': (lambda: requests.ConnectTimeout('slow'), SiteCheckKind.NOT_REACHABLE),
    'bad certificate': (refused_certificate, SiteCheckKind.CERTIFICATE),
    'an empty list': ([], SiteCheckKind.NO_MOODLE),
    'null': ([None], SiteCheckKind.NO_MOODLE),
    'a list in a list': ([[]], SiteCheckKind.NO_MOODLE),
    'no data': ([{'error': False}], SiteCheckKind.NO_MOODLE),
    'data of another type': ([{'error': False, 'data': 'x'}], SiteCheckKind.NO_MOODLE),
    'an address that is none': (settings_of('javascript:alert(1)'), SiteCheckKind.NO_MOODLE),
    'an address that hides its host': (settings_of('https://uni.example@evil.example'), SiteCheckKind.NO_MOODLE),
    'the word null': (JSON_NULL, SiteCheckKind.NO_MOODLE),
    'an error without a code': ({'error': 'nope'}, SiteCheckKind.NO_MOODLE),
    'a code of another type': ({'error': 'x', 'errorcode': ['x']}, SiteCheckKind.NO_MOODLE),
    'an exception with a code of another type': (
        [{'error': True, 'exception': {'errorcode': {'a': 1}}}],
        SiteCheckKind.NO_MOODLE,
    ),
    'an address of another type': ([{'error': False, 'data': {'wwwroot': 7}}], SiteCheckKind.NO_MOODLE),
}


@pytest.mark.parametrize(('answer', 'kind'), FAILURES.values(), ids=FAILURES)
@pytest.mark.parametrize('typed', ['uni.example', 'http://uni.example/a/b/c/d/e/f', 'https://www.uni.example/moodle/'])
def test_every_failure_has_its_kind_and_few_requests(internet, refusal, answer, kind, typed):
    for host in ('uni.example', 'www.uni.example'):
        internet.hosts[f'https://{host}'] = answer

    assert refusal(typed).kind is kind
    assert len(internet.requests) <= MOST_REQUESTS


@pytest.mark.parametrize('blocked', [403, 404, 200])
def test_blocked_settings_leave_the_old_way_if_the_web_service_answers(internet, check, blocked):
    internet.hosts['https://uni.example'] = blocked
    internet.pages['https://uni.example/moodle' + WEB_SERVICE] = MISSING_TOKEN

    found = check('uni.example/moodle/course/view.php?id=3')

    assert found.site.url_base == 'https://uni.example/moodle/'
    assert not found.are_ways_known
    assert found.shows_password_form


def test_blocked_settings_leave_the_old_way_over_http_too(internet, check):
    internet.hosts['http://uni.example'] = 403
    internet.pages['http://uni.example' + WEB_SERVICE] = MISSING_TOKEN

    found = check('http://uni.example', allow_http=True)

    assert (found.site.url_base, found.are_ways_known) == ('http://uni.example/', False)


def test_an_odd_answer_of_the_web_service_is_no_moodle(internet, refusal):
    internet.hosts['https://uni.example'] = 404
    internet.pages['https://uni.example' + WEB_SERVICE] = b'[' * 100_000

    assert refusal('uni.example').kind is SiteCheckKind.NO_MOODLE


@pytest.mark.parametrize('allow_http', [True, False])
def test_a_website_that_answers_only_over_http_is_not_called_unreachable(internet, refusal, allow_http):
    internet.hosts['http://uni.example'] = 200

    assert refusal('http://uni.example', allow_http=allow_http).kind is SiteCheckKind.NO_MOODLE


def test_nobody_answers_to_somebody_who_accepts_http(internet, refusal):
    assert refusal('http://uni.example', allow_http=True).kind is SiteCheckKind.NOT_REACHABLE


def test_an_old_moodle_without_public_settings_leaves_the_old_way(internet, check):
    error = {'message': 'Can not find data record', 'errorcode': 'invalidrecord'}
    internet.pages['https://uni.example' + PUBLIC_CONFIG] = [{'error': True, 'exception': error}]

    assert not check('uni.example').are_ways_known


# --- What the login offers ---


def provider(name, address) -> dict:
    return {'name': name, 'url': address, 'iconurl': ''}


def test_providers_are_those_that_the_app_offers(internet, check):
    oauth = 'https://uni.example/auth/oauth2/login.php?id={}&wantsurl=%2F&sesskey=x'
    internet.add_moodle(
        'https://uni.example',
        tool_mobile_disabledfeatures='CoreBlogDelegate,NoDelegate_IdentityProvider_3',
        identityproviders=[
            provider('Microsoft &amp; <b>friends</b>', oauth.format(1)),
            provider('Switched off', oauth.format(3)),
            provider('Without a number', oauth.format('x')),
            provider('Broken', 'https://uni.example/auth/oauth2/[://x'),
            provider('Broken host', '//[://uni.example/auth/oauth2/login.php'),
            provider('Somebody else', 'https://evil.example/auth/oauth2/login.php?id=4'),
            provider(None, oauth.format(5)),
            {'name': 'No address'},
            None,
        ],
    )

    found = check('uni.example')

    assert found.providers == (IdentityProvider('Microsoft & friends', 1),)


def test_shibboleth_and_cas_are_reached_through_the_login_page(internet, check):
    shibboleth = provider('University', 'https://uni.example/auth/shibboleth/index.php')
    internet.add_moodle('https://uni.example', identityproviders=[shibboleth], showloginform=0)

    found = check('uni.example')

    assert (found.providers, found.has_login_of_the_university, found.shows_password_form) == ((), True, False)


@pytest.mark.parametrize('name', [None, 5, '', '\u202e\u200b', '<b></b>'])
def test_without_a_name_the_host_is_the_name(internet, check, name):
    internet.add_moodle('https://uni.example', sitename=name)

    assert check('uni.example').name == 'uni.example'


def test_a_hostile_name_becomes_one_short_line(internet, check):
    internet.add_moodle('https://uni.example', sitename='A\n\x1b[31mB\u202e <script>C</script>' + 'x' * 500)

    name = check('uni.example').name

    assert name.startswith('A [31mB C')
    assert len(name) == 80


@pytest.mark.parametrize(
    ('address', 'expected'),
    [
        ('https://uni.example/reset', 'https://uni.example/reset'),
        ('mailto:a@b.c', ''),
        ('javascript:x', ''),
        (None, ''),
    ],
)
def test_only_a_web_page_helps_with_a_forgotten_password(internet, check, address, expected):
    internet.add_moodle('https://uni.example', forgottenpasswordurl=address)

    assert check('uni.example').forgotten_password_url == expected


@pytest.mark.parametrize(
    ('setting', 'expected'),
    [
        (1, TypeOfLogin.APP),
        (2, TypeOfLogin.BROWSER),
        ('3', TypeOfLogin.EMBEDDED_BROWSER),
        (None, TypeOfLogin.APP),
        ({'a': 1}, TypeOfLogin.APP),
    ],
)
def test_type_of_login_is_known(internet, check, setting, expected):
    internet.add_moodle('https://uni.example', typeoflogin=setting)

    assert check('uni.example').type_of_login is expected


@pytest.mark.parametrize(
    ('launch_address', 'expected'),
    [
        ('https://uni.example/verwaltung/tool/mobile/launch.php', 'verwaltung/tool/mobile/launch.php'),
        ('https://uni.example/../evil/tool/mobile/launch.php', LAUNCH_PAGE),
        ('https://uni.example/course/view.php?x=/tool/mobile/launch.php', LAUNCH_PAGE),
        ('https://evil.example/admin/tool/mobile/launch.php', LAUNCH_PAGE),
        (None, LAUNCH_PAGE),
        (5, LAUNCH_PAGE),
    ],
)
def test_a_site_can_rename_the_folder_of_the_launch_page(internet, check, launch_address, expected):
    internet.add_moodle('https://uni.example', launchurl=launch_address)

    assert check('uni.example').launch_page == expected


# --- A password for the web server ---


@pytest.mark.parametrize(
    'typed',
    ['HTTPS://u:geheim@Uni.example', 'https://u:geheim@uni.example:443/login/index.php', 'u:geheim@uni.example'],
)
def test_the_password_for_the_web_server_stays_in_the_address(internet, check, typed):
    internet.add_moodle('https://uni.example')
    internet.pages['https://uni.example:443' + PUBLIC_CONFIG] = settings_of('https://uni.example')

    assert check(typed).site.url_base == 'https://u:geheim@uni.example/'


def test_the_password_for_the_web_server_never_goes_to_another_host(internet, refusal, caplog):
    caplog.set_level(logging.DEBUG)
    internet.add_moodle('https://other.example')
    internet.hosts['https://uni.example'] = 'https://other.example/'

    question = refusal('https://u:geheim@uni.example')

    assert question.address == 'https://other.example/'
    others = [request for request in internet.requests if 'other.example' in request.url]
    assert others
    assert not any('Authorization' in request.headers for request in others)
    assert 'geheim' not in caplog.text + str(question)


# --- Requests ---


def test_the_check_asks_like_the_app_and_logs_no_view(session, fake_moodle):
    check_site(session, fake_moodle.base_url, allow_http=True)

    assert len(fake_moodle.requests) == 1
    method, address = fake_moodle.requests[0].split()
    assert (method, urlsplit(address).path) == ('GET', PUBLIC_CONFIG)
    assert json.loads(parse_qs(urlsplit(address).query)['args'][0])[0]['methodname'] == 'tool_mobile_get_public_config'
    assert fake_moodle.requests_that_log_a_view == []


def test_an_endless_answer_is_not_read_to_its_end(session, httpserver):
    sent = []

    def send_much(_request):
        def parts():
            for _ in range(1000):
                sent.append(1)
                yield b' ' * 100_000

        return Response(parts(), content_type='application/json')

    # In place of the fake Moodle
    httpserver.clear()
    httpserver.expect_request(re.compile('.*')).respond_with_handler(send_much)

    with pytest.raises(SiteCheckError) as error:
        check_site(session, httpserver.url_for('/'), allow_http=True)

    assert error.value.kind is SiteCheckKind.NO_MOODLE
    assert len(sent) < 1000


def test_a_real_certificate_that_nobody_signed_is_refused(session, https_moodle):
    with pytest.raises(SiteCheckError) as error:
        check_site(session, https_moodle.base_url)

    assert error.value.kind is SiteCheckKind.CERTIFICATE
    assert https_moodle.requests == []


def test_every_kind_has_a_text():
    for kind in SiteCheckKind:
        assert re.fullmatch(r'[A-Z].*[.]', str(SiteCheckError(kind, host='uni.example')))
    assert site_check.SiteCheckError(SiteCheckKind.MAINTENANCE, 'Until 5 pm').details == 'Until 5 pm'


# --- The other address that a Moodle names ---


def test_the_moodle_at_the_other_address_is_found_with_its_ways(internet, session):
    internet.pages['https://old.example' + PUBLIC_CONFIG] = settings_of('https://new.example')
    internet.pages['https://new.example' + PUBLIC_CONFIG] = settings_of('https://new.example', sitename='New')

    found = find_moodle(session, 'old.example')

    assert (found.site_check.name, found.site_check.host) == ('New', 'new.example')
    assert found.is_at_another_address
    assert not find_moodle(session, 'new.example').is_at_another_address


def test_one_consent_to_http_counts_for_both_addresses(internet, session):
    internet.pages['http://old.example' + PUBLIC_CONFIG] = settings_of('http://new.example')
    internet.pages['http://new.example' + PUBLIC_CONFIG] = settings_of('http://new.example')

    with pytest.raises(SiteCheckError) as error:
        find_moodle(session, 'old.example')
    found = find_moodle(session, 'old.example', allow_http=True)

    assert error.value.kind is SiteCheckKind.ONLY_HTTP
    assert found.is_at_another_address
    assert found.site_check.site.url_base == 'http://new.example/'


def test_the_consent_to_http_leaves_https_where_a_moodle_has_it(internet, session):
    for scheme in ('https', 'http'):
        internet.pages[f'{scheme}://old.example' + PUBLIC_CONFIG] = settings_of('http://new.example')
    internet.pages['http://new.example' + PUBLIC_CONFIG] = settings_of('http://new.example')

    found = find_moodle(session, 'me:pw@old.example', allow_http=True)

    assert found.site_check.site.url_base == 'http://new.example/'
    assert [address for address in internet.addresses if address.startswith('http://old.example')] == []


def test_moodles_that_name_each_other_come_to_an_end(internet, session):
    internet.pages['https://a.example' + PUBLIC_CONFIG] = settings_of('https://b.example')
    internet.pages['https://b.example' + PUBLIC_CONFIG] = settings_of('https://a.example')

    with pytest.raises(SiteCheckError) as error:
        find_moodle(session, 'a.example')

    assert error.value.kind is SiteCheckKind.NO_MOODLE


def test_after_a_stop_nothing_more_is_asked(internet, session):
    internet.hosts['https://uni.example'] = 404

    with pytest.raises(CheckStoppedError):
        find_moodle(session, 'uni.example/a/b', has_to_stop=lambda: len(internet.requests) == 1)

    assert len(internet.requests) == 1
