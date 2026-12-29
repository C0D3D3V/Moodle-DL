"""
Reads what tool_mobile_get_public_config tells everybody about the login of a Moodle. Every value can be missing or
wrong, because any server can give this answer.
"""

import html
import re
import unicodedata
from dataclasses import dataclass
from enum import IntEnum
from typing import Any
from urllib.parse import parse_qs, urlsplit

LAUNCH_PAGE = 'admin/tool/mobile/launch.php'
# Sites can rename the folder `admin`.
_LAUNCH_PAGE_OF_A_SITE = re.compile(r'[\w.-]+(/[\w.-]+)*/tool/mobile/launch\.php')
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


def lets_apps_in(config: dict[str, Any]) -> bool:
    return not any(_is_off(config.get(switch)) for switch in ('enablewebservices', 'enablemobilewebservice'))


def shows_password_form(config: dict[str, Any]) -> bool:
    return not _is_off(config.get('showloginform'))


def is_under_maintenance(config: dict[str, Any]) -> bool:
    return str(config.get('maintenanceenabled')) in ('1', 'True')


def read_maintenance_text(config: dict[str, Any]) -> str:
    return _plain_text(config.get('maintenancemessage'), _LONGEST_MAINTENANCE_TEXT)


def read_site_name(config: dict[str, Any]) -> str:
    "Empty if it has nothing that can be shown"
    return _plain_text(config.get('sitename'), _LONGEST_NAME)


def read_forgotten_password_url(config: dict[str, Any]) -> str:
    "Empty if the Moodle has no web page of its own for it"
    address = config.get('forgottenpasswordurl')
    return address if isinstance(address, str) and address.startswith(('https://', 'http://')) else ''


def _is_off(setting: Any) -> bool:
    return str(setting) in ('0', 'False')


def read_providers(config: dict[str, Any], wwwroot: str) -> tuple[tuple[IdentityProvider, ...], bool]:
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
        oauth_id = _read_oauth_id(address)
        is_disabled = _PROVIDERS_ARE_OFF in disabled_features or _PROVIDER_IS_OFF + oauth_id in disabled_features
        name = _plain_text(entry.get('name'), _LONGEST_NAME)
        if re.fullmatch('[0-9]{1,18}', oauth_id) and name and not is_disabled:
            providers.append(IdentityProvider(name, int(oauth_id)))
    return tuple(providers), has_others


def _read_oauth_id(address: str) -> str:
    try:
        return parse_qs(urlsplit(address).query).get('id', [''])[0]
    except ValueError:
        return ''


def read_type_of_login(value: Any) -> TypeOfLogin:
    return next((type_ for type_ in TypeOfLogin if str(type_.value) == str(value)), TypeOfLogin.APP)


def find_launch_page(launch_address: Any, wwwroot: str) -> str:
    below = wwwroot.rstrip('/') + '/'
    if isinstance(launch_address, str) and launch_address.startswith(below):
        page = launch_address.removeprefix(below)
        if _LAUNCH_PAGE_OF_A_SITE.fullmatch(page) and '..' not in page:
            return page
    return LAUNCH_PAGE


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
