"""Which ways to log in are offered for which Moodle, and in which order."""

import pytest

from moodle_dl.core.login_ways import LoginWay, find_login_ways, may_refuse_the_built_in_browser
from moodle_dl.core.public_settings import IdentityProvider, TypeOfLogin
from moodle_dl.core.site_check import SiteCheck
from moodle_dl.types import MoodleURL

SITE = MoodleURL(False, 'moodle.invalid', '/')
PROVIDERS = (IdentityProvider('Microsoft', 1), IdentityProvider('Nordhaven', 2))
PROVIDER, PAGE, BROWSER, PASSWORD, TOKEN = LoginWay
UNIVERSITY = {'has_login_of_the_university': True}
NO_FORM = {'shows_password_form': False}
MOODLES = {
    'form': ({}, [PASSWORD]),
    'browser': ({'type_of_login': TypeOfLogin.BROWSER, 'providers': PROVIDERS}, [PAGE, BROWSER]),
    'embedded browser': ({'type_of_login': TypeOfLogin.EMBEDDED_BROWSER}, [PAGE, BROWSER]),
    'shibboleth': (UNIVERSITY | NO_FORM, [PAGE, BROWSER]),
    'shibboleth and providers': (UNIVERSITY | NO_FORM | {'providers': PROVIDERS}, [PAGE, BROWSER]),
    'nothing': (NO_FORM, [PAGE, BROWSER]),
    'providers': (NO_FORM | {'providers': PROVIDERS}, [PROVIDER]),
    'providers and form': ({'providers': PROVIDERS}, [PROVIDER, PASSWORD]),
    'shibboleth and form': (UNIVERSITY, [PAGE, BROWSER, PASSWORD]),
    'everything': (UNIVERSITY | {'providers': PROVIDERS}, [PAGE, BROWSER, PASSWORD]),
    'not known': ({'are_ways_known': False}, [PASSWORD]),
}


@pytest.mark.parametrize(('settings', 'usual'), MOODLES.values(), ids=MOODLES)
def test_each_moodle_has_its_ways_and_all_others_stay_reachable(settings, usual):
    ways = find_login_ways(SiteCheck(SITE, 'https://moodle.invalid', 'Moodle', **settings))

    assert list(ways.usual) == usual
    assert list(ways.others) == [way for way in (PAGE, BROWSER, PASSWORD, TOKEN) if way not in usual]


@pytest.mark.parametrize(('name', 'may_refuse'), [('Log in with GOOGLE', True), ('Microsoft', False)])
def test_only_google_refuses_the_built_in_browser(name, may_refuse):
    assert may_refuse_the_built_in_browser(name) is may_refuse
