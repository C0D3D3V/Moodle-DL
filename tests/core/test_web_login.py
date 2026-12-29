"""The login on a web page: which address is opened, and which answers are taken."""

import base64
import dataclasses
import logging
import re
from urllib.parse import parse_qs, quote, urlsplit

import pytest
import requests
from werkzeug import Response

from moodle_dl.censoring import censor
from moodle_dl.core import web_login
from moodle_dl.core.login import log_in_with_password
from moodle_dl.core.session import Session
from moodle_dl.core.web_login import (
    NextStep,
    TypeOfLogin,
    WebAnswerError,
    WebAnswerProblem,
    log_in_with_web_answer,
    start_web_login,
)
from moodle_dl.failures import LoginFailureKind, classify_failed_login
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import (
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
    UnencryptedMoodleError,
)
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN
from tests.fake_web_login import PUBLIC_CONFIG, make_answer

LAUNCH_PAGE = 'admin/tool/mobile/launch.php'
OTHER_TOKEN = '0f' * 16


@pytest.fixture
def session(configured):
    config, opts = configured
    return Session(opts, config)


@pytest.fixture
def start(session, fake_moodle):
    return lambda: start_web_login(session, MoodleService.parse_moodle_url(fake_moodle.base_url))


def passport_of(login) -> str:
    return parse_qs(urlsplit(login.start_address).query)['passport'][0]


def answer_for(login, token=TOKEN, private_token=PRIVATE_TOKEN, wwwroot=None, scheme='moodlemobile') -> str:
    return make_answer(
        wwwroot or login.site.url_base.rstrip('/'), passport_of(login), token, private_token, scheme=scheme
    )


def with_config(site, **changes):
    site.web_login.public_config_answer = [{'error': False, 'data': site.web_login.public_config() | changes}]


# --- Start ---


def test_the_address_asks_for_a_page_that_shows_the_answer(start, fake_moodle):
    login = start()

    address = urlsplit(login.start_address)
    assert f'{address.scheme}://{address.netloc}{address.path}' == fake_moodle.base_url + LAUNCH_PAGE
    query = {name: values[0] for name, values in parse_qs(address.query).items()}
    assert (query['service'], query['confirmed']) == ('moodle_mobile_app', '1')
    assert login.login_address == fake_moodle.base_url + 'login/index.php'
    assert [request.partition('?')[0] for request in fake_moodle.requests] == [f'GET {PUBLIC_CONFIG}']


def test_a_new_try_at_the_same_moodle_takes_only_its_own_answer(start, fake_moodle):
    fake_moodle.web_login.type_of_login = 2
    first = start()

    second = first.start_again()

    assert (second.site, second.type_of_login, second.login_address) == (
        first.site,
        first.type_of_login,
        first.login_address,
    )
    assert second.read_answer(answer_for(second)) == (TOKEN, PRIVATE_TOKEN)
    for login, answer in ((second, answer_for(first)), (first, answer_for(first))):
        with pytest.raises(WebAnswerError, match='another login'):
            login.read_answer(answer)
    assert len(fake_moodle.requests) == 1


def test_each_login_has_a_new_long_passport(start):
    passports = {passport_of(start()) for _ in range(20)}

    assert len(passports) == 20
    assert all(re.fullmatch('[0-9a-f]{32}', passport) for passport in passports)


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
def test_type_of_login_is_known(start, fake_moodle, setting, expected):
    with_config(fake_moodle, typeoflogin=setting)

    login = start()

    assert login.type_of_login is expected
    assert login.shows_an_error_first is (expected is TypeOfLogin.APP)


@pytest.mark.parametrize(
    ('launch_page', 'expected'),
    [
        ('/verwaltung/tool/mobile/launch.php', 'verwaltung/tool/mobile/launch.php'),
        ('/../evil/tool/mobile/launch.php', LAUNCH_PAGE),
        ('/course/view.php?x=/tool/mobile/launch.php', LAUNCH_PAGE),
    ],
)
def test_a_site_can_rename_the_folder_of_the_page(start, fake_moodle, launch_page, expected):
    with_config(fake_moodle, launchurl=fake_moodle.web_login.wwwroot + launch_page)

    login = start()

    assert login.launch_page == expected
    assert login.start_address.startswith(fake_moodle.base_url + expected + '?')


@pytest.mark.parametrize('launch_address', [None, 5, 'https://evil.invalid/admin/tool/mobile/launch.php'])
def test_a_launch_page_of_another_site_is_not_opened(start, fake_moodle, launch_address):
    with_config(fake_moodle, launchurl=launch_address)

    assert start().start_address.startswith(fake_moodle.base_url + LAUNCH_PAGE + '?')


