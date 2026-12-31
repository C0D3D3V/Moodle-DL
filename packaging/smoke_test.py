"""
Tries a finished package as a student uses it: it opens the window, shows the login page of the fake Moodle in the
built-in browser and syncs a course over https with a file and a lecture, whose picture and sound the included ffmpeg
has to join. At the end it installs an update for videos from an index on this computer.

    uv run --no-dev --group packaging python packaging/smoke_test.py dist/<package>

The programs of the package find no Python and no ffmpeg, because their PATH is nearly empty. The setup program is
installed and removed for the current user, so try it only on a computer without an installed Moodle-DL.
"""

import contextlib
import json
import logging
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import double_clicks
from double_clicks import LIMIT_SECONDS, open_window, start, stop
from sources import ROOT, SYSTEM
from werkzeug.serving import make_server
from werkzeug.wrappers import Request, Response

sys.path.insert(1, str(ROOT))

from moodle_dl.packaged_program import TRY_UPDATE_OPTION  # noqa: E402
from moodle_dl.part_for_videos import INSTALLED_FILE, folder_of_updates  # noqa: E402
from moodle_dl.version import __version__  # noqa: E402
from tests.fake_moodle import TOKEN, FakeMoodle, resource_module, section  # noqa: E402
from tests.fake_updates import (  # noqa: E402
    NEW_VERSION,
    NEWER_VERSION,
    FakeUpdates,
    make_yt_dlp,
    only_in_a_normal_start,
)

VIDEO_FOLDER = Path(__file__).resolve().parent / 'video'
# Valid for 127.0.0.1, but nobody has signed it.
CERTIFICATE = ROOT / 'tests' / 'fixtures' / 'self_signed_localhost.pem'
PDF = b'%PDF-1.4 exercise sheet\n'

# Older than the others of this test, which come after it
VERSION_THAT_FAILS_AT_THE_START = '2098.1.1'
# The update leaves a file with the name of the program that uses it, beside its wheel.
# Some libraries ask for the output, which the window has not on Windows.
TELL_WHO_USES_THE_UPDATE = """
import pathlib, sys
sys.stdout.isatty()
pathlib.Path(__file__).parents[2].joinpath(pathlib.Path(sys.executable).stem + '.used').touch()
"""
# The package has no command for it, and its addresses are fixed. So this pretends to be an update that is tried, and
# installs the real one from within the package. A program with a window can not print the result.
INSTALL_UPDATE = """
import asyncio, os, pathlib
from moodle_dl.core import updates
for name, address in {addresses}.items():
    setattr(updates, name, address)
try:
    result = asyncio.run(updates.install_update_for_videos())
except updates.UpdateError as error:
    result = f'{{error.problem.name}} {{error}}'
pathlib.Path({result!r}).write_text(result, encoding='utf-8')
os._exit(0)
"""


@dataclass(frozen=True)
class Programs:
    # What a double click starts
    window: list[str]
    command_line: list[str]
    # Only on Windows. They have to refuse their work while Moodle-DL runs.
    update: list[str] | None = None
    removal: list[str] | None = None


def main(package: Path) -> None:
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    openers = {'.AppImage': open_appimage, '.exe': install_with_setup, '.dmg': install_from_dmg}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        with openers[package.suffix](package, Path(folder)) as programs:
            environment = environment_without_other_programs(Path(folder))
            try_command_line(programs, environment)
            try_built_in_browser(programs, environment)
            if SYSTEM == 'macos' and 'GITHUB_ACTIONS' in os.environ:
                try_many_first_starts(programs, environment, Path(folder))
            try_window(programs, environment)
            try_sync(programs, environment, Path(folder) / 'courses')
            try_update_for_videos(programs, environment, Path(folder))
            if programs.update:
                try_setup_while_moodle_dl_runs(programs, environment, Path(folder) / 'waiting run')


