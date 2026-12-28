"""
The web pages of the fake Moodle that take part in the login of an app: what they show, and where they lead to, as
admin/tool/mobile/launch.php, login/index.php and tool_mobile_get_public_config do in Moodle 4.5 and 5.3.
"""

import base64
import hashlib
import html
import json
from dataclasses import dataclass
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
    # An answer in place of the public config
    public_config_answer: Any = None

    @property
    def wwwroot(self) -> str:
        return self.host + self.folder

    def handle(self, request: Request) -> Response | None:
        pages = {LAUNCH_PAGE: self._launch, LOGIN_PAGE: self._log_in, PUBLIC_CONFIG: self._tell_public_config}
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

    def _launch(self, request: Request) -> Response:
        "A page of Moodle, also with the script that clicks on the link."
        launch = f'{self.folder}{LAUNCH_PAGE}?{urlencode(request.args)}'
        is_logged_in = request.cookies.get('WebSession') == _SESSION
        if self.type_of_login == 1 and not (is_logged_in and request.cookies.get('justloggedin')):
            response = Response(ERROR_PAGE, status=404, content_type='text/html')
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
            'document.getElementById("launchapp").click();};</script>',
            content_type='text/html',
        )

    def _log_in(self, request: Request) -> Response:
        form = request.form
        if form.get('username') == self.username and form.get('password') == self.password:
            target = unquote(request.cookies.get('target', '')) if self.returns_to_the_launch else None
            response = redirect(target or f'{self.folder}/my/', 303)
            response.set_cookie('WebSession', _SESSION)
            if target:
                # The home page of Moodle ends this state.
                response.set_cookie('justloggedin', '1')
            return response
        return Response(
            '<title>Log in</title><form id="login" method="post"><input id="username" name="username">'
            '<input id="password" name="password" type="password"><button id="loginbtn">Log in</button></form>'
            + self.more_of_the_login_page,
            content_type='text/html',
        )
