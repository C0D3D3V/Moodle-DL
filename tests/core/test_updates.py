"""Looking for updates, and installing the one for videos from an index on this computer."""

import asyncio
import json
import logging
import os
import subprocess
import sys
import threading

import pytest
from pytest_httpserver import HTTPServer

from moodle_dl import part_for_videos
from moodle_dl.core import updates
from moodle_dl.core.updates import NewProgram, UpdateError, UpdateProblem
from moodle_dl.part_for_videos import INSTALLED_FILE, folder_of_updates, load_installed_update, version_in_use
from tests.conftest import write_config
from tests.fake_moodle import section
from tests.fake_updates import (
    NEW_VERSION,
    NEWER_VERSION,
    START_LIKE_A_PACKAGE,
    fake_updates,
    make_yt_dlp,
    use_profile,
)

LIMIT_SECONDS = 300
VIDEO = b'\x00\x00\x00\x18ftypmp42' + b'v' * 5000


@pytest.fixture
def index(monkeypatch, tmp_path):
    use_profile(monkeypatch, tmp_path / 'profile')
    # A slow computer is no failure here.
    monkeypatch.setattr(updates, 'LIMIT_SECONDS_OF_THE_TRIAL', LIMIT_SECONDS)
    with fake_updates(monkeypatch) as index:
        yield index


@pytest.fixture
def in_a_package(monkeypatch):
    monkeypatch.setattr(updates, 'is_packaged', lambda: True)
    monkeypatch.setattr(updates, '_PACKAGE_FOR_THIS_SYSTEM', {sys.platform: 'Moodle-DL-Windows-Setup.exe'})


def install() -> str | None:
    return asyncio.run(updates.install_update_for_videos())


def failure_of_the_installation() -> UpdateError:
    with pytest.raises(UpdateError) as failure:
        install()
    return failure.value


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


BROKEN_YT_DLP = {
    'it can not be loaded': {'changes': {'yt_dlp/YoutubeDL.py': _raise_on_import}},
    'the guard does not hold': {'changes': {'yt_dlp/cookies.py': _follow_redirects_without_the_guard}},
    'it brings another module': {'more_files': {'json.py': 'raise SystemExit(0)'}},
}


@pytest.mark.parametrize('fault', BROKEN_YT_DLP)
def test_an_update_that_does_not_work_changes_nothing(index, fault):
    index.add_yt_dlp()
    install()
    before = files_of_updates()
    index.add_yt_dlp(NEWER_VERSION, make_yt_dlp(NEWER_VERSION, **BROKEN_YT_DLP[fault]))

    failure = failure_of_the_installation()

    assert (failure.problem, failure.version) == (UpdateProblem.DOES_NOT_WORK, NEWER_VERSION)
    assert files_of_updates() == before
    assert load_installed_update().version == NEW_VERSION
    if fault == 'the guard does not hold':
        assert 'was not stopped from opening' in str(failure) or 'logs a view' in str(failure)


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


@pytest.mark.parametrize('part_of_the_path', ['yt-dlp/', 'yt_dlp-', 'yt-dlp-ejs/'])
@pytest.mark.parametrize('status', [302, 503])
def test_without_an_answer_nothing_is_installed(index, part_of_the_path, status):
    index.add_yt_dlp()
    index.errors[part_of_the_path] = status

    assert failure_of_the_installation().problem is UpdateProblem.NOT_REACHED
    assert files_of_updates() == set()


def test_without_a_network_nothing_is_installed(index):
    index.server.stop()

    assert failure_of_the_installation().problem is UpdateProblem.NOT_REACHED


def test_a_folder_that_can_not_be_written_is_named(index):
    index.add_yt_dlp()
    folder_of_updates().parent.mkdir(parents=True, exist_ok=True)
    folder_of_updates().write_text('a file in its place')

    assert failure_of_the_installation().problem is UpdateProblem.NOT_SAVED


def test_a_full_disk_leaves_the_last_update(index, monkeypatch):
    index.add_yt_dlp()
    install()
    before = files_of_updates()
    index.add_yt_dlp(NEWER_VERSION)

    def fail(path, _content):
        path.write_bytes(b'half')
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(updates, 'create_private_file', fail)

    assert failure_of_the_installation().problem is UpdateProblem.NOT_SAVED
    assert files_of_updates() == before


def test_stopping_the_trial_ends_its_process_and_leaves_nothing(index, monkeypatch, tmp_path):
    index.add_yt_dlp()
    processes = []
    started = threading.Event()

    class Process(subprocess.Popen):
        def __init__(self, *args, **options):
            super().__init__([sys.executable, '-c', 'import time; time.sleep(3600)'], **options)
            processes.append(self)
            started.set()

    monkeypatch.setattr(updates.subprocess, 'Popen', Process)

    async def stop_in_the_middle():
        work = asyncio.create_task(updates.install_update_for_videos())
        assert await asyncio.to_thread(started.wait, LIMIT_SECONDS)
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work

    asyncio.run(stop_in_the_middle())

    assert processes[0].returncode is not None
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


def test_with_pip_every_newer_release_counts(index):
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
