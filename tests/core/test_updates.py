"""Looking for updates, and installing the one for videos from an index on this computer."""

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer

import moodle_dl
from moodle_dl import part_for_videos
from moodle_dl.core import updates
from moodle_dl.core.updates import NewProgram, UpdateError, UpdateProblem
from moodle_dl.logging_setup import log_environment
from moodle_dl.packaged_program import TRY_UPDATE_OPTION
from moodle_dl.part_for_videos import INSTALLED_FILE, folder_of_updates, load_installed_update, version_in_use
from tests.conftest import write_config
from tests.fake_moodle import section
from tests.fake_updates import NEW_VERSION, NEWER_VERSION, FakeUpdates, make_yt_dlp, only_in_a_normal_start

LIMIT_SECONDS = 300
_START = (
    'import sys; sys.path.append(sys.argv.pop(1)); from moodle_dl.lost_output import replace_missing_output;'
    ' from moodle_dl.part_for_videos import use_part_for_videos; replace_missing_output(); use_part_for_videos();'
    ' from moodle_dl.main import main; main()'
)
# As a package starts. The arguments of moodle-dl follow.
START_LIKE_A_PACKAGE = ['-P', '-c', _START, str(Path(moodle_dl.__file__).resolve().parent.parent)]
VIDEO = b'\x00\x00\x00\x18ftypmp42' + b'v' * 5000


@pytest.fixture
def server():
    with HTTPServer(host='127.0.0.1', port=0, threaded=True) as server:
        yield server


