"""A fake Moodle site that speaks the web service protocol Moodle-DL uses.

It serves `login/token.php`, `webservice/rest/server.php` and `webservice/pluginfile.php` from an in-memory
scenario, records every call, and answers like a real Moodle: HTTP 200 with a JSON error object for rejected calls.
"""

import json
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

from werkzeug import Request, Response
from werkzeug.utils import redirect

from tests.fake_web_login import FakeWebLogin

# As long as those of a real Moodle
TOKEN = 'faketoken0123456789abcdef0123456'
SESSION_COOKIE = 'fakesession0123456789'
PRIVATE_TOKEN = 'fakeprivatetoken0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKL'

# Listing calls every mod makes on each run. Each answer means "no instances in any course".
EMPTY_MOD_LISTINGS: dict[str, Any] = {
    'mod_assign_get_assignments': {'courses': [], 'warnings': []},
    'mod_book_get_books_by_courses': {'books': [], 'warnings': []},
    'mod_data_get_databases_by_courses': {'databases': [], 'warnings': []},
    'mod_folder_get_folders_by_courses': {'folders': [], 'warnings': []},
    'mod_forum_get_forums_by_courses': [],
    'mod_imscp_get_imscps_by_courses': {'imscps': [], 'warnings': []},
    'mod_lesson_get_lessons_by_courses': {'lessons': [], 'warnings': []},
    'mod_page_get_pages_by_courses': {'pages': [], 'warnings': []},
    'mod_quiz_get_quizzes_by_courses': {'quizzes': [], 'warnings': []},
    'mod_workshop_get_workshops_by_courses': {'workshops': [], 'warnings': []},
    'core_calendar_get_calendar_events': {'events': [], 'warnings': []},
}

# What logs a view in Moodle 4.5, also for a HEAD request. launch.php is silent only with triggerview=0.
VIEW_LOGGING_REQUEST = re.compile(
    r' (/|/my/|/index\.php|/my/index\.php|/course/(view|section)\.php.*|/mod/forum/discuss\.php.*'
    r'|/mod/folder/download_folder\.php.*|/mod/[^/]+/view\.php.*|/mod/[^/]+/launch\.php(?!.*triggerview=0).*)$'
)

# JSON data, or a Response for a server that fails
WsAnswer = Any | Callable[[dict[str, str]], Any]


def moodle_error(errorcode: str, message: str, exception: str = 'moodle_exception') -> dict[str, str]:
    return {'exception': exception, 'errorcode': errorcode, 'message': message}


def file_error(errorcode: str, message: str = 'It failed', status: int = 200, **headers: str) -> Response:
    "An error of webservice/pluginfile.php as Moodle 4.5 and 5.3 send it. Most have the status 200."
    answer = {'error': message, 'errorcode': errorcode, 'stacktrace': None, 'debuginfo': None, 'reproductionlink': None}
    response = Response(json.dumps(answer), status=status, content_type='application/json; charset=utf-8')
    response.headers['Expires'] = 'Mon, 20 Aug 1969 09:23:00 GMT'
    response.headers.extend({name.replace('_', '-'): value for name, value in headers.items()})
    return response


def unreadable_file_error(filename: str) -> Response:
    "Moodle lists the file, but its content is gone from the server. The headers of the file were sent before."
    return file_error(
        'storedfilecannotreadfile',
        f"Cannot read file '{filename}'. Either the file does not exist or there is a permission problem.",
        Content_Disposition=f'inline; filename="{filename}"',
    )


@dataclass
class FakeFile:
    content: bytes
    content_type: str = 'application/octet-stream'


