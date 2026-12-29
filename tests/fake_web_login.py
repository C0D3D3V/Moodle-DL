"""
The web pages of the fake Moodle that take part in the login of an app: what they show, and where they lead to, as
admin/tool/mobile/launch.php, login/index.php and tool_mobile_get_public_config do in Moodle 4.5 and 5.3.
"""

import base64
import hashlib
import html
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote, urlencode

from werkzeug import Request, Response
from werkzeug.utils import redirect

LAUNCH_PAGE = '/admin/tool/mobile/launch.php'
LOGIN_PAGE = '/login/index.php'
PUBLIC_CONFIG = '/lib/ajax/service-nologin.php'
ERROR_PAGE = '<p class="errormessage">Plugin not enabled or configured.</p>'
_SESSION = 'sessionofthewebpages0123'


def make_answer(
    wwwroot: str, passport: str, token: str, private_token: str | None = None, scheme: str = 'moodlemobile'
) -> str:
    "The address of the link on the last page"
    signature = hashlib.md5((wwwroot + passport).encode()).hexdigest()
    parts = [signature, token, *([private_token] if private_token else [])]
    return f'{scheme}://token={base64.b64encode(":::".join(parts).encode()).decode()}'


@dataclass
class FakeWebLogin:
    host: str
    username: str
    password: str
    token: str
    private_token: str
    # The settings of a Moodle that nobody has changed
    type_of_login: int = 1
    # For example /moodle
    folder: str = ''
    forced_scheme: str = 'moodlemobile'
    # After the login. Moodle 4.1 and 4.2 forget launch.php after its error, and some plugins of universities always do.
    returns_to_the_launch: bool = True
    more_of_the_login_page: str = ''
    has_login_on_the_home_page: bool = False
    # Where a login leads to that has lost its target
    page_after_login: str = '/my/'
    # The page for the second factor of Moodle ends this state, and every other one with a footer too.
    knows_that_somebody_just_logged_in: bool = True
    # Where a page leads to in place of its content
    redirects: dict[str, str] = field(default_factory=dict)
    # An answer in place of the public config
    public_config_answer: Any = None

    @property
    def wwwroot(self) -> str:
        return self.host + self.folder

    def handle(self, request: Request) -> Response | None:
        if request.path in self.redirects:
            return Response(status=302, headers={'Location': self.redirects[request.path]})
        pages = {
            LAUNCH_PAGE: self._launch,
            LOGIN_PAGE: self._log_in,
            PUBLIC_CONFIG: self._tell_public_config,
            '/': self._show_home_page,
            '/my/': self._show_home_page,
        }
        page = pages.get(request.path.removeprefix(self.folder))
        return page(request) if page else None

    def _tell_public_config(self, _request: Request) -> Response:
        answer = self.public_config_answer
        if isinstance(answer, Response):
            return answer
        if answer is None:
            answer = [{'error': False, 'data': self.public_config()}]
        return Response(json.dumps(answer), content_type='application/json')

    def public_config(self) -> dict[str, Any]:
        return {
            'wwwroot': self.wwwroot,
            'httpswwwroot': self.wwwroot,
            'sitename': 'Fake Moodle',
            'enablewebservices': 1,
            'enablemobilewebservice': 1,
            'maintenanceenabled': 0,
            'typeoflogin': self.type_of_login,
            'launchurl': self.wwwroot + LAUNCH_PAGE,
            'warnings': [],
        }

    def offer(self, providers: tuple[str, ...] = (), has_shibboleth: bool = False, **settings: Any) -> None:
        """
        @param providers: The names of those with OAuth2. Their ids count from 1.
        @param settings: Of the public config
        """
        links = {name: f'oauth2/login.php?id={number}' for number, name in enumerate(providers, 1)}
        if has_shibboleth:
            links['University'] = 'shibboleth/index.php'
        entries = [{'name': name, 'url': f'{self.wwwroot}/auth/{link}'} for name, link in links.items()]
        self.public_config_answer = [
            {'error': False, 'data': self.public_config() | {'identityproviders': entries} | settings}
        ]

    def _launch(self, request: Request) -> Response:
        "A page of Moodle, also with the script that clicks on the link."
        launch = f'{self.folder}{LAUNCH_PAGE}?{urlencode(request.args)}'
        is_logged_in = request.cookies.get('WebSession') == _SESSION
        if self.type_of_login == 1 and not (is_logged_in and request.cookies.get('justloggedin')):
            user_menu = '<a href="/login/logout.php">Log out</a>' if is_logged_in else ''
            response = Response(ERROR_PAGE + user_menu, status=404, content_type='text/html')
            response.set_cookie('target', quote(launch))
            return response
        if not is_logged_in:
            response = redirect(self.folder + LOGIN_PAGE, 303)
            response.set_cookie('target', quote(launch))
            return response
        scheme = self.forced_scheme or request.args['urlscheme']
        answer = make_answer(self.wwwroot, request.args['passport'], self.token, self.private_token, scheme)
        if request.args.get('confirmed') != '1':
            return Response(status=302, headers={'Location': answer})
        return Response(
            f'<title></title><a id="launchapp" href="{html.escape(answer)}">Click here if the app does not open'
            ' automatically.</a><script>window.onload = function() {'
            'document.getElementById("launchapp").click();};'
            # Not of Moodle, but a page could do it.
            'for (const log of [console.log, console.warn, console.error])'
            ' log(document.getElementById("launchapp").href);</script>',
            content_type='text/html',
        )

    def _show_home_page(self, request: Request) -> Response:
        is_logged_in = request.cookies.get('WebSession') == _SESSION
        if self.has_login_on_the_home_page and not is_logged_in:
            return self._log_in(request)
        page = 'logout.php?sesskey=x">Log out' if is_logged_in else 'index.php">Log in'
        response = Response(f'<a href="{self.folder}/login/{page}</a>', content_type='text/html')
        response.delete_cookie('justloggedin')
        return response

    def _log_in(self, request: Request) -> Response:
        form = request.form
        if form.get('username') == self.username and form.get('password') == self.password:
            target = unquote(request.cookies.get('target', '')) if self.returns_to_the_launch else None
            response = redirect(target or self.folder + self.page_after_login, 303)
            response.set_cookie('WebSession', _SESSION)
            if self.knows_that_somebody_just_logged_in:
                response.set_cookie('justloggedin', '1')
            return response
        return Response(
            '<title>Log in</title><form id="login" method="post" action=""><input id="username" name="username">'
            '<input id="password" name="password" type="password"><button id="loginbtn">Log in</button></form>'
            + self.more_of_the_login_page,
            content_type='text/html',
        )
