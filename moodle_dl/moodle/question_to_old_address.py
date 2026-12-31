"""
Asks an address of the archive whether this Moodle was there. The server there learns that somebody asks, but gets no
token, no cookie, no name and not the address of today. No request opens a page of a course.
"""

import asyncio
import logging
from collections.abc import Collection
from dataclasses import replace
from enum import StrEnum

from moodle_dl.blocking_call import wait_for_blocking_call
from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_error
from moodle_dl.moodle.error_answers import CALLED_BY_ANOTHER_NAME
from moodle_dl.moodle.hosts import is_same_moodle, name_of_address, parse_site, without_password
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError
from moodle_dl.types import MoodleDlOpts, MoodleURL

_MOST_REDIRECTS = 4
_LOGIN_PAGE = 'login/index.php'
# For all requests to one address
SECONDS_FOR_AN_ANSWER = 15


class OldAddressAnswer(StrEnum):
    "The values are saved."

    # It names or leads to the address of today.
    MOVED_HERE = 'moved here'
    # A Moodle answers there, or where the address leads to, and it names itself.
    OTHER_MOODLE = 'other moodle'
    # No answer, no Moodle, one under maintenance, or one that leads to a third address
    UNKNOWN = 'unknown'


async def ask_old_address(
    config: ConfigHelper, opts: MoodleDlOpts, old_address: MoodleURL, current_addresses: Collection[MoodleURL]
) -> OldAddressAnswer:
    """
    @param current_addresses: All of this Moodle
    """
    # A second client would empty the log of the responses.
    opts = replace(opts, log_responses=False)
    client = RequestHelper(config, opts, replace(old_address, domain=without_password(old_address.domain)), None)
    client.uses_saved_logins = False
    # Nothing secret is sent.
    client.may_be_unencrypted = True
    try:
        answer = await asyncio.wait_for(
            wait_for_blocking_call(lambda: _ask(client, current_addresses)), SECONDS_FOR_AN_ANSWER
        )
    except TimeoutError:
        answer = OldAddressAnswer.UNKNOWN
    logging.debug('An old address in the archive was asked for its Moodle: %s', answer)
    return answer


def _ask(client: RequestHelper, current_addresses: Collection[MoodleURL]) -> OldAddressAnswer:
    public_config = {}
    try:
        public_config = client.fetch_public_config(_MOST_REDIRECTS)
        target = client.last_target
    except RequestRejectedError as error:
        target = client.last_target or (_find_real_site(client) if error.error_code == CALLED_BY_ANOTHER_NAME else '')
    except ConnectionError as error:
        logging.debug('The old address did not answer like a Moodle: %s', describe_error(error))
        target = client.last_target
    named_site = _parse_site(public_config.get('wwwroot'))
    if any(
        find_path_on_moodle(target, current) is not None or (named_site and is_same_moodle(named_site, current))
        for current in current_addresses
    ):
        return OldAddressAnswer.MOVED_HERE
    names_itself = named_site is not None and (
        is_same_moodle(named_site, client.moodle_url) or find_path_on_moodle(target, named_site) is not None
    )
    # After a move, the old server is often kept like this.
    is_under_maintenance = str(public_config.get('maintenanceenabled')) in ('1', 'True')
    return OldAddressAnswer.OTHER_MOODLE if names_itself and not is_under_maintenance else OldAddressAnswer.UNKNOWN


def _parse_site(wwwroot: object) -> MoodleURL | None:
    is_address = isinstance(wwwroot, str) and wwwroot.lower().startswith(('http://', 'https://'))
    return parse_site(wwwroot) if is_address and name_of_address(wwwroot) is not None else None


def _find_real_site(client: RequestHelper) -> str:
    "Only its pages say which address a Moodle has that is called by another name."
    try:
        return client.fetch_target(_LOGIN_PAGE)
    except ConnectionError:
        return ''
