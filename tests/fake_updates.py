"""PyPI and GitHub on this computer, with a yt-dlp that is the installed one under a newer version."""

import contextlib
import functools
import hashlib
import io
import re
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

from pytest_httpserver import HTTPServer
from werkzeug import Request, Response

import moodle_dl
from moodle_dl.core import updates

NEW_VERSION = '2099.1.1'
NEWER_VERSION = '2099.2.2'
_START = (
    'import sys; sys.path.append(sys.argv.pop(1)); from moodle_dl.part_for_videos import use_part_for_videos;'
    ' use_part_for_videos(); from moodle_dl.main import main; main()'
)
# As a package starts. The arguments of moodle-dl follow.
START_LIKE_A_PACKAGE = ['-P', '-c', _START, str(Path(moodle_dl.__file__).resolve().parent.parent)]


def make_wheel(
    module: str,
    version: str,
    requires: str = '',
    changes: dict[str, Callable[[str], str]] | None = None,
    more_files: dict[str, str] | None = None,
) -> bytes:
    "@param changes: What to do with the code of a file, by its path in the wheel"
    content = io.BytesIO()
    folder = Path(__import__(module).__file__).parent
    with zipfile.ZipFile(content, 'w') as wheel:
        for file in sorted(folder.rglob('*')):
            if file.suffix in ('.py', '.js'):
                path = f'{module}/{file.relative_to(folder).as_posix()}'
                text = file.read_text(encoding='utf-8')
                wheel.writestr(path, changes[path](text) if changes and path in changes else text)
        metadata = f'Metadata-Version: 2.4\nName: {module}\nVersion: {version}\n{requires}'
        wheel.writestr(f'{module}-{version}.dist-info/METADATA', metadata)
        for path, text in (more_files or {}).items():
            wheel.writestr(path, text)
    return content.getvalue()


@functools.cache
def _scripts() -> tuple[str, bytes]:
    import yt_dlp_ejs

    return yt_dlp_ejs.version, make_wheel('yt_dlp_ejs', yt_dlp_ejs.version)


@functools.cache
def _working_yt_dlp(version: str) -> bytes:
    return make_yt_dlp(version)


def make_yt_dlp(version: str, **options) -> bytes:
    requires = f"Requires-Dist: yt-dlp-ejs=={_scripts()[0]}; extra == 'default'\n"
    return make_wheel('yt_dlp', version, requires, **options)


class FakeUpdates:
    def __init__(self, server: HTTPServer) -> None:
        self.server = server
        self.requests: list[Request] = []
        # A status in place of the answer, by a part of the path
        self.errors: dict[str, int] = {}
        # What the next request with this part of the path does before it is answered
        self.before: dict[str, Callable[[], None]] = {}
        self.release: object = {'tag_name': moodle_dl.version.__version__, 'assets': []}
        self._files: dict[str, bytes] = {}
        self._entries: dict[str, list[dict]] = {'yt-dlp': [], 'yt-dlp-ejs': []}
        version, content = _scripts()
        self.add_file('yt-dlp-ejs', f'yt_dlp_ejs-{version}-py3-none-any.whl', content)
        server.expect_request(re.compile('.*')).respond_with_handler(self._answer)

    def add_file(self, project: str, name: str, content: bytes, **entry) -> None:
        self._files[name] = content
        self._entries[project].append(
            {
                'filename': name,
                'url': self.server.url_for(f'/files/{name}'),
                'hashes': {'sha256': hashlib.sha256(content).hexdigest()},
                'requires-python': '>=3.11',
                'yanked': False,
                **entry,
            }
        )

    def add_yt_dlp(self, version: str = NEW_VERSION, content: bytes | None = None, **entry) -> None:
        name = f'yt_dlp-{version}-py3-none-any.whl'
        self.add_file('yt-dlp', name, content or _working_yt_dlp(version), **entry)

    def add_release(self, version: str, *files: str, **values) -> None:
        self.release = {'tag_name': version, 'assets': [{'name': name} for name in files], **values}

    def paths(self) -> list[str]:
        return [request.path for request in self.requests]

    def _answer(self, request: Request) -> Response:
        self.requests.append(request)
        for part, action in self.before.items():
            if part in request.path:
                action()
        for part, status in self.errors.items():
            if part in request.path:
                return Response(status=status)
        if request.path == '/release':
            return _json(self.release)
        if request.path.startswith('/files/'):
            return Response(self._files[request.path.removeprefix('/files/')])
        return _json({'files': self._entries[request.path.strip('/').rpartition('/')[2]]})


def _json(value: object) -> Response:
    import json

    return Response(json.dumps(value), content_type='application/json')


@contextlib.contextmanager
def fake_updates(monkeypatch) -> Iterator[FakeUpdates]:
    with HTTPServer(host='127.0.0.1', port=0, threaded=True) as server:
        monkeypatch.setattr(updates, '_INDEX', server.url_for('/simple'))
        monkeypatch.setattr(updates, '_FILES_OF_THE_INDEX', server.url_for('/files/'))
        monkeypatch.setattr(updates, '_LATEST_RELEASE', server.url_for('/release'))
        yield FakeUpdates(server)


def use_profile(monkeypatch, folder: Path) -> None:
    "The updates and the log of this test and of the programs that it starts lie there."
    folder.mkdir(exist_ok=True)
    for name in ('HOME', 'USERPROFILE', 'LOCALAPPDATA', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(name, str(folder))