@contextlib.contextmanager
def open_appimage(package: Path, folder: Path) -> Iterator[Programs]:
    program = folder / 'folder with spaces' / package.name
    program.parent.mkdir()
    shutil.copy2(package, program)
    yield Programs([str(program)], [str(program)])


@contextlib.contextmanager
def install_from_dmg(package: Path, folder: Path) -> Iterator[Programs]:
    volume = folder / 'volume'
    subprocess.run(['hdiutil', 'attach', '-nobrowse', '-readonly', '-mountpoint', volume, package], check=True)
    try:
        # As dragging the app to Applications does. It has to keep the signature.
        app = folder / 'Applications' / 'Moodle-DL.app'
        subprocess.run(['ditto', volume / app.name, app], check=True)
    finally:
        subprocess.run(['hdiutil', 'detach', '-force', volume], check=True)
    subprocess.run(['codesign', '--verify', '--deep', '--strict', '--verbose', app], check=True)
    programs = app / 'Contents' / 'MacOS'
    yield Programs([str(programs / 'Moodle-DL-GUI')], [str(programs / 'moodle-dl')])


@contextlib.contextmanager
def install_with_setup(package: Path, folder: Path) -> Iterator[Programs]:
    installed = Path(os.environ['LOCALAPPDATA']) / 'Programs' / 'Moodle-DL'
    if installed.exists():
        raise SystemExit(f'Moodle-DL is already installed in {installed}')
    silent = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART']
    path_before = path_of_user()
    install = [str(package), *silent, '/TASKS=addtopath']
    run(install)
    # An update removes what only the older version had, and leaves the files of the user alone.
    file_of_older_version = installed / '_internal' / 'only-in-the-older-version.dll'
    file_of_user = installed / 'My course' / 'lecture.pdf'
    file_of_older_version.touch()
    file_of_user.parent.mkdir()
    file_of_user.write_bytes(PDF)
    run(install)
    check(not file_of_older_version.exists(), 'an update removes the files of the older version')
    check(path_of_user().split(';').count(str(installed)) == 1, 'the terminal knows the folder, also after an update')

    remove = [str(installed / 'unins000.exe'), *silent]
    yield Programs([str(installed / 'Moodle-DL-GUI.exe')], [str(installed / 'moodle-dl.exe')], install, remove)

    run(remove)
    wait_until(lambda: not (installed / '_internal').exists() and not (installed / 'unins000.exe').exists())
    check(not folder_of_updates().exists(), 'removing Moodle-DL removes the update for videos')
    left = [path.name for path in installed.rglob('*') if path.is_file()]
    check(left == [file_of_user.name], f'removing Moodle-DL leaves exactly the files of the user: {left}')
    check(path_of_user().rstrip(';') == path_before.rstrip(';'), 'the PATH of the user is as before')
    shutil.rmtree(installed)


def path_of_user() -> str:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
        try:
            return winreg.QueryValueEx(key, 'Path')[0]
        except FileNotFoundError:
            return ''


def environment_without_other_programs(folder: Path) -> dict[str, str]:
    environment = {name: value for name, value in os.environ.items() if not name.startswith(('PYTHON', 'VIRTUAL_ENV'))}
    if SYSTEM == 'windows':
        environment['PATH'] = str(Path(os.environ['SYSTEMROOT']) / 'System32')
        return environment
    home, programs = folder / 'home', folder / 'no programs'
    home.mkdir()
    programs.mkdir()
    return {
        **{name: value for name, value in environment.items() if not name.startswith('XDG_')},
        'PATH': str(programs),
        'HOME': str(home),
    }


def try_command_line(programs: Programs, environment: dict[str, str]) -> None:
    output = run([*programs.command_line, '--version'], environment)
    check(__version__ in output, 'the command line starts')


def try_built_in_browser(programs: Programs, environment: dict[str, str]) -> None:
    check_browser = [*programs.command_line, '--check-built-in-browser']
    run(check_browser, environment)
    with serve_fake_moodle() as site:
        # Then the start page leads to the login page, as with a login of the university.
        site.web_login.type_of_login = 3
        run([*check_browser, site.base_url], environment)
    check('GET /login/index.php' in site.requests, 'the built-in browser shows the login page of a Moodle over https')


