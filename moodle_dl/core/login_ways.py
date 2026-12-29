"Which ways to log in a Moodle offers, in the order in which every front end shows them."

from dataclasses import dataclass
from enum import Enum

from moodle_dl.core.public_settings import TypeOfLogin
from moodle_dl.core.site_check import SiteCheck


class LoginWay(Enum):
    "The values are remembered between two starts of the window."

    # One of those in `SiteCheck.providers`
    PROVIDER = 'provider'
    LOGIN_PAGE = 'login page'
    NORMAL_BROWSER = 'normal browser'
    PASSWORD = 'password'
    TOKEN = 'token'


@dataclass(frozen=True)
class LoginWays:
    # What a student of this Moodle does in the browser. PROVIDER stands for all of them.
    usual: tuple[LoginWay, ...]
    # They probably do not work. If the program is wrong about the Moodle, they still lead in.
    others: tuple[LoginWay, ...]


def find_login_ways(site_check: SiteCheck) -> LoginWays:
    usual = _find_usual_ways(site_check)
    in_order = (LoginWay.LOGIN_PAGE, LoginWay.NORMAL_BROWSER, LoginWay.PASSWORD, LoginWay.TOKEN)
    return LoginWays(usual, tuple(way for way in in_order if way not in usual))


def _find_usual_ways(site_check: SiteCheck) -> tuple[LoginWay, ...]:
    login_page = (LoginWay.LOGIN_PAGE, LoginWay.NORMAL_BROWSER)
    if not site_check.are_ways_known:
        return (LoginWay.PASSWORD,)
    if site_check.type_of_login is not TypeOfLogin.APP:
        return login_page
    password = (LoginWay.PASSWORD,) if site_check.shows_password_form else ()
    if site_check.has_login_of_the_university:
        return login_page + password
    if site_check.providers:
        return (LoginWay.PROVIDER, *password)
    return password or login_page


def may_refuse_the_built_in_browser(name_of_the_provider: str) -> bool:
    "Google does so on purpose."
    return 'google' in name_of_the_provider.casefold()