@dataclass
class FakeMoodle:
    base_url: str
    site_version: str = '2024100700'
    user_id: int = 7
    username: str = 'student'
    password: str = 'correct horse'
    full_name: str = 'Robin Example'
    ws: dict[str, WsAnswer] = field(default_factory=dict)
    files: dict[str, FakeFile] = field(default_factory=dict)
    course_contents: dict[int, list[dict]] = field(default_factory=dict)
    calls: list[dict[str, str]] = field(default_factory=list)
    downloads: list[str] = field(default_factory=list)
    # Web pages by path (HTML), shown only to a logged in browser session.
    pages: dict[str, str] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)
    # When an area of an activity changed (Unix seconds), by course module id. See report_change().
    changes: dict[int, dict[str, int]] = field(default_factory=dict)
    # Files that Moodle answers with file_error(), by the path below webservice/pluginfile.php. '' stands for all files.
    file_errors: dict[str, Response] = field(default_factory=dict)
    # What core_webservice_get_site_info lists. Empty means that the site does not say it.
    offered_functions: set[str] = field(default_factory=set)
    web_login: FakeWebLogin = field(init=False)
    # Of web services. A test can add the token of somebody else and change `user_id`.
    accepted_tokens: set[str] = field(default_factory=lambda: {TOKEN})
    # What a login gives. After an expiry it is another one, like in Moodle.
    token: str = TOKEN
    # The token expires right before this function or this file (the end of its path) is answered.
    expires_before: str = ''
    _expired_tokens: set[str] = field(default_factory=set)

    def __post_init__(self):
        self.ws.update(EMPTY_MOD_LISTINGS)
        self.web_login = FakeWebLogin(self.base_url.rstrip('/'), self.username, self.password, TOKEN, PRIVATE_TOKEN)
        self.ws['core_webservice_get_site_info'] = lambda _form: {
            'sitename': 'Fake Moodle',
            'username': self.username,
            'userid': self.user_id,
            'fullname': self.full_name,
            'version': self.site_version,
            'release': '4.5 (Build: 20241007)',
            'functions': [{'name': name, 'version': self.site_version} for name in self.offered_functions],
        }
        self.ws['core_course_check_updates'] = self._check_updates
        self.ws.setdefault('core_enrol_get_users_courses', [])
        self.ws['core_course_get_contents'] = lambda form: self.course_contents.get(int(form.get('courseid', 0)), [])

    @property
    def domain(self) -> str:
        return self.base_url.split('://', 1)[1].rstrip('/')

    def add_course(self, course_id: int, fullname: str, sections: list[dict]) -> None:
        courses = self.ws['core_enrol_get_users_courses']
        courses.append({'id': course_id, 'fullname': fullname, 'shortname': fullname[:10], 'visible': 1})
        self.course_contents[course_id] = sections

    def add_file(self, pluginfile_path: str, content: bytes, content_type: str = 'application/pdf') -> str:
        "Register a file under webservice/pluginfile.php (path as in the URL) and return its full download URL."
        path = '/webservice/pluginfile.php/' + pluginfile_path.lstrip('/')
        # A request shows its path decoded.
        self.files[unquote(path)] = FakeFile(content, content_type)
        return self.base_url.rstrip('/') + path + '?forcedownload=1'

    def report_change(self, module_id: int, area: str) -> None:
        "Let core_course_check_updates report a change that happens now."
        self.changes.setdefault(module_id, {})[area] = int(time.time())

    def _check_updates(self, form: dict[str, str]) -> dict:
        instances = []
        while (key := f'tocheck[{len(instances)}]') + '[id]' in form:
            module_id, since = int(form[f'{key}[id]']), int(form[f'{key}[since]'])
            areas = [area for area, changed_at in self.changes.get(module_id, {}).items() if changed_at > since]
            instances.append(
                {'contextlevel': form[f'{key}[contextlevel]'], 'id': module_id, 'updates': [{'name': a} for a in areas]}
            )
        return {'instances': [instance for instance in instances if instance['updates']], 'warnings': []}

    def calls_of(self, wsfunction: str) -> list[dict[str, str]]:
        return [call for call in self.calls if call.get('wsfunction') == wsfunction]

    def take_names_of_calls(self) -> Counter[str]:
        "How often each function was called since the last time. Empties `calls`."
        names = Counter(call['wsfunction'] for call in self.calls)
        self.calls.clear()
        return names

    def enable_web_login(self) -> None:
        "Offer the autologin of the mobile app, which leads to a browser session."
        self.ws['tool_mobile_get_autologin_key'] = lambda _form: {
            'key': 'fakeautologinkey',
            'autologinurl': f'{self.base_url}admin/tool/mobile/autologin.php',
            'warnings': [],
        }
        user_menu = '<a href="/login/logout.php">Log out</a>'
        self.pages.update({'/': user_menu, '/my/': user_menu, '/user/preferences.php': user_menu})

    @property
    def requests_that_log_a_view(self) -> list[str]:
        return [request for request in self.requests if VIEW_LOGGING_REQUEST.search(request)]

    def handle(self, request: Request) -> Response:
        self.requests.append(f'{request.method} {request.full_path.rstrip("?")}')
        if request.path == '/admin/tool/mobile/autologin.php':
            response = redirect('/', 303)
            response.set_cookie('MoodleSession', SESSION_COOKIE)
            return response
        if request.path in self.pages:
            if request.cookies.get('MoodleSession') != SESSION_COOKIE:
                return redirect('/login/index.php', 303)
            return Response(self.pages[request.path], content_type='text/html')
        if response := self.web_login.handle(request):
            return response
        if request.path.endswith('/login/token.php'):
            return self._handle_login(request)
        if request.path.endswith('/webservice/rest/server.php'):
            return self._handle_ws(request)
        path_below_script = request.path.partition('/webservice/pluginfile.php/')[2]
        if error := self.file_errors.get(path_below_script) or (path_below_script and self.file_errors.get('')):
            return error
        if request.path in self.files:
            return self._handle_file(request)
        if path_below_script:
            return file_error('filenotfound', 'Sorry, the requested file could not be found', status=404)
        return Response('Not found', status=404)

    def expire_login(self) -> None:
        "Like Moodle 4.5 and 5.3, the site says so once, and then it does not know the token any more."
        self._expired_tokens |= self.accepted_tokens
        self.accepted_tokens.clear()
        self.token += 'n'
        self.web_login.token = self.token

    def _refuse(self, token: str | None, request: str, error: Callable[[str, str], Any]) -> Any:
        if self.expires_before and request.endswith(self.expires_before):
            self.expires_before = ''
            self.expire_login()
        if token in self.accepted_tokens:
            return None
        if token in self._expired_tokens:
            self._expired_tokens.remove(token)
            return error('accessexception', 'Access control exception (Invalid token - token expired)')
        return error('invalidtoken', 'Invalid token - token not found')

    def _handle_login(self, request: Request) -> Response:
        form = request.form.to_dict()
        if form.get('username') == self.username and form.get('password') == self.password:
            self.accepted_tokens.add(self.token)
            return self._json({'token': self.token, 'privatetoken': PRIVATE_TOKEN})
        return self._json({'error': 'Invalid login, please try again', 'errorcode': 'invalidlogin'})

    def _handle_ws(self, request: Request) -> Response:
        form = request.form.to_dict()
        form.setdefault('wsfunction', request.args.get('wsfunction', ''))
        self.calls.append(form)
        function = form['wsfunction']
        if refusal := self._refuse(form.get('wstoken'), function, moodle_error):
            return self._json(refusal)
        if function not in self.ws:
            return self._json(
                moodle_error(
                    'invalidrecord', f'Can\'t find data record in database table external_functions. {function}'
                )
            )
        answer = self.ws[function]
        if callable(answer):
            answer = answer(form)
        return answer if isinstance(answer, Response) else self._json(answer)

    def _handle_file(self, request: Request) -> Response:
        if 'token' not in request.args:
            return file_error('missingparam', 'A required parameter (token) was missing')
        if refusal := self._refuse(request.args['token'], request.path, file_error):
            return refusal
        self.downloads.append(request.path)
        fake_file = self.files[request.path]
        response = Response(fake_file.content, status=200, content_type=fake_file.content_type)
        response.headers.set('Content-Disposition', 'inline', filename=request.path.rpartition('/')[2])
        return response

    @staticmethod
    def _json(payload: Any) -> Response:
        return Response(json.dumps(payload), status=200, content_type='application/json')


