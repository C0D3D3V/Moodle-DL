"""What the packages need from other files. The packages themselves are tried by packaging/smoke_test.py."""

import hashlib
import importlib.metadata
import lzma
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from moodle_dl import packaged_program
from tests.waiting import LIMIT_SECONDS, wait_until

PACKAGING = Path(__file__).resolve().parents[2] / 'packaging'


@pytest.fixture(autouse=True)
def path_to_the_scripts(monkeypatch):
    monkeypatch.setattr(sys, 'path', [*sys.path, str(PACKAGING)])


def test_a_download_with_another_content_is_refused(httpserver, monkeypatch, tmp_path):
    import sources

    monkeypatch.setattr(sources, 'BUILD_FOLDER', tmp_path)
    httpserver.expect_request('/tool').respond_with_data(b'something else')

    with pytest.raises(ValueError, match='checksum'):
        sources.fetch(sources.Source(httpserver.url_for('/tool'), '0' * 64))

    assert not any(tmp_path.iterdir())


def test_a_damaged_download_is_loaded_again(httpserver, monkeypatch, tmp_path):
    import sources

    monkeypatch.setattr(sources, 'BUILD_FOLDER', tmp_path)
    httpserver.expect_request('/tool').respond_with_data(b'the tool')
    source = sources.Source(httpserver.url_for('/tool'), hashlib.sha256(b'the tool').hexdigest())
    sources.fetch(source).write_bytes(b'the t')

    assert sources.fetch(source).read_bytes() == b'the tool'


def _installed_file(tmp_path, monkeypatch, name: str) -> Path:
    "A file of an installed Python package"
    import licences

    class Distribution(importlib.metadata.Distribution):
        files = [name]
        metadata = {'Name': 'some-package'}

        def read_text(self, _name):
            return None

        def locate_file(self, path):
            return tmp_path / path

    class PyInstaller(Distribution):
        files = []
        metadata = {'Name': 'pyinstaller'}

    monkeypatch.setattr(licences.importlib.metadata, 'distributions', lambda: [Distribution(), PyInstaller()])
    monkeypatch.setattr(licences, '_package_of_the_system', lambda _library: None)
    return tmp_path / name


def test_the_package_of_a_file_is_found(tmp_path, monkeypatch):
    import licences

    file = _installed_file(tmp_path, monkeypatch, 'some_package/module.py')

    assert set(licences._find_owners([file]).python_packages) == {'some-package', 'pyinstaller'}


@pytest.mark.parametrize('name', ['some_package.libs/libother-1a2b.so.3', 'some_package/.dylibs/libother.dylib'])
def test_a_library_inside_of_another_package_stops_the_build(tmp_path, monkeypatch, name):
    import licences

    file = _installed_file(tmp_path, monkeypatch, name)

    with pytest.raises(ValueError, match='libother'):
        licences._find_owners([file])


@pytest.mark.parametrize('name', ['unknown.so', 'libssl-3-x64.dll', 'vcruntime140.dll'])
def test_a_file_of_nobody_stops_the_build(tmp_path, monkeypatch, name):
    import licences

    _installed_file(tmp_path, monkeypatch, 'some_package/module.py')

    with pytest.raises(ValueError, match=name):
        licences._find_owners([tmp_path / name])


def test_a_package_may_bring_the_runtime_of_microsoft(tmp_path, monkeypatch):
    import licences

    file = _installed_file(tmp_path, monkeypatch, 'some_package/vcruntime140.dll')

    assert licences._find_owners([file]).has_runtime_of_microsoft


def test_the_build_for_windows_does_not_see_other_programs(monkeypatch, tmp_path):
    import build

    monkeypatch.setattr(build, 'SYSTEM', 'windows')
    monkeypatch.setenv('MOODLE_DL_COMMIT', 'abc')
    monkeypatch.setenv('SystemRoot', str(tmp_path / 'Windows'))
    monkeypatch.setenv('PATH', str(tmp_path / 'Java'))

    path = build.environment_of_the_build()['PATH']

    assert 'Java' not in path
    assert str(tmp_path / 'Windows' / 'System32') in path


def test_the_licences_of_qt_are_those_of_the_locked_version():
    import sources

    version = re.search(r'name = "pyside6"\nversion = "(.+)"', (PACKAGING.parent / 'uv.lock').read_text())[1]
    assert lzma.decompress(sources.LICENCES_OF_QT.read_bytes()).startswith(f'Qt {version}\n'.encode())


def test_the_setup_program_knows_that_moodle_dl_runs():
    names = ','.join(packaged_program._NAMES_WHILE_MOODLE_DL_RUNS)

    assert f'AppMutex={names}\n' in (PACKAGING / 'windows' / 'setup.iss').read_text()


