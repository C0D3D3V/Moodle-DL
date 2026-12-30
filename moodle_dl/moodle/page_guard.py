import posixpath
import re
from collections.abc import Callable
from urllib.parse import SplitResult, unquote, urlsplit

from yarl import URL

from moodle_dl.moodle.login_guard import TokenGuard
from moodle_dl.types import MoodleURL

# Top level directories of Moodle 4.5 and 5.x. Plugins always live inside one of them.
_MOODLE_DIRECTORIES = frozenset(
    (
        'admin ai analytics auth availability backup badges blocks blog cache calendar cohort comment communication'
        ' competency completion contentbank course customfield dataformat enrol error favourites files filter grade'
        ' group h5p install iplookup lang lib local login media message mnet mod moodlenet my notes payment pix'
        ' plagiarism portfolio privacy question rating report reportbuilder repository rss search sms tag theme user'
        ' userpix webservice'
    ).split()
)

# Scripts that serve files or theme parts. None of them triggers a view event or a completion in Moodle 4.5.
# mod/folder/download_folder.php serves files too, but completes the activity. course/downloadcontent.php needs a
# session key; without one it leads to the course page, which logs a view.
_FILE_SCRIPTS = frozenset(
    {
        'pluginfile.php',
        'tokenpluginfile.php',
        'draftfile.php',
        'file.php',
        'webservice/pluginfile.php',
        'webservice/draftfile.php',
        'calendar/export_execute.php',
        'filter/algebra/pix.php',
        'filter/tex/pix.php',
        'rss/file.php',
        'user/grouppix.php',
        'lib/javascript.php',
        'lib/requirejs.php',
        'theme/font.php',
        'theme/image.php',
        'theme/javascript.php',
        'theme/jquery.php',
        'theme/styles.php',
        'theme/yui_combo.php',
        'theme/yui_image.php',
    }
)

# Shows whether the session is logged in. It triggers no event, unlike the front page and the dashboard.
LOGIN_CHECK_PAGE = 'user/preferences.php'
_LOGIN_PAGES = frozenset({LOGIN_CHECK_PAGE, 'login/index.php'})

_VIEW_PAGE_OF_ANY_MOODLE = re.compile(r'/(mod/[^/]+/(view|launch)|course/view)\.php(/|$)', re.IGNORECASE)

_DEFAULT_PORTS = {'http': 80, 'https': 443}


class MoodlePageRefusedError(Exception):
    "The request was not sent, because opening the page can log a view or complete an activity."


class MoodlePageGuard:
    """
    Decides which URLs may be requested. On the configured Moodle site only files and login pages may be requested,
    because any other page, also one of an unknown plugin, can log a view or complete an activity.
    """

    def __init__(
        self,
        moodle_url: MoodleURL,
        sends_cookies_to: Callable[[str], bool] = lambda url: False,
        opted_in_mod: str | None = None,
        token_guard: TokenGuard | None = None,
    ):
        """
        @param sends_cookies_to: Whether the client would send cookies to a URL. Asked only for pages of other sites
        @param opted_in_mod: The activity type (modname) whose own pages may be opened
        @param token_guard: Is asked first, for clients whose addresses can have the token
        """
        self._site = urlsplit(moodle_url.url_base)
        self._sends_cookies_to = sends_cookies_to
        self._opted_in_mod = opted_in_mod
        self._token_guard = token_guard

    def check(self, url: str) -> None:
        """
        Raise MoodlePageRefusedError, or RefusedFileError or InvalidURL of the token guard, if the URL must not be
        requested.
        """
        if self._token_guard is not None:
            self._token_guard.check(url)
        try:
            parts = urlsplit(url)
            path_on_site = _path_on_site(parts, self._site)
        except ValueError:
            # No client can request a URL with an invalid host or port.
            return

        if path_on_site is not None:
            is_refused = self._is_page_of_site(path_on_site)
        else:
            path = _normalized_path(parts.path)
            is_refused = bool(_VIEW_PAGE_OF_ANY_MOODLE.search(path)) and self._sends_cookies_to(url)

        if is_refused:
            # The query can hold a session key.
            raise MoodlePageRefusedError(
                f'{parts.scheme}://{parts.netloc.rpartition("@")[2]}{parts.path} was not opened,'
                ' because Moodle could log a view or complete the activity'
            )

    def is_token_in(self, text: str) -> bool:
        return self._token_guard is not None and self._token_guard.is_token_in(text)

    def _is_page_of_site(self, path: str) -> bool:
        segments = path.split('/')
        for index, segment in enumerate(segments):
            if '.php' in segment.lower():
                script = '/'.join(segments[: index + 1])
                if _belongs_to_moodle(path):
                    return not self._is_allowed_script(script)
                # Another application on the same host, or another Moodle.
                return bool(_VIEW_PAGE_OF_ANY_MOODLE.search('/' + path))

        is_static_file = '.' in segments[-1]
        return path == '' or (segments[0].lower() in _MOODLE_DIRECTORIES and not is_static_file)

    def _is_allowed_script(self, script: str) -> bool:
        if script in _FILE_SCRIPTS or script in _LOGIN_PAGES:
            return True
        return self._opted_in_mod is not None and script.startswith(f'mod/{self._opted_in_mod}/')


def find_path_on_moodle(url: str, moodle_url: MoodleURL) -> str | None:
    """
    @return: The path below the folder of the Moodle site. None if the URL leads elsewhere, also to another application
             or another Moodle in a folder of the same host.
    """
    try:
        path = _path_on_site(urlsplit(url), urlsplit(moodle_url.url_base))
    except ValueError:
        return None
    return path if path is not None and _belongs_to_moodle(path) else None


def _belongs_to_moodle(path: str) -> bool:
    first_folder = path.split('/')[0].lower()
    return path == '' or '.php' in first_folder or first_folder in _MOODLE_DIRECTORIES


def _path_on_site(parts: SplitResult, site: SplitResult) -> str | None:
    "@return: The path below the folder of the site, None if the URL leads elsewhere."
    if _address(parts) != _address(site):
        return None
    path = _normalized_path(parts.path)
    site_path = _normalized_path(site.path).rstrip('/')
    # Some servers ignore the case of paths.
    if not (path + '/').lower().startswith(site_path.lower() + '/'):
        return None
    return path[len(site_path) :].lstrip('/')


def _address(parts: SplitResult) -> tuple[str | None, int | None]:
    port = parts.port
    # The same site can be linked with http and https.
    return _ascii_host(parts.hostname), None if port == _DEFAULT_PORTS.get(parts.scheme) else port


def _ascii_host(host: str | None) -> str | None:
    "aiohttp reports a host with special characters in its encoded form (punycode), config.json holds the readable one."
    return URL.build(scheme='https', host=host.rstrip('.')).raw_host if host else None


def _normalized_path(path: str) -> str:
    "Resolve what servers and clients resolve too: percent encoding, dot segments and repeated slashes."
    decoded = re.sub(r'/+', '/', '/' + unquote(path))
    normalized = posixpath.normpath(decoded)
    # A trailing slash asks for the index page of a directory.
    return normalized + '/' if decoded.endswith('/') and normalized != '/' else normalized