def resource_module(module_id: int, name: str, file_url: str, filename: str, filesize: int, timemodified: int) -> dict:
    "A `resource` course module as core_course_get_contents returns it."
    return {
        'id': module_id,
        'name': name,
        'modname': 'resource',
        'url': f'https://moodle.invalid/mod/resource/view.php?id={module_id}',
        'contents': [
            {
                'type': 'file',
                'filename': filename,
                'filepath': '/',
                'filesize': filesize,
                'fileurl': file_url,
                'timecreated': timemodified,
                'timemodified': timemodified,
                'mimetype': 'application/pdf',
                'isexternalfile': False,
            }
        ],
    }


def add_course_with_two_files(site: FakeMoodle, content: bytes) -> list[str]:
    "@return: Their names. A test can let the second one stall."
    names = ['done.pdf', 'stalled.pdf']
    modules = []
    for number, name in enumerate(names):
        url = site.add_file(f'{number}/mod_resource/content/1/{name}', content)
        modules.append(resource_module(600 + number, name, url, name, len(content), 1))
    site.add_course(202, 'Analysis', [section(21, 'Week 1', modules)])
    return names


def section(section_id: int, name: str, modules: list[dict], number: int = 0) -> dict:
    return {'id': section_id, 'name': name, 'section': number, 'visible': 1, 'summary': '', 'modules': modules}