def try_many_first_starts(programs: Programs, environment: dict[str, str], folder: Path) -> None:
    "Only while the reason is searched why the first window of a run on macOS sometimes does not answer."
    app = Path(programs.window[0]).parents[2]
    real_library = Path.home() / 'Library'
    failures = 0
    for number in range(1, 26):
        for left in (
            real_library / 'Application Support' / 'Moodle-DL',
            real_library / 'Saved Application State' / 'io.github.c0d3d3v.moodle-dl.savedState',
        ):
            shutil.rmtree(left, ignore_errors=True)
        home, copy = folder / f'home {number}', folder / f'copy {number}' / app.name
        home.mkdir()
        subprocess.run(['ditto', app, copy], check=True)
        command = [str(copy / 'Contents' / 'MacOS' / Path(programs.window[0]).name)]
        started = time.monotonic()
        try:
            with open_window(command, environment | {'HOME': str(home)}) as window:
                print(f'first start {number}: {time.monotonic() - started:.1f} s', flush=True)
                if number == 1:
                    print(double_clicks._native_stacks(window.pid), flush=True)
        except SystemExit as error:
            failures += 1
            print(f'first start {number} failed: {error}', flush=True)
        shutil.rmtree(copy.parent)
        if failures == 3:
            break
    check(failures == 0, f'no first start fails, but {failures} did')


def try_window(programs: Programs, environment: dict[str, str]) -> None:
    with open_window(programs.window, environment):
        pass


def try_sync(programs: Programs, environment: dict[str, str], folder: Path) -> None:
    with course_with_lecture(folder) as site:
        sync = [*programs.command_line, '--path', str(folder), '--verbose']
        refusal = run(sync, environment, expected_status=1)
        check('CERTIFICATE_VERIFY_FAILED' in refusal and not site.requests, 'an unsigned certificate is refused')
        # Moodle-DL says so if it does not find its own list of authorities, and uses that of the system.
        check('Certifi could not find' not in refusal, 'the included list of authorities is used')

        sync_course(programs, environment, folder)


@contextlib.contextmanager
def course_with_lecture(folder: Path) -> Iterator[FakeMoodle]:
    "@param folder: Gets the config for the course"
    with serve(answer_with_video) as video_site, serve_fake_moodle() as site:
        lecture = resource_module(2, 'Lecture', f'http://{video_site}/lecture', 'Lecture', 0, 1)
        lecture['modname'] = 'url'
        lecture['contents'][0]['type'] = 'url'
        address = site.add_file('1/mod_resource/content/1/sheet.pdf', PDF)
        sheet = resource_module(1, 'Sheet', address, 'sheet.pdf', len(PDF), 1)
        site.add_course(1, 'Analysis', [section(1, 'Week 1', [sheet, lecture])])
        write_config(folder, site.domain, download_linked_files=True)
        yield site


def sync_course(programs: Programs, environment: dict[str, str], folder: Path) -> str:
    "@return: The output"
    sync = [*programs.command_line, '--path', str(folder), '--verbose']
    output = run(sync, environment | {'SSL_CERT_FILE': str(CERTIFICATE)})
    files = [file for file in folder.rglob('*') if file.is_file()]
    try:
        check([file.read_bytes() for file in files if file.suffix == '.pdf'] == [PDF], 'a sync over https gets a file')
        videos = [file.read_bytes() for file in files if file.suffix == '.mp4']
        # The names of the formats that a joined file has in its table of contents
        is_joined = len(videos) == 1 and b'avc1' in videos[0] and b'mp4a' in videos[0]
        check(is_joined, 'the included ffmpeg joins picture and sound')
    except SystemExit:
        print(output, *files, sep='\n')
        raise
    return output