@pytest.mark.gui
@pytest.mark.parametrize(
    ('writer', 'name', 'sizes'),
    [
        ('write_icon_for_windows', 'icon.ico', {16, 24, 32, 48, 64, 128, 256}),
        ('write_icon_for_macos', 'icon.icns', {32, 64, 128, 256, 512}),
    ],
)
def test_the_icon_files_hold_all_sizes(tmp_path, writer, name, sizes):
    import icons
    from PySide6.QtGui import QImageReader

    reader = QImageReader(str(getattr(icons, writer)(tmp_path / name)))

    found = set()
    for number in range(reader.imageCount()):
        reader.jumpToImage(number)
        image = reader.read()
        assert not image.isNull(), reader.errorString()
        found.add(image.width())
    assert found == sizes


@pytest.mark.gui
def test_the_system_finds_the_icon_of_the_window():
    "Wayland compares the name of the desktop file, and the task bar of Windows the id of the shortcut."
    from moodle_dl.gui import app_icon

    assert (PACKAGING / 'linux' / f'{app_icon.DESKTOP_FILE_NAME}.desktop').exists()
    assert f'AppUserModelID: "{app_icon._WINDOWS_APP_ID}"' in (PACKAGING / 'windows' / 'setup.iss').read_text()


# Its window program hangs before it gets to its own code.
_MODULES_THAT_HANG = {
    '__init__.py': '',
    'lost_output.py': "def replace_missing_output():\n    print('the last words', flush=True)\n",
    'part_for_videos.py': 'import time\n\ndef use_part_for_videos():\n    time.sleep(600)\n',
}


@pytest.fixture
def window_that_hangs(tmp_path) -> tuple[list[str], dict[str, str]]:
    "Command and environment"
    package = tmp_path / 'modules' / 'moodle_dl'
    package.mkdir(parents=True)
    for name, code in _MODULES_THAT_HANG.items():
        (package / name).write_text(code, encoding='utf-8')
    return [sys.executable, str(PACKAGING / 'start_window.py')], os.environ | {'PYTHONPATH': str(package.parent)}


def test_a_window_that_hangs_says_where(window_that_hangs, tmp_path):
    import double_clicks
    import trial

    double_click = double_clicks._start('first start', *window_that_hangs, tmp_path)
    try:
        wait_until(lambda: 'use_part_for_videos' in double_clicks._read(double_click.stacks))
        description = double_click.describe()
    finally:
        trial.stop(double_click.program)

    assert 'The first start (process' in description
    assert 'still runs' in description
    assert 'the last words' in description
    assert '2 s to ' in description
    assert 'in use_part_for_videos' in description


@pytest.fixture
def started_programs(monkeypatch) -> list[subprocess.Popen]:
    "Those of open_window(), whose looks at the native stacks are quick"
    import double_clicks
    import trial

    programs = []

    def start(*args):
        programs.append(trial.start(*args))
        return programs[-1]

    monkeypatch.setattr(trial, 'LIMIT_SECONDS', LIMIT_SECONDS)
    monkeypatch.setattr(double_clicks, 'start', start)
    monkeypatch.setattr(double_clicks, 'SYSTEM', 'macos')
    monkeypatch.setattr(double_clicks, '_native_stacks', lambda _process: 'waits for the system')
    yield programs
    for program in programs:
        program.kill()
        program.wait()


def test_a_trial_without_an_answer_describes_both_starts(window_that_hangs, started_programs, monkeypatch, capsys):
    import double_clicks
    import trial

    monkeypatch.setattr(trial, 'LIMIT_SECONDS', 0)
    monkeypatch.setattr(double_clicks, '_SECONDS_UNTIL_THE_FIRST_LOOK', -1)

    with pytest.raises(SystemExit, match='It took too long'):
        with double_clicks.open_window(*window_that_hangs):
            pytest.fail('No window has answered')

    assert [program.returncode is None for program in started_programs] == [False, False]
    description = capsys.readouterr().out
    assert 'Statuses before the look at all stacks: [None, None]' in description
    assert 'The first start (process' in description
    assert 'The second start (process' in description
    assert description.count('--- All its stacks after 0 s:\nwaits for the system') == 2
    assert description.count('--- All its stacks at the end:\nwaits for the system') == 2


def test_a_trial_gives_the_program_that_stays_and_stops_it(started_programs, tmp_path):
    import double_clicks

    code = """
import os, sys, threading
try:
    os.close(os.open(sys.argv[1], os.O_CREAT | os.O_EXCL))
except FileExistsError:
    sys.exit(0)
threading.Event().wait()
"""
    command = [sys.executable, '-c', code, str(tmp_path / 'window')]

    with double_clicks.open_window(command, dict(os.environ)) as window:
        assert window.poll() is None
        assert [program.returncode for program in started_programs if program is not window] == [0]

    assert window.returncode is not None


