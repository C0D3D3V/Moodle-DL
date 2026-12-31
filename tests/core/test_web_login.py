"""The login on a web page: which address is opened, and which answers are taken."""

import base64
import dataclasses
import io
import logging
import re
from urllib.parse import parse_qs, quote, urlsplit

import pytest
import requests

from moodle_dl.censoring import censor
from moodle_dl.core.public_settings import IdentityProvider
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import SiteCheck, check_site
from moodle_dl.core.web_login import (
    NextStep,
    WebAnswerError,
    WebAnswerProblem,
    WebLogin,
    check_web_answer,
    start_web_login,
)
from moodle_dl.moodle.login_guard import UnencryptedMoodleError
from moodle_dl.moodle.request_helper import (
    RequestHelper,
)
from moodle_dl.types import MoodleURL
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN
from tests.fake_web_login import PUBLIC_CONFIG, make_answer
from tests.logins import log_in_with_password, log_in_with_web_answer

LAUNCH_PAGE = 'admin/tool/mobile/launch.php'
OTHER_TOKEN = '0f' * 16
SITE = MoodleURL(False, 'moodle.invalid', '/')


@pytest.fixture
def session(configured):
    config, opts = configured
    return Session(opts, config)


@pytest.fixture
def start(session, fake_moodle):
    return lambda: start_web_login(check_site(session, fake_moodle.base_url, allow_http=True))


def passport_of(login) -> str:
    return parse_qs(urlsplit(login.start_address).query)['passport'][0]


def answer_for(login, token=TOKEN, private_token=PRIVATE_TOKEN, wwwroot=None, scheme='moodlemobile') -> str:
    return make_answer(
        wwwroot or login.site.url_base.rstrip('/'), passport_of(login), token, private_token, scheme=scheme
    )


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


def test_with_blocked_settings_the_login_page_can_still_be_tried():
    login = start_web_login(SiteCheck(SITE, 'https://moodle.invalid', 'Moodle', are_ways_known=False))

    assert login.start_address.startswith(f'https://moodle.invalid/{LAUNCH_PAGE}?')
    assert login.shows_an_error_first


def test_the_address_for_the_browser_has_no_password_of_the_web_server():
    "Every user of the computer can see what a browser is started with."
    site = MoodleURL(False, 'user:geheim@moodle.invalid', '/')
    login = start_web_login(SiteCheck(site, 'https://moodle.invalid', 'Moodle'))

    assert 'geheim' not in login.start_address + login.login_address + login.logout_address


PROVIDER = IdentityProvider('Nordhaven Account', 4)


def test_a_provider_is_opened_directly_and_needs_no_page_with_an_error():
    site_check = SiteCheck(SITE, 'https://moodle.invalid', 'Moodle', providers=(PROVIDER,))

    login = start_web_login(site_check, PROVIDER)
    second = login.start_again()

    for one in (login, second):
        assert parse_qs(urlsplit(one.start_address).query)['oauthsso'] == ['4']
        assert not one.shows_an_error_first
    assert 'oauthsso' not in start_web_login(site_check).start_address
    with pytest.raises(ValueError, match='provider'):
        start_web_login(site_check, IdentityProvider('Another', 5))


def test_a_consent_to_http_counts_for_one_login():
    login = WebLogin(SiteCheck(SITE, 'https://moodle.invalid', 'Moodle'))

    allowed = login.start_again(may_be_unencrypted=True)

    assert not login.may_be_unencrypted
    assert allowed.may_be_unencrypted


def test_a_password_that_a_redirect_would_send_over_http_is_not_sent(session, https_moodle, fake_moodle):
    session.opts.skip_cert_verify = True
    page = '/login/token.php'
    https_moodle.web_login.redirects[page] = fake_moodle.base_url.rstrip('/') + page

    with pytest.raises(UnencryptedMoodleError) as error:
        log_in_with_password(session, check_site(session, https_moodle.base_url).site, 'student', 'geheim')

    assert fake_moodle.requests == []
    assert fake_moodle.domain not in str(error.value)


def test_a_redirect_to_a_broken_address_is_a_failed_connection(session):
    "The test server refuses to send such an address."
    response = requests.Response()
    response.status_code, response.url, response.headers['Location'] = 302, SITE.url_base, 'https://[bad/'
    response.raw = io.BytesIO()

    with pytest.raises(requests.exceptions.InvalidURL):
        RequestHelper(session.config, session.opts, SITE, None)._note_redirect(response)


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


def test_an_answer_can_be_checked_again_until_the_login_ends(session, start):
    login = start()
    check_web_answer(session, login, answer_for(login))

    log_in_with_web_answer(session, login, answer_for(login))

    assert session.config.get_token() == TOKEN


def test_after_the_user_gave_up_no_answer_fits(start):
    login = start()
    login.end()

    with pytest.raises(WebAnswerError):
        login.read_answer(answer_for(login))


def test_nothing_of_a_login_can_be_logged(session, start, fake_moodle, caplog):
    caplog.set_level(logging.DEBUG)
    fake_moodle.accepted_tokens.add(OTHER_TOKEN)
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