def try_update_for_videos(programs: Programs, environment: dict[str, str], folder: Path) -> None:
    with mock.patch.dict(os.environ, environment, clear=True):
        updates = folder_of_updates()

    def programs_that_used_the_update() -> list[str]:
        "Since the last call"
        signs = list(updates.rglob('*.used'))
        for sign in signs:
            sign.unlink()
        return [sign.stem for sign in signs]

    index = None
    with serve(lambda request: index.handle(request)) as host:
        index = FakeUpdates(f'http://{host}')
        installer = folder / 'installer'
        installer.mkdir()
        result = folder / 'result of the installation'
        with zipfile.ZipFile(installer / 'installer.whl', 'w') as wheel:
            wheel.writestr('yt_dlp/__init__.py', INSTALL_UPDATE.format(addresses=index.addresses(), result=str(result)))
        install = [*programs.window, TRY_UPDATE_OPTION, str(installer)]

        failure = only_in_a_normal_start('raise ImportError("fails at the start")')
        changes = {'yt_dlp/extractor/kaltura.py': lambda code: failure + code}
        index.add_yt_dlp(VERSION_THAT_FAILS_AT_THE_START, make_yt_dlp(VERSION_THAT_FAILS_AT_THE_START, changes=changes))
        starts = {
            'command line': lambda: run([*programs.command_line, '--version'], environment),
            'window': lambda: try_window(programs, environment),
        }
        for name, start_program in starts.items():
            run(install, environment)
            is_installed = result.read_text(encoding='utf-8') == VERSION_THAT_FAILS_AT_THE_START
            check(is_installed and (updates / INSTALLED_FILE).exists(), 'its trial does not notice that it will fail')
            for _ in range(2):
                start_program()
                check(not (updates / INSTALLED_FILE).exists(), f'the {name} starts and has forgotten the update')

        changes = {'yt_dlp/__init__.py': lambda code: code + TELL_WHO_USES_THE_UPDATE}
        index.add_yt_dlp(NEW_VERSION, make_yt_dlp(NEW_VERSION, changes=changes))
        run(install, environment)
        check(result.read_text(encoding='utf-8') == NEW_VERSION, 'the window can install an update for videos')
        check(programs_that_used_the_update() == ['moodle-dl'], 'the command line has tried it')

        changes = {'yt_dlp/YoutubeDL.py': lambda code: 'raise ImportError("a module that Python lacks")\n' + code}
        index.add_yt_dlp(NEWER_VERSION, make_yt_dlp(NEWER_VERSION, changes=changes))
        run(install, environment)
        reason = result.read_text(encoding='utf-8')
        is_refused = reason.startswith('DOES_NOT_WORK') and 'a module that Python lacks' in reason
        check(is_refused, f'an update that can not be loaded is refused: {reason if not is_refused else ""}')

    with open_window(programs.window, environment):
        pass
    check(programs_that_used_the_update() == ['Moodle-DL-GUI'], 'the window uses the update from before')
    with course_with_lecture(folder / 'courses with the update'):
        output = sync_course(programs, environment, folder / 'courses with the update')
    check(programs_that_used_the_update() == ['moodle-dl'], 'a sync uses the update')
    check(f'yt-dlp version: {NEW_VERSION}' in output, 'the log names the update')

    for wheel in updates.rglob('yt_dlp-*.whl'):
        wheel.write_bytes(wheel.read_bytes()[:-1])
    with open_window(programs.window, environment), course_with_lecture(folder / 'courses with a damaged update'):
        output = sync_course(programs, environment, folder / 'courses with a damaged update')
    check('The update for videos is not used' in output, 'the log says that the update is damaged')
    check(programs_that_used_the_update() == [], 'with a damaged update both programs use the included part')


def write_config(folder: Path, domain: str, **options) -> None:
    folder.mkdir()
    config = {'token': TOKEN, 'moodle_domain': domain, 'moodle_path': '/', **options}
    (folder / 'config.json').write_text(json.dumps(config), encoding='utf-8')