def test_a_password_for_the_web_server_stays_in_the_address(session, fake_moodle):
    address = fake_moodle.base_url.replace('://', '://student:geheim@')

    login = start_web_login(session, MoodleService.parse_moodle_url(address))

    assert login.site.url_base == address


@pytest.mark.parametrize(
    'typed', ['HTTPS://u:geheim@Moodle.invalid', 'https://u:geheim@moodle.invalid:443/login/index.php']
)
def test_the_password_for_the_web_server_also_stays_with_another_spelling(session, monkeypatch, typed):
    monkeypatch.setattr(RequestHelper, 'fetch_public_config', lambda _client: {'wwwroot': 'https://moodle.invalid'})

    login = start_web_login(session, MoodleService.parse_moodle_url(typed))

    assert login.site.url_base == 'https://u:geheim@moodle.invalid/'


def test_the_password_for_the_web_server_never_goes_to_another_host(session, monkeypatch):
    monkeypatch.setattr(RequestHelper, 'fetch_public_config', lambda _client: {'wwwroot': 'https://other.invalid'})

    login = start_web_login(session, MoodleService.parse_moodle_url('https://u:geheim@moodle.invalid'))

    assert login.start_address.startswith('https://other.invalid/')


def test_the_real_address_of_the_moodle_is_used(session, fake_moodle, other_name_of_the_moodle):
    login = start_web_login(session, MoodleService.parse_moodle_url(other_name_of_the_moodle))

    assert login.site.url_base == fake_moodle.base_url


@pytest.fixture
def other_name_of_the_moodle(fake_moodle, monkeypatch):
    "A Moodle that is called by another name refuses the question, and its pages lead to the real one."
    other_name = 'http://other.invalid/'
    ask = RequestHelper._get_without_login

    def answer_for_both_names(client, url, allow_redirects):
        if not url.startswith(other_name):
            return ask(client, url, allow_redirects)
        fake_moodle.web_login.public_config_answer = {'error': 'Moved', 'errorcode': 'redirecterrordetected'}
        response = ask(client, url.replace(other_name, fake_moodle.base_url), allow_redirects)
        fake_moodle.web_login.public_config_answer = None
        if 'login/index.php' in url:
            response.status_code = 303
            response.headers['Location'] = fake_moodle.base_url + 'login/index.php'
        return response

    monkeypatch.setattr(RequestHelper, '_get_without_login', answer_for_both_names)
    return other_name


def test_a_moodle_that_knows_only_https_leads_to_its_home_page(session, monkeypatch):
    def answer(client):
        if client.url_base.startswith('http://'):
            raise RequestRejectedError('Moved', 'redirecterrordetected')
        return {'wwwroot': 'https://moodle.invalid'}

    monkeypatch.setattr(RequestHelper, 'fetch_public_config', answer)
    monkeypatch.setattr(RequestHelper, 'fetch_redirect', lambda *_: (303, 'https://moodle.invalid'))

    login = start_web_login(session, MoodleService.parse_moodle_url('http://moodle.invalid'))

    assert login.site.url_base == 'https://moodle.invalid/'


@pytest.mark.parametrize('target', ['https://other.invalid/', 'https://moodle.invalid/start/', '/', 'javascript:x'])
def test_other_redirects_do_not_name_the_moodle(session, monkeypatch, target):
    def refuse(_client):
        raise RequestRejectedError('Moved', 'redirecterrordetected')

    monkeypatch.setattr(RequestHelper, 'fetch_public_config', refuse)
    monkeypatch.setattr(RequestHelper, 'fetch_redirect', lambda *_: (303, target))

    with pytest.raises(RequestRejectedError):
        start_web_login(session, MoodleService.parse_moodle_url('https://moodle.invalid/moodle'))


def test_https_is_never_given_up_silently(session, monkeypatch):
    public_config = {'wwwroot': 'http://moodle.invalid', 'typeoflogin': 2}
    monkeypatch.setattr(RequestHelper, 'fetch_public_config', lambda _client: public_config)

    with pytest.raises(UnencryptedMoodleError, match='without encryption'):
        start_web_login(session, MoodleService.parse_moodle_url('https://moodle.invalid'))
    login = start_web_login(session, MoodleService.parse_moodle_url('http://moodle.invalid'))
    assert login.may_be_unencrypted


LOGINS_THAT_ASK_THE_MOODLE = {
    'web page': (PUBLIC_CONFIG, start_web_login),
    'password': ('/login/token.php', lambda session, site: log_in_with_password(session, site, 'student', 'geheim')),
}