def test_a_trial_whose_programs_fail_describes_both(started_programs, capsys):
    import double_clicks

    command = [sys.executable, '-c', 'raise SystemExit(3)']

    with pytest.raises(SystemExit, match='Not true'):
        with double_clicks.open_window(command, dict(os.environ)):
            pytest.fail('No window has answered')

    description = capsys.readouterr().out
    assert 'The first start (process' in description
    assert 'The second start (process' in description
    assert 'has ended with status 3' in description


def test_a_program_without_stacks_says_whether_it_got_to_python(tmp_path):
    from double_clicks import _DoubleClick

    double_click = _DoubleClick('first start', None, tmp_path / 'output', tmp_path / 'stacks')

    assert double_click._describe_stacks_of_python() == 'none, it did not get to Python'
    double_click.stacks.touch()
    assert double_click._describe_stacks_of_python().startswith('none, it got to Python')


def test_a_program_that_the_window_starts_leaves_its_stacks_alone(window_that_hangs, tmp_path):
    import double_clicks
    import trial

    code = '''
import subprocess, sys
subprocess.run([sys.executable, '-c', 'import os; print("MOODLE_DL_FILE_FOR_STACKS" in os.environ)'], check=True)
raise SystemExit(3)
'''
    (tmp_path / 'modules' / 'moodle_dl' / 'part_for_videos.py').write_text(code, encoding='utf-8')
    double_click = double_clicks._start('first start', *window_that_hangs, tmp_path)
    try:
        double_click.program.wait(LIMIT_SECONDS)
    finally:
        trial.stop(double_click.program)

    assert double_clicks._read(double_click.output).strip() == 'False'


def test_native_stacks_that_take_too_long_keep_what_is_there(monkeypatch):
    import double_clicks

    def take_too_long(command, **_options):
        raise subprocess.TimeoutExpired(command, 60, output=b'the first stacks')

    monkeypatch.setattr(double_clicks.subprocess, 'run', take_too_long)

    assert double_clicks._native_stacks(1).endswith('timed out after 60 seconds\nthe first stacks')


@pytest.mark.parametrize('has_groups', [True, False], ids=['the group refuses', 'no groups, as on Windows'])
def test_a_program_is_stopped_without_its_group(monkeypatch, has_groups):
    import trial

    def refuse(_group, _signal):
        raise PermissionError

    if not has_groups:
        monkeypatch.delattr(os, 'killpg', raising=False)
    elif hasattr(os, 'killpg'):
        monkeypatch.setattr(os, 'killpg', refuse)
    program = trial.start(
        [sys.executable, '-c', 'import threading; threading.Event().wait()'], dict(os.environ), subprocess.DEVNULL
    )
    try:
        trial.stop(program)

        assert program.returncode is not None
    finally:
        program.kill()
        program.wait()


@pytest.mark.skipif(not hasattr(os, 'killpg'), reason='Windows has no groups of processes')
def test_what_a_program_has_started_is_stopped_too():
    import select

    import trial

    # Ends by itself if the test fails.
    child = 'import threading; print("started", flush=True); threading.Event().wait(60)'
    code = f'import subprocess, sys; subprocess.run([sys.executable, "-c", {child!r}])'
    program = trial.start([sys.executable, '-c', code], dict(os.environ), subprocess.PIPE)
    with program.stdout:
        try:
            assert program.stdout.readline() == b'started\n'
        finally:
            trial.stop(program)

        # The pipe ends with the last program that has it.
        assert select.select([program.stdout], [], [], LIMIT_SECONDS)[0]
        assert program.stdout.read() == b''


def test_a_program_that_can_not_be_stopped_holds_up_nobody(monkeypatch, capsys):
    import trial

    class Program:
        pid = 1

        def poll(self):
            return None

        def kill(self):
            pass

        def wait(self, timeout=None):
            assert timeout is not None
            raise subprocess.TimeoutExpired('program', timeout)

    monkeypatch.delattr(os, 'killpg', raising=False)

    trial.stop(Program())

    assert 'can not be stopped' in capsys.readouterr().out


def test_equal_stacks_are_shown_once():
    from double_clicks import summarize_stacks

    waiting, working = 'Thread 1:\n  File "a.py", line 1 in wait\n', 'Thread 1:\n  File "a.py", line 2 in work\n'
    interval = 'Timeout (0:00:02)!\n'

    summary = summarize_stacks(interval + waiting + interval + waiting + interval + working)

    first, second = 'about 2 s to 4 s after it got to Python', 'about 6 s to 6 s after it got to Python'
    assert summary == f'{first}:\n{waiting}{second}:\n{working}'.strip()
