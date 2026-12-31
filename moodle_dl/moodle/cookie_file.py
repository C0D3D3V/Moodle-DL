"The cookies of one Moodle in Cookies.txt, where the user can have added cookies of other sites."

from pathlib import Path

from moodle_dl.moodle.hosts import ascii_host, with_or_without_www
from moodle_dl.private_file import replace_private_file
from moodle_dl.types import MoodleURL
from moodle_dl.utils import MoodleDLCookieJar
from moodle_dl.utils import PathTools as PT

_NAMES_OF_MOODLE = ('MoodleSession', 'MOODLEID')


def remove_cookies_of(moodle_url: MoodleURL, misc_files_path: str) -> None:
    """
    Removes every cookie that a browser would send to a page of this Moodle. At the same name with or without
    `www.`, where another website can be, only the cookies that Moodle itself sets.
    """
    path = Path(PT.get_cookies_path(misc_files_path))
    if not path.is_file():
        return
    # The file is edited by hand, so it can have any bytes.
    lines = path.read_bytes().splitlines(keepends=True)
    others = [line for line in lines if not _is_cookie_for(moodle_url, line.decode('utf-8', errors='replace'))]
    # Never deleted, because the file can be a link or can be mounted alone into a container.
    if others != lines:
        replace_private_file(path, b''.join(others))


def keep_cookies_encrypted(cookies_text: str, moodle_url: MoodleURL) -> str:
    """
    @param cookies_text: The content of a cookie file
    @return: The same cookies. If the Moodle has https, those that fit its host are never sent over http, even if the
        Moodle forgot to ask for that.
    """
    if moodle_url.use_http:
        return cookies_text
    return ''.join(_with_encryption(line, moodle_url) for line in cookies_text.splitlines(keepends=True))


def _with_encryption(line: str, moodle_url: MoodleURL) -> str:
    fields = line.split('\t')
    if len(fields) != MoodleDLCookieJar.ENTRY_LEN:
        return line
    domain = fields[0].removeprefix(MoodleDLCookieJar.HTTPONLY_PREFIX).strip()
    includes_subdomains = fields[1].strip().upper() == 'TRUE'
    sites = (moodle_url, with_or_without_www(moodle_url))
    if any(site is not None and _fits_host(site, domain, includes_subdomains) for site in sites):
        fields[3] = 'TRUE'
    return '\t'.join(fields)


def _is_cookie_for(moodle_url: MoodleURL, line: str) -> bool:
    fields = line.rstrip('\r\n').removeprefix(MoodleDLCookieJar.HTTPONLY_PREFIX).split('\t')
    if len(fields) != MoodleDLCookieJar.ENTRY_LEN:
        return False
    other_spelling = with_or_without_www(moodle_url) if fields[5].startswith(_NAMES_OF_MOODLE) else None
    return _is_sent_to(moodle_url, fields) or (other_spelling is not None and _is_sent_to(other_spelling, fields))


def _is_sent_to(moodle_url: MoodleURL, fields: list[str]) -> bool:
    domain, includes_subdomains, path, is_secure = (field.strip() for field in fields[:4])
    if is_secure.upper() == 'TRUE' and moodle_url.use_http:
        return False
    return _fits_host(moodle_url, domain, includes_subdomains.upper() == 'TRUE') and _fits_path(moodle_url.path, path)


def _fits_host(moodle_url: MoodleURL, domain: str, includes_subdomains: bool) -> bool:
    host = ascii_host(moodle_url)
    if not host:
        return False
    names = {f'[{host}]', host} if ':' in host else {host}
    # Python writes a host without a dot in this way.
    names |= {f'{name}.local' for name in names if '.' not in name}
    domain = domain.lstrip('.').lower()
    domain = ascii_host(MoodleURL(False, domain, '/')) or domain
    return any(name == domain or (includes_subdomains and name.endswith(f'.{domain}')) for name in names)


def _fits_path(path_of_moodle: str, path: str) -> bool:
    "Also a page below the Moodle gets the cookie."
    folder = path.rstrip('/') + '/'
    return path_of_moodle.startswith(folder) or folder.startswith(path_of_moodle)