def test_a_redirect_to_a_broken_address_is_a_failed_connection(session):
    "The test server refuses to send such an address."
    site = MoodleService.parse_moodle_url('https://moodle.invalid')
    response = requests.Response()
    response.status_code, response.url, response.headers['Location'] = 302, site.url_base, 'https://[bad/'

    with pytest.raises(requests.exceptions.InvalidURL):
        RequestHelper(session.config, session.opts, site, None)._refuse_to_give_up_encryption(response)


def test_somebody_who_asked_for_http_can_be_led_there(session, https_moodle, fake_moodle):
    session.opts.skip_cert_verify = True
    fake_moodle.web_login.redirects[PUBLIC_CONFIG] = https_moodle.base_url.rstrip('/') + '/way'
    https_moodle.web_login.redirects['/way'] = fake_moodle.base_url + 'end'
    fake_moodle.web_login.redirects['/end'] = https_moodle.base_url.rstrip('/') + PUBLIC_CONFIG

    login = start_web_login(session, MoodleService.parse_moodle_url(fake_moodle.base_url))

    assert login.site.url_base == https_moodle.base_url


@pytest.mark.parametrize(('page', 'log_in'), LOGINS_THAT_ASK_THE_MOODLE.values(), ids=LOGINS_THAT_ASK_THE_MOODLE)
def test_a_redirect_to_http_is_not_followed(session, https_moodle, fake_moodle, page, log_in):
    session.opts.skip_cert_verify = True
    https_moodle.web_login.redirects[page] = fake_moodle.base_url.rstrip('/') + page

    with pytest.raises(UnencryptedMoodleError):
        log_in(session, MoodleService.parse_moodle_url(https_moodle.base_url))

    assert fake_moodle.requests == []


NOT_A_MOODLE = {
    'a web page': Response('<html>Welcome</html>', content_type='text/html'),
    'not found': Response('Not found', status=404),
    'an empty list': [],
    'a text': 'hello',
    'null': [None],
    'a list in a list': [[]],
    'no data': [{'error': False}],
    'data of another type': [{'error': False, 'data': 'x'}],
    'an address that is none': [{'error': False, 'data': {'wwwroot': 'javascript:alert(1)'}}],
    'an address that hides its host': [{'error': False, 'data': {'wwwroot': 'https://moodle.example@evil.invalid'}}],
    'an address of another type': [{'error': False, 'data': {'wwwroot': 7}}],
}


@pytest.mark.parametrize('answer', NOT_A_MOODLE.values(), ids=NOT_A_MOODLE)
def test_an_answer_that_is_not_of_a_moodle_is_told_apart(start, fake_moodle, answer):
    fake_moodle.web_login.public_config_answer = answer

    with pytest.raises(ConnectionError) as error:
        start()

    assert classify_failed_login(error.value) is LoginFailureKind.APP_ACCESS


@pytest.mark.parametrize('switch', ['enablewebservices', 'enablemobilewebservice'])
@pytest.mark.parametrize('off', [0, '0', False])
def test_a_moodle_that_allows_no_apps_says_so_before_the_login(start, fake_moodle, switch, off):
    with_config(fake_moodle, **{switch: off})

    with pytest.raises(NoWebServiceError):
        start()


def test_an_error_of_moodle_keeps_its_code(start, fake_moodle):
    error = {'message': 'Can not find data record', 'errorcode': 'invalidrecord'}
    fake_moodle.web_login.public_config_answer = [{'error': True, 'exception': error}]

    with pytest.raises(RequestRejectedError) as raised:
        start()

    assert raised.value.error_code == 'invalidrecord'


# --- Steps of a browser ---

LOGIN, HOME, MY, ELSEWHERE = 'login/index.php', '', 'my/', None
WAIT, TO_LOGIN, TO_START = NextStep.WAIT, NextStep.OPEN_THE_LOGIN_PAGE, NextStep.OPEN_THE_START_AGAIN
GIVE_UP, TRY_AT_LOGIN = NextStep.GIVE_UP, NextStep.GIVE_UP_AT_THE_LOGIN_PAGE

