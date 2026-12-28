"""The login on a web page: which address is opened, and which answers are taken."""

import base64
import dataclasses
import logging
import re
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from werkzeug import Response

from moodle_dl.censoring import censor
from moodle_dl.core import web_login
from moodle_dl.core.session import Session
from moodle_dl.core.web_login import (
    NextStep,
    TypeOfLogin,
    UnencryptedMoodleError,
    WebAnswerError,
    WebAnswerProblem,
    log_in_with_web_answer,
    start_web_login,
)
from moodle_dl.failures import LoginFailureKind, classify_failed_login
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import NoWebServiceError, RequestHelper, RequestRejectedError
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


def test_https_is_never_given_up_silently(session, fake_moodle, monkeypatch):
    public_config = {'wwwroot': 'http://moodle.invalid', 'typeoflogin': 2}
    monkeypatch.setattr(RequestHelper, 'fetch_public_config', lambda _client: public_config)

    with pytest.raises(UnencryptedMoodleError, match='without encryption'):
        start_web_login(session, MoodleService.parse_moodle_url('https://moodle.invalid'))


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
    'an address of another type': [{'error': False, 'data': {'wwwroot': 7}}],
}


@pytest.mark.parametrize('answer', NOT_A_MOODLE.values(), ids=NOT_A_MOODLE)
def test_an_answer_that_is_not_of_a_moodle_is_told_apart(start, fake_moodle, answer):
    fake_moodle.web_login.public_config_answer = answer

    with pytest.raises(ConnectionError) as error:
        start()

    assert classify_failed_login(error.value) is LoginFailureKind.APP_ACCESS


@pytest.mark.parametrize('switch', ['enablewebservices', 'enablemobilewebservice'])
def test_a_moodle_that_allows_no_apps_says_so_before_the_login(start, fake_moodle, switch):
    with_config(fake_moodle, **{switch: 0})

    with pytest.raises(NoWebServiceError):
        start()


def test_an_error_of_moodle_keeps_its_code(start, fake_moodle):
    error = {'message': 'Can not find data record', 'errorcode': 'invalidrecord'}
    fake_moodle.web_login.public_config_answer = [{'error': True, 'exception': error}]

    with pytest.raises(RequestRejectedError) as raised:
        start()

    assert raised.value.error_code == 'invalidrecord'


# --- Steps of a browser ---


def test_steps_with_the_default_settings_of_moodle(start):
    login = start()

    pages = [LAUNCH_PAGE, 'login/index.php', None, LAUNCH_PAGE]
    steps = [login.find_next_step(page) for page in pages]

    assert steps == [NextStep.OPEN_THE_LOGIN_PAGE, NextStep.WAIT, NextStep.WAIT, NextStep.GIVE_UP]


@pytest.mark.parametrize('home', ['', 'my/', 'my/courses.php'])
def test_a_login_that_forgets_its_target_is_led_back_once(start, fake_moodle, home):
    fake_moodle.web_login.type_of_login = 2
    login = start()

    steps = [login.find_next_step(page) for page in (None, home, home)]

    assert steps == [NextStep.WAIT, NextStep.OPEN_THE_START_AGAIN, NextStep.GIVE_UP]


def test_an_error_of_a_moodle_with_web_login_is_the_end(start, fake_moodle):
    fake_moodle.web_login.type_of_login = 2

    assert start().find_next_step(LAUNCH_PAGE) is NextStep.GIVE_UP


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
