"""PyPI and GitHub on this computer, with a yt-dlp that is the installed one under a newer version."""

import functools
import hashlib
import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

from werkzeug import Request, Response

import moodle_dl
from moodle_dl.packaged_program import TRY_UPDATE_OPTION

NEW_VERSION = '2099.1.1'
NEWER_VERSION = '2099.2.2'


def make_wheel(
    module: str,
    version: str,
    requires: str = '',
    changes: dict[str, Callable[[str], str]] | None = None,
    more_files: dict[str, str] | None = None,
    version_in_metadata: str | None = None,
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
        named_version = version if version_in_metadata is None else version_in_metadata
        metadata = f'Metadata-Version: 2.4\nName: {module}\nVersion: {named_version}\n{requires}'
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


def only_in_a_normal_start(code: str) -> str:
    "What the trial of an update can not notice"
    lines = '\n'.join(f'    {line}' for line in code.splitlines())
    return f"import sys\nif '{TRY_UPDATE_OPTION}' not in sys.argv:\n{lines}\n"


class FakeUpdates:
    def __init__(self, url: str) -> None:
        "`handle` answers the requests to this address."
        self._url = url.rstrip('/')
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

    def addresses(self) -> dict[str, str]:
        "What has to stand in moodle_dl/core/updates.py in place of the real websites"
        return {
            '_INDEX': f'{self._url}/simple',
            '_FILES_OF_THE_INDEX': f'{self._url}/files/',
            '_LATEST_RELEASE': f'{self._url}/release',
        }

    def add_file(self, project: str, name: str, content: bytes, **entry) -> None:
        self._files[name] = content
        self._entries[project].append(
            {
                'filename': name,
                'url': f'{self._url}/files/{name}',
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

    def handle(self, request: Request) -> Response:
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
    return Response(json.dumps(value), content_type='application/json')