# The type of login, and what happens on each page. A star says that somebody is logged in there.
WAYS_THROUGH_THE_PAGES = {
    'default settings': (1, [(LAUNCH_PAGE, TO_LOGIN), (LOGIN, WAIT), (ELSEWHERE, WAIT)]),
    'home page before the login': (
        1,
        [(LAUNCH_PAGE, TO_LOGIN), (LOGIN, WAIT), (HOME, WAIT), (LOGIN, WAIT), (HOME, WAIT), (LOGIN, WAIT)],
    ),
    'second factor of Moodle': (1, [(LAUNCH_PAGE, TO_LOGIN), (LOGIN, WAIT), (f'{LAUNCH_PAGE}*', TRY_AT_LOGIN)]),
    'the start is opened again by hand': (1, [(LAUNCH_PAGE, TO_LOGIN), (LOGIN, WAIT), (LAUNCH_PAGE, TO_LOGIN)]),
    'login that Moodle 4.1 forgets': (
        1,
        [
            (LAUNCH_PAGE, TO_LOGIN),
            (LOGIN, WAIT),
            (MY, TO_START),
            (LAUNCH_PAGE, TRY_AT_LOGIN),
            (LOGIN, WAIT),
            (MY, GIVE_UP),
        ],
    ),
    'login that a plugin forgets': (2, [(LOGIN, WAIT), (ELSEWHERE, WAIT), (f'{HOME}*', TO_START), (LOGIN, WAIT)]),
    'home page before the login of a university': (2, [(LOGIN, WAIT), (HOME, WAIT), (LOGIN, WAIT), (MY, TO_START)]),
    'error of launch.php': (2, [(LAUNCH_PAGE, GIVE_UP)]),
}


@pytest.mark.parametrize(('type_of_login', 'way'), WAYS_THROUGH_THE_PAGES.values(), ids=WAYS_THROUGH_THE_PAGES)
def test_way_through_the_pages(start, fake_moodle, type_of_login, way):
    fake_moodle.web_login.type_of_login = type_of_login
    login = start()

    steps = [login.find_next_step(page and page.rstrip('*'), (page or '').endswith('*')) for page, _ in way]

    assert steps == [step for _, step in way]


def test_a_login_that_leads_in_a_circle_ends(start):
    login = start()

    steps = [login.find_next_step(LAUNCH_PAGE, False) for _ in range(30)]

    assert steps[0] is TO_LOGIN
    assert set(steps[10:]) == {GIVE_UP}


# --- Answers ---

FORMS_OF_A_COPIED_ANSWER = {
    'as it is': lambda answer: answer,
    'spaces around': lambda answer: f'  {answer} \n',
    'line break inside': lambda answer: f'{answer[:60]}\n{answer[60:]}',
    'slash of windows': lambda answer: answer + '/',
    'number sign': lambda answer: answer + '#',
    'slash and fragment': lambda answer: answer + '/#top',
    'encoded': lambda answer: 'moodlemobile://token=' + quote(answer.partition('token=')[2], safe=''),
}


@pytest.mark.parametrize('copy', FORMS_OF_A_COPIED_ANSWER.values(), ids=FORMS_OF_A_COPIED_ANSWER)
@pytest.mark.parametrize('scheme', ['moodlemobile', 'moodledl', 'uni-app.2'])
def test_the_answer_of_this_login_is_saved(session, start, scheme, copy):
    login = start()

    log_in_with_web_answer(session, login, copy(answer_for(login, scheme=scheme)))

    assert (session.config.get_token(), session.config.get_privatetoken()) == (TOKEN, PRIVATE_TOKEN)


def test_the_private_token_can_be_missing(start):
    login = start()

    assert login.read_answer(answer_for(login, private_token=None)) == (TOKEN, None)


def test_the_signature_of_a_moodle_behind_a_proxy_can_have_the_other_scheme(start):
    login = start()
    wwwroot = login.site.url_base.rstrip('/').replace('http://', 'https://')

    assert login.read_answer(answer_for(login, wwwroot=wwwroot))[0] == TOKEN


def test_an_answer_that_was_cut_anywhere_is_never_saved(session, start, workdir):
    before = (workdir / 'config.json').read_bytes()
    login = start()

    for answer in (answer_for(login), answer_for(login, private_token=None)):
        for length in range(len(answer)):
            with pytest.raises(WebAnswerError) as error:
                log_in_with_web_answer(session, login, answer[:length])
            assert error.value.problem in (WebAnswerProblem.INCOMPLETE, WebAnswerProblem.NO_ANSWER)

    assert (workdir / 'config.json').read_bytes() == before


def coded(text: str) -> str:
    return 'moodlemobile://token=' + base64.b64encode(text.encode()).decode()