@pytest.fixture
def index(server, monkeypatch, tmp_path):
    # The updates and the log of this test and of the programs that it starts lie there.
    profile = tmp_path / 'profile'
    profile.mkdir()
    for name in ('HOME', 'USERPROFILE', 'LOCALAPPDATA', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(name, str(profile))
    # A slow computer is no failure here.
    monkeypatch.setattr(updates, 'LIMIT_SECONDS_OF_THE_TRIAL', LIMIT_SECONDS)
    index = FakeUpdates(server.url_for('/'))
    server.expect_request(re.compile('.*')).respond_with_handler(index.handle)
    monkeypatch.setattr(updates, 'is_packaged', lambda: True)
    monkeypatch.setattr(updates, '_trial_command', command_of_the_trial)
    for name, address in index.addresses().items():
        monkeypatch.setattr(updates, name, address)
    return index


def command_of_the_trial(folder: Path) -> list[str]:
    return [sys.executable, *START_LIKE_A_PACKAGE, TRY_UPDATE_OPTION, str(folder)]


@pytest.fixture
def in_a_package(monkeypatch):
    monkeypatch.setattr(updates, '_PACKAGE_FOR_THIS_SYSTEM', {sys.platform: 'Moodle-DL-Windows-Setup.exe'})


def install() -> str | None:
    return asyncio.run(updates.install_update_for_videos())


def failure_of_the_installation() -> UpdateError:
    with pytest.raises(UpdateError) as failure:
        install()
    return failure.value


def stop_in_the_trial(monkeypatch) -> subprocess.Popen:
    "Stops an installation while the second process tries it. @return: The process"
    processes = []
    started = threading.Event()

    class Process(subprocess.Popen):
        def __init__(self, *args, **options):
            super().__init__([sys.executable, '-c', 'import time; time.sleep(3600)'], **options)
            processes.append(self)
            started.set()

    async def stop_in_the_middle():
        work = asyncio.create_task(updates.install_update_for_videos())
        assert await asyncio.to_thread(started.wait, LIMIT_SECONDS)
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work

    with monkeypatch.context() as patch:
        patch.setattr(updates.subprocess, 'Popen', Process)
        asyncio.run(stop_in_the_middle())
    return processes[0]


def files_of_updates() -> set[str]:
    folder = folder_of_updates()
    return {file.relative_to(folder).as_posix() for file in folder.rglob('*')} if folder.exists() else set()


def run_like_a_package(*arguments: str) -> str:
    result = subprocess.run(
        [sys.executable, *START_LIKE_A_PACKAGE, *arguments],
        capture_output=True,
        text=True,
        timeout=LIMIT_SECONDS,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


def download_a_video(workdir, fake_moodle) -> str:
    "@return: The output of the run"
    with HTTPServer(host='127.0.0.1') as video_site:
        page = '<html><title>Lecture</title><video src="/lecture.mp4"></video></html>'
        video_site.expect_request('/lecture').respond_with_data(page, content_type='text/html')
        video_site.expect_request('/lecture.mp4').respond_with_data(VIDEO, content_type='video/mp4')
        link = {
            'type': 'url',
            'filename': 'Lecture',
            'fileurl': video_site.url_for('/lecture'),
            'filepath': None,
            'filesize': 0,
            'timemodified': 1,
        }
        module = {'id': 9, 'name': 'Lecture', 'modname': 'url', 'contents': [link]}
        fake_moodle.add_course(101, 'Analysis', [section(1, 'Week 1', [module])])
        write_config(workdir, fake_moodle, download_linked_files=True)
        output = run_like_a_package('--path', str(workdir), '--verbose')
    assert [path.read_bytes() for path in workdir.rglob('*.mp4')] == [VIDEO], output
    return output


def test_an_installed_update_downloads_the_next_video(index, workdir, fake_moodle):
    index.add_yt_dlp()

    assert install() == NEW_VERSION

    assert updates.installed_version_for_videos() == NEW_VERSION
    assert f'yt-dlp version: {NEW_VERSION}' in download_a_video(workdir, fake_moodle)


@pytest.mark.parametrize('what_happened', ['a wheel is deleted', 'a wheel is changed', 'the list is damaged'])
def test_with_a_damaged_update_the_included_part_downloads_videos(index, workdir, fake_moodle, what_happened, caplog):
    index.add_yt_dlp()
    install()
    [wheel] = folder_of_updates().rglob('yt_dlp-*.whl')
    if what_happened == 'a wheel is deleted':
        wheel.unlink()
    elif what_happened == 'a wheel is changed':
        with open(wheel, 'ab') as file:
            file.write(b'x')
    else:
        (folder_of_updates() / INSTALLED_FILE).write_text('{"version": 1}')

    output = download_a_video(workdir, fake_moodle)

    assert f'yt-dlp version: {version_in_use()}' in output
    caplog.set_level(logging.INFO)
    part_for_videos.log_unusable_update()
    assert 'The update for videos is not used' in caplog.text
    assert updates.installed_version_for_videos() == version_in_use()
    assert install() == NEW_VERSION


_ERROR_WITHOUT_A_TEXT = """
class NoText(Exception):
    def __str__(self):
        raise SystemExit(4)
raise NoText
"""


def install_one_that_fails_in_a_normal_start(index, error: str, file: str = 'YoutubeDL.py') -> None:
    changes = {f'yt_dlp/{file}': lambda code: f'{code}\n{only_in_a_normal_start(error)}'}
    index.add_yt_dlp(content=make_yt_dlp(NEW_VERSION, changes=changes))
    assert install() == NEW_VERSION


def print_after_the_start(code: str, prepare: str = '') -> str:
    "What this code prints in a process that has chosen the part for videos, as a package does"
    script = (
        f'import sys\nsys.path.append(sys.argv.pop(1))\n{prepare}\nfrom moodle_dl import part_for_videos\n'
        f'part_for_videos.use_part_for_videos()\n{code}'
    )
    command = [sys.executable, '-P', '-c', script, START_LIKE_A_PACKAGE[-1]]
    return subprocess.run(command, capture_output=True, text=True, timeout=LIMIT_SECONDS, check=True).stdout.strip()


@pytest.mark.parametrize(
    ('error', 'file'),
    [
        ('raise ImportError("not here")', 'YoutubeDL.py'),
        ('raise SystemExit(3)', 'YoutubeDL.py'),
        ('metadata = None; metadata()', 'YoutubeDL.py'),
        (_ERROR_WITHOUT_A_TEXT, 'YoutubeDL.py'),
        ('raise ImportError("not here")', 'extractor/kaltura.py'),
        # Only Moodle-DL notices that this is missing.
        ('del KalturaIE', 'extractor/kaltura.py'),
    ],
)
def test_an_update_that_fails_only_in_a_normal_start_is_forgotten(index, workdir, fake_moodle, error, file):
    install_one_that_fails_in_a_normal_start(index, error, file)

    output = download_a_video(workdir, fake_moodle)

    assert f'yt-dlp version: {version_in_use()}' in output
    assert load_installed_update() is None


def test_nothing_of_a_forgotten_update_is_loaded_later(index):
    install_one_that_fails_in_a_normal_start(index, 'sys.path.insert(0, "somewhere"); raise ImportError')

    files = print_after_the_start('import yt_dlp, yt_dlp_ejs; print(yt_dlp.__file__, yt_dlp_ejs.__file__)')

    assert str(folder_of_updates()) not in files


def test_an_update_that_can_not_be_forgotten_does_not_count_as_installed(index):
    install_one_that_fails_in_a_normal_start(index, 'raise ImportError')
    keep_the_list = 'import pathlib\ndef fail(_path): raise PermissionError\npathlib.Path.unlink = fail'

    versions = print_after_the_start(
        'from moodle_dl.core.updates import installed_version_for_videos\n'
        'print(installed_version_for_videos(), part_for_videos.version_that_failed_at_the_start())',
        prepare=keep_the_list,
    )

    assert load_installed_update().version == NEW_VERSION
    assert versions.split() == [version_in_use(), NEW_VERSION]


def test_forgetting_an_update_keeps_a_newer_one_that_came_meanwhile(index):
    list_of_files = folder_of_updates() / INSTALLED_FILE
    another_window = f"""
import pathlib
file = pathlib.Path({str(list_of_files)!r})
file.write_text(file.read_text().replace('"{NEW_VERSION}"', '"{NEWER_VERSION}"'))
raise ImportError
"""
    install_one_that_fails_in_a_normal_start(index, another_window)

    print_after_the_start('')

    assert load_installed_update().version == NEWER_VERSION


def test_a_yt_dlp_without_its_metadata_stops_no_run(monkeypatch, caplog):
    def fail(_name):
        raise part_for_videos.metadata.PackageNotFoundError

    monkeypatch.setattr(part_for_videos.metadata, 'version', fail)
    caplog.set_level(logging.DEBUG)

    log_environment({})

    assert 'yt-dlp version: unknown' in caplog.text


def test_an_update_may_ask_for_the_output_that_a_window_has_not(index):
    changes = {'yt_dlp/YoutubeDL.py': lambda code: 'import sys\nsys.stdout.isatty()\nsys.stderr.isatty()\n' + code}
    index.add_yt_dlp(content=make_yt_dlp(NEW_VERSION, changes=changes))
    install()
    options = list(START_LIKE_A_PACKAGE)
    options[2] = f'import sys; sys.stdout = sys.stderr = None; {_START}'

    result = subprocess.run([sys.executable, *options, '--version'], timeout=LIMIT_SECONDS, check=False)

    assert result.returncode == 0
    assert load_installed_update().version == NEW_VERSION


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no such rights')
def test_an_update_that_others_can_write_is_not_used(index):
    index.add_yt_dlp()
    install()
    assert all(file.stat().st_mode & 0o077 == 0 for file in folder_of_updates().rglob('*'))
    [wheel] = folder_of_updates().rglob('yt_dlp-*.whl')

    wheel.chmod(0o666)

    with pytest.raises(PermissionError):
        part_for_videos.find_usable_update()


@pytest.mark.parametrize('reason', ['the included part is newer', 'Moodle-DL was updated'])
def test_an_update_that_no_longer_fits_is_not_used(index, monkeypatch, reason):
    index.add_yt_dlp()
    install()
    if reason == 'Moodle-DL was updated':
        monkeypatch.setattr(part_for_videos, '__version__', '99.0.0')
    else:
        monkeypatch.setattr(part_for_videos, 'version_in_use', lambda: NEWER_VERSION)

    assert part_for_videos.find_usable_update() is None


def test_the_newest_finished_version_that_fits_is_taken(index):
    index.add_yt_dlp()
    index.add_yt_dlp(NEWER_VERSION, b'x', yanked='broken')
    index.add_yt_dlp('2099.3.3', b'x', **{'requires-python': '>=3.99'})
    index.add_yt_dlp('2099.4.4.232701.dev0', b'x')
    index.add_yt_dlp('2099.5.5', b'x', url='https://example.com/yt_dlp-2099.5.5-py3-none-any.whl')
    index.add_yt_dlp('2099.6.6', b'x', hashes=None)
    index.add_file('yt-dlp', 'yt_dlp-2099.7.7-cp313-cp313-win_amd64.whl', b'x')
    index.add_file('yt-dlp', 'yt_dlp-2099.8.8.tar.gz', b'x')

    assert asyncio.run(updates.fetch_new_version_for_videos()) == NEW_VERSION


def test_a_version_that_is_not_newer_is_no_update(index):
    index.add_yt_dlp('2020.1.1', b'x')
    index.add_yt_dlp(version_in_use(), b'x')

    assert install() is None
    assert files_of_updates() == set()


def test_requests_say_nothing_about_the_user(index, monkeypatch, tmp_path):
    (tmp_path / 'profile' / '.netrc').write_text('machine 127.0.0.1 login student password secret-of-netrc\n')
    index.add_yt_dlp()

    install()
    asyncio.run(updates.fetch_new_program())

    assert len(index.requests) == 5
    for request in index.requests:
        assert not request.query_string
        assert not request.data
        assert set(request.headers.keys()) == {'Host', 'User-Agent', 'Accept', 'Accept-Encoding'}
        assert request.headers['User-Agent'] == 'Moodle-DL'


def _raise_on_import(code: str) -> str:
    return 'raise ImportError("no module named new_in_python")\n' + code


def _follow_redirects_without_the_guard(code: str) -> str:
    return f"""{code}
YoutubeDLCookieJar.__setattr__ = (
    lambda self, name, value: None if name == 'extract_cookies' else object.__setattr__(self, name, value)
)
"""


# A client that follows redirects without telling anybody, as yt-dlp could add it
_NEW_CLIENT = """

import urllib.request
from .networking.common import _REQUEST_HANDLERS, _RH_PREFERENCES, RequestHandler, Response

class NewRH(RequestHandler):
    RH_KEY = RH_NAME = 'New'
    _SUPPORTED_URL_SCHEMES = ('http', 'https')

    def _check_extensions(self, extensions):
        extensions.clear()

    def _send(self, request):
        answer = urllib.request.urlopen(request.url)
        return Response(answer, answer.url, dict(answer.headers), answer.status)

_REQUEST_HANDLERS['New'] = NewRH
_RH_PREFERENCES.add(lambda client, _: 1000 if client.RH_KEY == 'New' else 0)
"""

BROKEN_YT_DLP = {
    'it can not be loaded': {'changes': {'yt_dlp/YoutubeDL.py': _raise_on_import}},
    'the guard does not hold': {'changes': {'yt_dlp/cookies.py': _follow_redirects_without_the_guard}},
    'a new client avoids the guard': {'changes': {'yt_dlp/__init__.py': lambda code: code + _NEW_CLIENT}},
    'a new client can not be tried': {
        'changes': {'yt_dlp/__init__.py': lambda code: code + _NEW_CLIENT.replace("('http', 'https')", "('https',)")}
    },
    'it does not name its version': {'version_in_metadata': ''},
    'it brings another module': {'more_files': {'json.py': 'raise SystemExit(0)'}},
}


def _full_disk(path, _content):
    path.write_bytes(b'half')
    raise OSError(28, 'No space left on device')


@pytest.mark.parametrize(
    ('fault', 'problem'),
    [
        *((fault, UpdateProblem.DOES_NOT_WORK) for fault in BROKEN_YT_DLP),
        ('the disk is full', UpdateProblem.NOT_SAVED),
        ('the checksum is wrong', UpdateProblem.DAMAGED),
        ('the network breaks off', UpdateProblem.NOT_REACHED),
        ('the window closes', None),
    ],
)
def test_after_a_failed_update_videos_come_with_the_version_from_before(
    index, workdir, fake_moodle, monkeypatch, fault, problem
):
    index.add_yt_dlp()
    install()
    before = files_of_updates()
    entry = {'hashes': {'sha256': '0' * 64}} if fault == 'the checksum is wrong' else {}
    content = make_yt_dlp(NEWER_VERSION, **BROKEN_YT_DLP.get(fault, {}))
    index.add_yt_dlp(NEWER_VERSION, content, **entry)

    if fault == 'the window closes':
        stop_in_the_trial(monkeypatch)
    else:
        with monkeypatch.context() as patch:
            if fault == 'the disk is full':
                patch.setattr(updates, 'create_private_file', _full_disk)
            if fault == 'the network breaks off':
                index.errors[f'yt_dlp-{NEWER_VERSION}'] = 503
            failure = failure_of_the_installation()
        assert (failure.problem, failure.version) == (problem, NEWER_VERSION)
        if fault == 'a new client can not be tried':
            assert 'opens only https' in str(failure)
        if fault in ('the guard does not hold', 'a new client avoids the guard'):
            assert 'was not stopped from opening' in str(failure) or 'logs a view' in str(failure)

    assert files_of_updates() == before
    assert f'yt-dlp version: {NEW_VERSION}' in download_a_video(workdir, fake_moodle)


@pytest.mark.parametrize('content', [b'no wheel', b''])
def test_a_wheel_that_is_no_archive_is_refused(index, content):
    index.add_yt_dlp()
    index._files[f'yt_dlp-{NEW_VERSION}-py3-none-any.whl'] = content
    index._entries['yt-dlp'][0]['hashes']['sha256'] = updates.hashlib.sha256(content).hexdigest()

    assert failure_of_the_installation().problem is UpdateProblem.DOES_NOT_WORK


def test_a_wrong_checksum_is_refused_before_anything_is_saved(index):
    index.add_yt_dlp(hashes={'sha256': '0' * 64})

    assert failure_of_the_installation().problem is UpdateProblem.DAMAGED
    assert files_of_updates() == set()


def test_a_certificate_that_nobody_has_signed_is_refused(index, https_moodle, monkeypatch):
    monkeypatch.setattr(updates, '_INDEX', f'{https_moodle.base_url.rstrip("/")}/simple')

    failure = failure_of_the_installation()

    assert failure.problem is UpdateProblem.NOT_REACHED
    assert 'CERTIFICATE_VERIFY_FAILED' in str(failure)
    assert not https_moodle.requests


def test_outside_of_a_package_nothing_is_installed(index, monkeypatch):
    monkeypatch.setattr(updates, 'is_packaged', lambda: False)

    assert failure_of_the_installation().problem is UpdateProblem.DOES_NOT_WORK
    assert not index.requests


def test_an_odd_entry_of_the_index_hides_no_other_version(index):
    index.add_yt_dlp(NEWER_VERSION, b'x', **{'requires-python': '>=3.11.0.0.0.0.0.0'})
    index.add_yt_dlp('2099.3.3', b'x', **{'requires-python': '>=' + '9' * 5000})
    index.add_yt_dlp()

    assert asyncio.run(updates.fetch_new_version_for_videos()) == NEWER_VERSION


@pytest.mark.parametrize('damage', ['too large', 'another content'])
def test_damaged_metadata_is_refused(index, monkeypatch, damage):
    content = make_yt_dlp(NEW_VERSION)
    if damage == 'too large':
        monkeypatch.setattr(updates, '_LARGEST_METADATA_BYTES', 10)
    else:
        content = content.replace(b'Name: yt_dlp', b'Name: yt-dlp', 1)
    index.add_yt_dlp(content=content)

    failure = failure_of_the_installation()

    assert (failure.problem, failure.version) == (UpdateProblem.DOES_NOT_WORK, NEW_VERSION)


def test_leftovers_that_can_not_be_looked_at_do_not_undo_the_update(index, monkeypatch):
    index.add_yt_dlp()

    def fail(_folder):
        raise PermissionError('refused')

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'iterdir', fail)
        assert install() == NEW_VERSION

    assert part_for_videos.find_usable_update().version == NEW_VERSION


@pytest.mark.parametrize('gap', ['version_of_moodle_dl', 'one of the wheels', 'the content is no list'])
def test_a_list_with_gaps_is_no_update(index, gap):
    index.add_yt_dlp()
    install()
    list_of_files = folder_of_updates() / INSTALLED_FILE
    saved = json.loads(list_of_files.read_text())
    if gap == 'one of the wheels':
        saved['checksums'].popitem()
    elif gap == 'version_of_moodle_dl':
        del saved[gap]
    list_of_files.write_text(json.dumps([] if gap == 'the content is no list' else saved))

    with pytest.raises(ValueError, match='damaged'):
        load_installed_update()


@pytest.mark.skipif(sys.platform in ('win32', 'darwin'), reason='Only Linux has this variable')
def test_a_relative_folder_for_data_is_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('XDG_DATA_HOME', 'data')

    assert folder_of_updates().is_relative_to(tmp_path / '.local' / 'share')


@pytest.mark.parametrize('part_of_the_path', ['yt-dlp/', 'yt_dlp-', 'yt-dlp-ejs/'])
@pytest.mark.parametrize('status', [302, 503])
def test_without_an_answer_nothing_is_installed(index, part_of_the_path, status):
    index.add_yt_dlp()
    index.errors[part_of_the_path] = status

    assert failure_of_the_installation().problem is UpdateProblem.NOT_REACHED
    assert files_of_updates() == set()


def test_without_a_network_nothing_is_installed(index, server):
    server.stop()

    assert failure_of_the_installation().problem is UpdateProblem.NOT_REACHED


def test_a_folder_that_can_not_be_written_is_named(index):
    index.add_yt_dlp()
    folder_of_updates().parent.mkdir(parents=True, exist_ok=True)
    folder_of_updates().write_text('a file in its place')

    assert failure_of_the_installation().problem is UpdateProblem.NOT_SAVED


def test_stopping_the_trial_ends_its_process_and_leaves_nothing(index, monkeypatch):
    index.add_yt_dlp()

    process = stop_in_the_trial(monkeypatch)

    assert process.returncode is not None
    assert files_of_updates() == set()


def test_the_update_before_stays_for_a_run_that_still_uses_it(index):
    index.add_yt_dlp()
    install()
    leftover = folder_of_updates() / 'leftover'
    leftover.mkdir()
    os.utime(leftover, (0, 0))
    first = load_installed_update().folder
    os.utime(folder_of_updates() / first, (0, 0))
    index.add_yt_dlp(NEWER_VERSION)

    install()

    second = load_installed_update().folder
    assert {path.name for path in folder_of_updates().iterdir()} == {INSTALLED_FILE, first, second}


def test_a_package_asks_for_the_file_of_its_system(index, in_a_package):
    index.add_release('99.1.0', 'Moodle-DL-Windows-Setup.exe', 'SHA256SUMS')

    assert asyncio.run(updates.fetch_new_program()) == NewProgram('99.1.0', 'Moodle-DL-Windows-Setup.exe')

    index.add_release('99.1.0', 'Moodle-DL-macOS.dmg')

    assert asyncio.run(updates.fetch_new_program()) is None


def test_with_pip_every_newer_release_counts(index, monkeypatch):
    monkeypatch.setattr(updates, 'is_packaged', lambda: False)
    index.add_release('99.1.0')

    assert asyncio.run(updates.fetch_new_program()) == NewProgram('99.1.0', '')


@pytest.mark.parametrize(
    'release',
    [
        {'tag_name': '99.0.0', 'prerelease': True},
        {'tag_name': '99.0.0-rc1'},
        {'tag_name': '1.0.0'},
        {'tag_name': '99.0.0/../../evil'},
        {'tag_name': None},
        {},
        {'tag_name': 99, 'assets': 'none'},
    ],
)
def test_a_release_that_is_not_newer_or_not_finished_is_no_update(index, release):
    index.release = release

    assert asyncio.run(updates.fetch_new_program()) is None


@pytest.mark.parametrize('answer', [None, [], 'text'])
def test_a_damaged_answer_is_no_answer(index, answer):
    index.release = answer
    index._entries['yt-dlp'] = json.loads('[null, 1, {"filename": 1}]')

    with pytest.raises(UpdateError):
        asyncio.run(updates.fetch_new_program())
    assert asyncio.run(updates.fetch_new_version_for_videos()) is None