def try_setup_while_moodle_dl_runs(programs: Programs, environment: dict[str, str], folder: Path) -> None:
    installed = Path(programs.window[0]).parent
    running = {
        'the window is open': open_window(programs.window, environment),
        'a run of the task planner works': run_that_waits(programs, environment, folder),
    }
    for situation, moodle_dl in running.items():
        with moodle_dl as program:
            before = state_of_files(installed)
            run(programs.update, expected_status=1)
            run(programs.removal, expected_status=1)
            check(state_of_files(installed) == before, f'no update and no removal changes a file while {situation}')
            check(program.poll() is None, 'Moodle-DL still runs')


@contextlib.contextmanager
def run_that_waits(programs: Programs, environment: dict[str, str], folder: Path) -> Iterator[subprocess.Popen]:
    "A run whose Moodle does not answer"
    is_asked, may_answer = threading.Event(), threading.Event()

    def answer(_request: Request) -> Response:
        is_asked.set()
        may_answer.wait(LIMIT_SECONDS)
        return Response(status=503)

    with serve(answer) as host, tempfile.TemporaryFile() as output:
        write_config(folder, host, use_http=True)
        program = start([*programs.command_line, '--path', str(folder)], environment, output)
        try:
            wait_until(lambda: is_asked.is_set() or program.poll() is not None)
            if not is_asked.is_set():
                output.seek(0)
                raise SystemExit(f'The run ended too early: {output.read().decode(errors="replace")}')
            yield program
        finally:
            stop(program)
            may_answer.set()


def state_of_files(folder: Path) -> dict[str, tuple[int, int]]:
    files = {file: file.stat() for file in folder.rglob('*') if file.is_file()}
    return {str(file): (state.st_size, state.st_mtime_ns) for file, state in files.items()}


def answer_with_video(request: Request) -> Response:
    if request.path == '/lecture':
        page = '<title>Lecture</title><video><source src="/lecture.m3u8" type="application/x-mpegURL"></video>'
        return Response(page, content_type='text/html')
    file = VIDEO_FOLDER / Path(request.path).name
    if not file.is_file():
        return Response(status=404)
    kind = 'application/vnd.apple.mpegurl' if file.suffix == '.m3u8' else 'video/mp2t'
    return Response(file.read_bytes(), content_type=kind)


@contextlib.contextmanager
def serve_fake_moodle() -> Iterator[FakeMoodle]:
    "Over https"
    site = None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(CERTIFICATE)
    with serve(lambda request: site.handle(request), context) as host:
        site = FakeMoodle(f'https://{host}/')
        yield site


@contextlib.contextmanager
def serve(answer: Callable[[Request], Response], https: ssl.SSLContext | None = None) -> Iterator[str]:
    "@return: Host and port of the server"
    server = make_server('127.0.0.1', 0, Request.application(answer), threaded=True, ssl_context=https)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield f'127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def run(command: list[str], environment: dict[str, str] | None = None, expected_status: int = 0) -> str:
    # A file, because a process that a program leaves behind would keep a pipe open.
    with tempfile.TemporaryFile() as output:
        started = time.monotonic()
        try:
            status = subprocess.run(
                command, env=environment, stdout=output, stderr=subprocess.STDOUT, timeout=LIMIT_SECONDS
            ).returncode
        except subprocess.TimeoutExpired:
            status = 'none, it was too slow'
        output.seek(0)
        text = output.read().decode(errors='replace')
    print(f'{time.monotonic() - started:5.1f} s  {" ".join(command)}', flush=True)
    if status != expected_status:
        raise SystemExit(f'{text}\nStatus: {status}')
    return text


def wait_until(is_true) -> None:
    deadline = time.monotonic() + LIMIT_SECONDS
    while not is_true():
        if time.monotonic() > deadline:
            raise SystemExit('It took too long')
        time.sleep(0.2)


def check(is_right: bool, what: str) -> None:
    if not is_right:
        raise SystemExit(f'Not true: {what}')
    print(f'ok: {what}', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