BAD_ANSWERS = {
    'nothing': (lambda login: '', WebAnswerProblem.NO_ANSWER),
    'the address of the page': (lambda login: login.start_address, WebAnswerProblem.NO_ANSWER),
    'only the token': (lambda login: TOKEN, WebAnswerProblem.NO_ANSWER),
    'a page with a token': (lambda login: 'https://moodle.invalid/?token=TmV2ZXI=', WebAnswerProblem.NO_ANSWER),
    'other signs': (lambda login: 'moodlemobile://token=\u00e4\u00f6', WebAnswerProblem.INCOMPLETE),
    'bytes that are no text': (lambda login: 'moodlemobile://token=/////w==', WebAnswerProblem.INCOMPLETE),
    'no parts': (lambda login: coded('hello'), WebAnswerProblem.INCOMPLETE),
    'too many parts': (lambda login: coded(f'a:::{TOKEN}:::{PRIVATE_TOKEN}:::x'), WebAnswerProblem.INCOMPLETE),
    'no signature': (lambda login: coded(f':::{TOKEN}'), WebAnswerProblem.OTHER_LOGIN),
    'made by somebody else': (
        lambda login: make_answer(login.site.url_base.rstrip('/'), 'other', TOKEN),
        WebAnswerProblem.OTHER_LOGIN,
    ),
    'of another moodle': (
        lambda login: answer_for(login, wwwroot='https://other.invalid'),
        WebAnswerProblem.OTHER_LOGIN,
    ),
    'short token': (lambda login: answer_for(login, token=TOKEN[:-1]), WebAnswerProblem.INCOMPLETE),
    'token with other signs': (lambda login: answer_for(login, token='-' * 32), WebAnswerProblem.INCOMPLETE),
    'empty private token': (
        lambda login: coded(
            base64.b64decode(answer_for(login, private_token=None).partition('token=')[2]).decode() + ':::'
        ),
        WebAnswerProblem.INCOMPLETE,
    ),
}


@pytest.mark.parametrize(('make', 'problem'), BAD_ANSWERS.values(), ids=BAD_ANSWERS)
def test_a_bad_answer_says_what_is_wrong_and_the_right_one_still_fits(session, start, workdir, make, problem):
    before = (workdir / 'config.json').read_bytes()
    login = start()

    with pytest.raises(WebAnswerError) as error:
        log_in_with_web_answer(session, login, make(login))

    assert error.value.problem is problem
    assert (workdir / 'config.json').read_bytes() == before
    log_in_with_web_answer(session, login, answer_for(login))


def test_an_answer_is_taken_only_once(session, start):
    login = start()
    answer = answer_for(login)
    log_in_with_web_answer(session, login, answer)

    with pytest.raises(WebAnswerError) as error:
        log_in_with_web_answer(session, login, answer)

    assert error.value.problem is WebAnswerProblem.OTHER_LOGIN


def test_an_answer_that_could_not_be_saved_can_be_tried_again(session, start, monkeypatch):
    login = start()
    with monkeypatch.context() as patch:
        patch.setattr(web_login, 'save_login', lambda *_: (_ for _ in ()).throw(OSError('disk full')))
        with pytest.raises(OSError, match='disk full'):
            log_in_with_web_answer(session, login, answer_for(login))

    log_in_with_web_answer(session, login, answer_for(login))

    assert session.config.get_token() == TOKEN


def test_after_the_user_gave_up_no_answer_fits(start):
    login = start()
    login.end()

    with pytest.raises(WebAnswerError):
        login.read_answer(answer_for(login))


def test_nothing_of_a_login_can_be_logged(session, start, caplog):
    caplog.set_level(logging.DEBUG)
    login = start()
    answer = answer_for(login, token=OTHER_TOKEN)
    signature = base64.b64decode(answer.partition('token=')[2]).decode().partition(':::')[0]

    log_in_with_web_answer(session, login, answer)

    secrets = (passport_of(login), answer.partition('token=')[2], signature, OTHER_TOKEN, PRIVATE_TOKEN)
    assert [secret for secret in secrets if secret in caplog.text + repr(login)] == []
    assert [secret for secret in secrets if secret in censor(f'{secrets} {login.start_address}')] == []


def test_a_bad_answer_is_censored_too(start):
    login = start()
    cut = answer_for(login, token=OTHER_TOKEN)[:-10]

    with pytest.raises(WebAnswerError) as error:
        login.read_answer(cut)

    assert cut.partition('token=')[2] not in censor(cut)
    assert cut.partition('token=')[2] not in str(error.value)


def test_the_real_site_is_saved(session, start, fake_moodle):
    login = start()

    log_in_with_web_answer(session, login, answer_for(login))

    assert dataclasses.asdict(session.config.get_moodle_URL()) == dataclasses.asdict(login.site)
