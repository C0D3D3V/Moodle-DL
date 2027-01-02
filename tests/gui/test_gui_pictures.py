"""The script, the list of uploaded pictures and the docs belong together. Nothing here asks for the uploads."""

import ast
import hashlib
import importlib
import inspect
import itertools
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import unittest.mock
from pathlib import Path, PureWindowsPath
from xml.etree import ElementTree

import pytest

pytest.importorskip('PySide6')

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QListWidget, QMainWindow, QPlainTextEdit, QToolButton, QWidget  # noqa: E402

from moodle_dl.gui.theme import LIGHT  # noqa: E402
from tests.waiting import LIMIT_SECONDS  # noqa: E402

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'scripts'
UPLOADS = json.loads((SCRIPTS / 'gui_pictures' / 'uploads.json').read_text(encoding='utf-8'))
PICTURE_TYPES = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}


def test_script_makes_exactly_the_uploaded_pictures_and_leaves_nothing_else(tmp_path):
    out, temporary_files = tmp_path / 'out', tmp_path / 'tmp'
    temporary_files.mkdir()
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / 'make_gui_pictures.py'), '--draft', '--out', str(out)],
        env={**os.environ, 'TMPDIR': str(temporary_files)},
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert {path.name for path in out.iterdir()} == set(UPLOADS)
    assert not [path.name for path in out.iterdir() if QImage(str(path)).isNull()]
    # On Windows, a file can still be open when the folder is removed.
    assert sys.platform == 'win32' or list(temporary_files.iterdir()) == []


COLLECT_GARBAGE_WHILE_THE_STYLE_CHANGES = """
import gc
import sys
from pathlib import Path

sys.path[:0] = sys.argv[1:3]
from make_gui_pictures import leave_the_profile_of_the_user

home = Path(sys.argv[3])
leave_the_profile_of_the_user(home)
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QWidget

from gui_pictures.first_use import _demo
from moodle_dl.gui.theme import DARK, install_theme


class Collector(QWidget):
    has_collected = False

    def changeEvent(self, event):
        if event.type() == QEvent.Type.StyleChange:
            gc.collect()
            Collector.has_collected = True
        super().changeEvent(event)


gc.disable()
with _demo(home, 'en', 1, any_font=True) as (app, _folder, first_use_with):
    theme = install_theme(app)
    first_use = first_use_with(None)
    with first_use._double_click():
        app.processEvents()
    # Qt goes through the widgets in no fixed order, so that one of many comes before those of the window.
    collectors = [Collector() for _ in range(50)]
    for collector in collectors:
        collector.ensurePolished()
    Collector.has_collected = False
    theme.use(DARK)
    assert Collector.has_collected
"""


def test_a_closed_window_of_the_double_click_does_not_wait_for_the_garbage_collector(tmp_path):
    result = subprocess.run(
        [sys.executable, '-c', COLLECT_GARBAGE_WHILE_THE_STYLE_CHANGES, str(ROOT), str(SCRIPTS), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_script_names_the_pictures_that_differ_from_the_uploaded_ones(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from make_gui_pictures import compare_with_uploads

    pictures = [tmp_path / f'{name}.png' for name in ('same', 'changed', 'new')]
    for path in pictures:
        path.write_bytes(path.name.encode())
    uploads = {
        'same.png': {'sha256': hashlib.sha256(b'same.png').hexdigest()},
        'changed.png': {'sha256': hashlib.sha256(b'before').hexdigest()},
        'gone.png': {'sha256': ''},
    }

    lines = compare_with_uploads(pictures, uploads)

    assert [line.partition(',')[0] for line in lines] == [
        'changed.png: changed',
        'new.png: new',
        'gone.png: not made any more',
    ]


def test_docs_use_exactly_the_uploaded_addresses_with_an_alternative_text():
    texts = [(ROOT / name).read_text(encoding='utf-8') for name in ('README.md', 'docs/user/gui.md')]
    docs = '\n'.join(texts)
    images = re.findall(r'<img [^>]*>', docs)

    addresses = re.findall(r'https://github\.com/user-attachments/[^"\s)]+', docs)

    assert set(addresses) == {upload['url'] for upload in UPLOADS.values()}
    assert [image for image in images if not re.search(r' alt="[^"]{40,}"', image)] == []


def test_no_picture_lies_in_the_docs_folder():
    assert [path.name for path in (ROOT / 'docs').rglob('*') if path.suffix.lower() in PICTURE_TYPES] == []


@pytest.fixture
def make_page_pictures(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import make_page_pictures

    return make_page_pictures


@pytest.fixture
def all_states(make_page_pictures) -> set[str]:
    from gui_pictures.states import all_states

    return all_states()


def names_in_the_way_through_the_program() -> tuple[set[str], set[str]]:
    "@return: Every text in the code, and the names that are given to the camera directly."
    files = [SCRIPTS / 'gui_pictures' / name for name in ('first_use.py', 'mails.py')]
    tree = ast.parse('\n'.join(path.read_text(encoding='utf-8') for path in files))
    is_text = lambda node: isinstance(node, ast.Constant) and isinstance(node.value, str)  # noqa: E731
    given = {
        argument.value
        for call in ast.walk(tree)
        if isinstance(call, ast.Call) and getattr(call.func, 'attr', '') in ('take', 'take_dialog', 'wants')
        for argument in call.args
        if is_text(argument)
    }
    return {node.value for node in ast.walk(tree) if is_text(node)}, given


def test_the_list_has_every_state_of_the_way_through_the_program(all_states):
    "Read from the code, because the whole way takes minutes. The camera refuses other names that are not in the list."
    all_texts, given_to_the_camera = names_in_the_way_through_the_program()

    assert len(given_to_the_camera) > 30
    assert given_to_the_camera - all_states == set()
    assert all_states - all_texts == set()


def calls_by_name(path: Path) -> list[ast.Call]:
    "Those whose arguments can be counted"
    return [
        call
        for call in ast.walk(ast.parse(path.read_text(encoding='utf-8')))
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and not any(isinstance(argument, ast.Starred) for argument in call.args)
        and all(keyword.arg is not None for keyword in call.keywords)
    ]


@pytest.mark.parametrize('name', ['first_use', 'mails'])
def test_the_way_calls_the_program_with_the_arguments_that_it_needs(make_page_pictures, name):
    "Nobody runs the whole way in the gate, so a new field without a value in the scripts would be found much later."
    module = importlib.import_module(f'gui_pictures.{name}')
    checked, wrong = 0, []
    for call in calls_by_name(SCRIPTS / 'gui_pictures' / f'{name}.py'):
        called = getattr(module, call.func.id, None)
        if not getattr(called, '__module__', '').startswith('moodle_dl'):
            continue
        try:
            inspect.signature(called).bind(*call.args, **{keyword.arg: None for keyword in call.keywords})
            checked += 1
        except TypeError as error:
            wrong.append(f'{name}.py, line {call.lineno}: {call.func.id}(): {error}')

    assert wrong == []
    assert checked > 5


def run_page_pictures(*names: str) -> subprocess.CompletedProcess:
    command = [sys.executable, str(SCRIPTS / 'make_page_pictures.py'), *names]
    return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)


def test_an_unknown_page_is_refused_with_a_list_of_the_pages_and_states():
    result = run_page_pictures('download', 'downlaod')

    assert result.returncode == 1
    assert 'Unknown: downlaod\n' in result.stderr
    assert re.search(r'^  notifications: .*notifications-email', result.stderr, re.MULTILINE)


def test_without_a_page_all_pages_and_states_are_listed():
    result = run_page_pictures()

    assert result.returncode == 0
    assert '\ndownload\n    found-files: ' in result.stdout


def test_a_page_stands_for_its_states_and_a_state_for_itself(make_page_pictures):
    states = make_page_pictures.states_of(['focus', 'no-new-files'])

    assert states == {'focus-button', 'focus-list', 'focus-dialog', 'no-new-files'}


def write_files(folder: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content, encoding='utf-8')


def texts_in(folder: Path) -> dict[str, str]:
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding='utf-8')
        for path in folder.rglob('*')
        if path.is_file() and path.name != 'pictures.json'
    }


@pytest.fixture
def replace_pictures(make_page_pictures, tmp_path):
    "Puts these files into the folder `out`, as if the script had just made them."
    number_of_runs = itertools.count()

    def replace(files: dict[str, str]) -> list[str]:
        made = tmp_path / f'made-{next(number_of_runs)}'
        write_files(made, files)
        return make_page_pictures.replace_pictures(made, tmp_path / 'out')

    return replace


def test_new_pictures_replace_the_old_ones_and_the_changed_states_are_named(replace_pictures, tmp_path):
    replace_pictures({'en/courses/wide-light.png': 'same', 'en/settings/wide-light.png': 'old'})
    replace_pictures({'en/login/wide-light.png': 'stays'})

    changed = replace_pictures(
        {
            'en/courses/wide-light.png': 'same',
            'en/settings/wide-light.png': 'new',
            'de/settings/wide-light.png': 'first',
        }
    )

    assert changed == ['de/settings', 'en/settings']
    assert texts_in(tmp_path / 'out') == {
        'en/courses/wide-light.png': 'same',
        'en/settings/wide-light.png': 'new',
        'de/settings/wide-light.png': 'first',
        'en/login/wide-light.png': 'stays',
    }


def test_pictures_go_if_their_state_has_them_no_more_or_was_renamed(replace_pictures, tmp_path):
    replace_pictures(
        {
            'en/settings/wide-light.png': 'page',
            'en/old-name/wide-light.png': 'renamed',
            'en/login/wide-light.png': 'stays',
        }
    )
    of_the_user = {'en/settings/wide-dark.png': 'mine', 'en/old-name/wide-dark.png': 'mine'}
    write_files(tmp_path / 'out', of_the_user)

    changed = replace_pictures({'en/settings/dialog-light.png': 'dialog'})

    assert changed == ['en/settings']
    assert texts_in(tmp_path / 'out') == {
        'en/settings/dialog-light.png': 'dialog',
        'en/login/wide-light.png': 'stays',
        **of_the_user,
    }


def test_pictures_are_never_written_into_a_folder_of_somebody_else(replace_pictures, tmp_path):
    of_the_user = {'en/settings/wide-dark.png': 'mine'}
    write_files(tmp_path / 'out', of_the_user)

    with pytest.raises(SystemExit, match='did not make'):
        replace_pictures({'en/settings/wide-light.png': 'new'})

    assert texts_in(tmp_path / 'out') == of_the_user


@pytest.mark.parametrize('name', ['en/settings/wide-light.png', 'en/settings/wide-dark.png'], ids=['changed', 'added'])
def test_a_picture_that_somebody_else_put_in_the_way_stays(replace_pictures, tmp_path, name):
    replace_pictures({'en/settings/wide-light.png': 'old'})
    write_files(tmp_path / 'out', {name: 'mine'})
    before = texts_in(tmp_path / 'out')

    with pytest.raises(SystemExit, match=name):
        replace_pictures({'en/settings/wide-light.png': 'new', 'en/settings/wide-dark.png': 'new'})

    assert texts_in(tmp_path / 'out') == before


@pytest.mark.parametrize(
    'content',
    ['{"title": "my album", "pictures": ["a", "b"]}', '{"title": "my album"}'],
)
def test_a_list_of_somebody_else_with_the_same_name_stays(replace_pictures, tmp_path, content):
    write_files(tmp_path / 'out', {'pictures.json': content})

    with pytest.raises(SystemExit, match='did not make'):
        replace_pictures({'en/settings/wide-light.png': 'new'})

    assert (tmp_path / 'out' / 'pictures.json').read_text(encoding='utf-8') == content


@pytest.mark.parametrize('is_absolute', [True, False], ids=['absolute', 'dots'])
def test_a_list_can_not_name_a_file_outside_of_the_folder(replace_pictures, tmp_path, is_absolute):
    victim = tmp_path / 'other' / 'victim.txt'
    write_files(tmp_path, {'other/victim.txt': 'mine'})
    name = victim.as_posix() if is_absolute else '../other/victim.txt'
    write_files(tmp_path / 'out', {'pictures.json': json.dumps({name: ''})})

    with pytest.raises(SystemExit, match=re.escape(name)):
        replace_pictures({'en/settings/wide-light.png': 'new'})

    assert victim.read_text(encoding='utf-8') == 'mine'


@pytest.mark.parametrize('has_older_run', [True, False], ids=['later run', 'first run'])
def test_the_next_run_goes_on_after_an_interruption_while_the_list_is_saved(
    replace_pictures, tmp_path, monkeypatch, has_older_run
):
    if has_older_run:
        replace_pictures({'en/settings/wide-light.png': 'old'})
    write_text = Path.write_text

    def write_half(path: Path, text: str, **how) -> None:
        if path.parent != tmp_path / 'out':
            write_text(path, text, **how)
            return
        write_text(path, text[: len(text) // 2], **how)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'write_text', write_half)
        with pytest.raises(KeyboardInterrupt):
            replace_pictures({'en/settings/wide-light.png': 'new'})

    replace_pictures({'en/settings/wide-light.png': 'new'})

    assert texts_in(tmp_path / 'out') == {'en/settings/wide-light.png': 'new'}


@pytest.mark.parametrize('name', ['en/settings/wide-dark.png', 'en/settings/wide-light.png'], ids=['missing', 'old'])
def test_a_picture_is_protected_again_after_the_run_that_follows_an_interruption(
    replace_pictures, tmp_path, monkeypatch, name
):
    both = ['en/settings/wide-dark.png', 'en/settings/wide-light.png']
    replace_pictures(dict.fromkeys(both, 'old'))
    with monkeypatch.context() as patch:
        # The first picture is already removed then.
        patch.setattr(shutil, 'copyfile', lambda *_: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            replace_pictures(dict.fromkeys(both, 'new'))
    replace_pictures({'en/login/wide-light.png': 'other page'})
    write_files(tmp_path / 'out', {name: 'mine'})

    with pytest.raises(SystemExit, match=name):
        replace_pictures(dict.fromkeys(both, 'new'))

    assert texts_in(tmp_path / 'out')[name] == 'mine'


def test_a_file_in_place_of_a_folder_stops_the_script_before_it_removes_anything(replace_pictures, tmp_path):
    replace_pictures({'en/old-name/wide-light.png': 'renamed'})
    write_files(tmp_path / 'out', {'en/settings': 'mine'})

    with pytest.raises(SystemExit, match='en/settings/wide-light.png'):
        replace_pictures({'en/settings/wide-light.png': 'new'})

    assert texts_in(tmp_path / 'out') == {'en/old-name/wide-light.png': 'renamed', 'en/settings': 'mine'}


@pytest.mark.parametrize('script', ['make_design_guide.py', 'make_page_pictures.py'])
@pytest.mark.parametrize('spelling', ['ui-shots/design', 'ui-shots/pages/../design', 'UI-Shots/Design', 'link'])
def test_the_last_book_of_the_old_kind_is_never_a_target(tmp_path, script, spelling):
    book = tmp_path / 'ui-shots' / 'design'
    (tmp_path / 'ui-shots' / 'pages').mkdir(parents=True)
    write_files(book, {'index.html': 'book'})
    if spelling == 'link':
        make_link(tmp_path / 'link', book)
    names = ['focus'] if script == 'make_page_pictures.py' else []
    command = [sys.executable, str(SCRIPTS / script), *names, '--out', str(tmp_path / spelling)]

    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)

    assert result.returncode == 2
    assert 'holds the last book of the old kind, which is kept' in ' '.join(result.stderr.split())
    assert texts_in(book) == {'index.html': 'book'}


def make_link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip('This user of Windows can not make links')


def test_nothing_is_written_or_removed_in_a_folder_behind_a_link(replace_pictures, tmp_path):
    replace_pictures({'en/settings/wide-light.png': 'old'})
    other_folder = tmp_path / 'other'
    (tmp_path / 'out' / 'en' / 'settings').rename(other_folder)
    make_link(tmp_path / 'out' / 'en' / 'settings', other_folder)

    with pytest.raises(SystemExit, match='en/settings/wide-light.png'):
        replace_pictures({'en/settings/dialog-light.png': 'new'})

    assert texts_in(other_folder) == {'wide-light.png': 'old'}


def test_a_link_in_place_of_a_picture_is_replaced_and_not_followed(replace_pictures, tmp_path):
    replace_pictures({'en/settings/wide-light.png': 'old'})
    photo, picture = tmp_path / 'photo.png', tmp_path / 'out' / 'en' / 'settings' / 'wide-light.png'
    photo.write_text('photo', encoding='utf-8')
    picture.unlink()
    make_link(picture, photo)

    replace_pictures({'en/settings/wide-light.png': 'new'})

    assert not picture.is_symlink()
    assert (picture.read_text(encoding='utf-8'), photo.read_text(encoding='utf-8')) == ('new', 'photo')


START_OF_A_WAY = """
import sys

sys.path.insert(0, {scripts!r})
import make_page_pictures


def tell_what_is_loaded():
    print('PySide6.QtWidgets' in sys.modules)
    raise SystemExit


make_page_pictures.end_together_with_the_parent = tell_what_is_loaded
sys.argv = ['make_page_pictures.py', 'focus', '--way', 'en', 'light', {home!r}]
make_page_pictures.main()
"""


def test_a_way_reads_from_standard_input_only_after_qt_is_loaded(tmp_path):
    "On Windows it can hang otherwise, which no other test would notice."
    code = START_OF_A_WAY.format(scripts=str(SCRIPTS), home=str(tmp_path))

    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60, check=False)

    assert result.stdout == 'True\n', result.stderr


# Takes the place of a way through the program. Its connection ends when it ends.
WAY_THAT_TAKES_LONG = """
import socket
import sys
import time

sys.path.insert(0, {scripts!r})
import make_page_pictures

make_page_pictures.end_together_with_the_parent()
connection = socket.create_connection(('127.0.0.1', {port}))
time.sleep(60)
"""
TAKE_PICTURES = """
import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, {scripts!r})
import make_page_pictures

# Background jobs ignore the first one and nohup the second one, and children inherit that.
signal.signal(signal.SIGINT, signal.default_int_handler)
if hasattr(signal, 'SIGHUP'):
    signal.signal(signal.SIGHUP, signal.SIG_DFL)
make_page_pictures.clean_up_when_stopped()
os.cpu_count = lambda: 2
make_page_pictures.__file__ = {way!r}
make_page_pictures.take_pictures({{'courses'}}, Path({out!r}), any_font=True)
"""


@pytest.mark.parametrize('stop', ['SIGINT', 'SIGTERM', 'SIGHUP', 'kill'])
def test_no_way_through_the_program_outlives_the_script_or_starts_after_it(tmp_path, stop):
    if stop != 'kill' and sys.platform == 'win32':
        pytest.skip('Windows can not send these signals to one process')
    way, temporary_files = tmp_path / 'way.py', tmp_path / 'tmp'
    temporary_files.mkdir()
    with socket.create_server(('127.0.0.1', 0)) as server:
        server.settimeout(LIMIT_SECONDS)
        way.write_text(WAY_THAT_TAKES_LONG.format(scripts=str(SCRIPTS), port=server.getsockname()[1]), encoding='utf-8')
        code = TAKE_PICTURES.format(scripts=str(SCRIPTS), way=str(way), out=str(tmp_path / 'out'))
        script = subprocess.Popen(
            [sys.executable, '-c', code],
            stderr=subprocess.DEVNULL,
            env={**os.environ, 'TMPDIR': str(temporary_files)},
        )
        try:
            ways = [server.accept()[0] for _ in range(2)]
        finally:
            script.kill() if stop == 'kill' else script.send_signal(getattr(signal, stop))
            script.wait(LIMIT_SECONDS)

        for connection in ways:
            with connection:
                # Less than the way sleeps
                connection.settimeout(LIMIT_SECONDS / 2)
                assert is_ended(connection)
        server.setblocking(False)
        with pytest.raises(BlockingIOError):
            server.accept()
    assert stop == 'kill' or list(temporary_files.iterdir()) == []


def is_ended(connection: socket.socket) -> bool:
    try:
        return connection.recv(1) == b''
    except ConnectionResetError:
        return True


def test_a_way_that_fails_is_named_and_stops_the_others(make_page_pictures, tmp_path, monkeypatch):
    way = tmp_path / 'way.py'
    way.write_text(
        'import sys, time\nif "dark" in sys.argv: sys.exit("no such button")\ntime.sleep(60)\n', encoding='utf-8'
    )
    monkeypatch.setattr(make_page_pictures, '__file__', str(way))
    monkeypatch.setattr(make_page_pictures.os, 'cpu_count', lambda: 3)
    stopped = []
    stop = make_page_pictures._Way.stop
    monkeypatch.setattr(make_page_pictures._Way, 'stop', lambda way: (stop(way), stopped.append(way._process.poll())))

    with pytest.raises(SystemExit, match='"en" with the look "dark" failed:\nno such button'):
        make_page_pictures.take_pictures({'courses'}, tmp_path / 'out', any_font=True)

    assert len(stopped) == 3
    assert None not in stopped


def test_only_the_chosen_states_get_pictures_in_every_size(qapp, theme, qtbot, make_page_pictures, tmp_path):
    from gui_pictures.camera import PageCamera

    window = QMainWindow()
    qtbot.addWidget(window)
    window.show()
    # The camera takes the place of the hook for errors.
    with unittest.mock.patch.object(sys, 'excepthook'):
        camera = PageCamera(
            qapp,
            theme,
            tmp_path / 'out',
            tmp_path / 'home',
            name_of_theme='light',
            sizes={'wide': (400, 300), 'small': (300, 200)},
            name_of_dialogs='dialog',
            states={'courses', 'settings'},
        )
        for state in ('courses', 'scan-failed', 'settings'):
            camera.take(window, state)

    pictures = {path.relative_to(tmp_path / 'out').with_suffix('').as_posix(): path for path in camera.pictures}
    assert len(camera.pictures) == len(pictures) == 4
    for state in ('courses', 'settings'):
        for size, width in (('wide', 400), ('small', 300)):
            picture = QImage(str(pictures[f'{state}/{size}-light']))
            assert picture.width() == round(width * window.devicePixelRatioF())


@pytest.fixture
def camera(qapp, theme, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from gui_pictures.camera import GuideCamera

    # It takes the place of the hook for errors.
    monkeypatch.setattr(sys, 'excepthook', sys.excepthook)
    return GuideCamera(qapp, theme, tmp_path, tmp_path / 'home', all_dark=False)


def test_camera_refuses_a_state_that_is_not_in_the_list(camera, qtbot):
    page = QLabel('text')
    qtbot.addWidget(page)

    with pytest.raises(ValueError, match='new-state'):
        camera.take(page, 'new-state')


def test_camera_waits_until_the_button_that_clears_a_field_can_be_seen(camera, qtbot):
    page = QWidget()
    field = QLineEdit(page)
    field.setClearButtonEnabled(True)
    qtbot.addWidget(page)
    page.show()
    (button,) = field.findChildren(QToolButton)
    assert button.property('opacity') == 0

    field.setText('text')
    camera.take(page, 'settings')
    opacity_with_text = button.property('opacity')
    field.clear()
    camera.take(page, 'settings')

    assert (opacity_with_text, button.property('opacity')) == (1, 0)


@pytest.mark.parametrize('kind', ['list', 'label'])
def test_the_temporary_folder_is_found_in_every_spelling_and_every_list(camera, qtbot, tmp_path, kind):
    page = QWidget()
    text = f'C:\\\\Temp\\\\{tmp_path.name}\\\\other'
    if kind == 'list':
        QListWidget(page).addItem(text)
    else:
        QLabel(text, page)
    qtbot.addWidget(page)

    with pytest.raises(ValueError, match='would show'):
        camera.take(page, 'settings')


def test_a_path_of_windows_is_replaced_in_every_spelling(camera, monkeypatch):
    folder = PureWindowsPath('C:/Users/Real Name/Temp/moodle-dl-x7/Moodle')
    monkeypatch.setattr(camera, '_real_folder', folder)

    assert camera._shown_path(repr(str(folder / 'config.json'))) == "'/home/robin/Moodle/config.json'"
    assert camera._shown_path(str(folder / 'a.pdf')) == '/home/robin/Moodle/a.pdf'
    assert camera._shown_path(folder.as_posix()) == '/home/robin/Moodle'


@pytest.mark.parametrize('kind', [QLabel, QLineEdit, QPlainTextEdit])
def test_no_picture_shows_the_real_folder(camera, qtbot, tmp_path, kind):
    page = QWidget()
    path = str(tmp_path / 'home' / 'config.json')
    widget = kind(path, page)
    qtbot.addWidget(page)

    if kind is QLabel:
        with pytest.raises(ValueError, match='would show'):
            camera.take(page, 'settings')
    else:
        camera.take(page, 'settings')
        shown = widget.text() if kind is QLineEdit else widget.toPlainText()
        assert shown == '/home/robin/Moodle/config.json'


@pytest.fixture
def make_design_guide(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import make_design_guide

    return make_design_guide


@pytest.fixture
def made(tmp_path) -> Path:
    folder = tmp_path / 'made'
    (folder / 'pictures').mkdir(parents=True)
    for name in ('index.html', 'pictures/a.webp', 'pictures/b.webp'):
        (folder / name).write_text(name, encoding='utf-8')
    return folder


def test_the_page_of_the_guide_takes_only_its_own_files_away(make_design_guide, made, tmp_path, capsys):
    out = tmp_path / 'out'
    make_design_guide.replace_page(made, out)
    (out / 'pictures' / 'of-the-user.png').write_text('mine', encoding='utf-8')
    (made / 'pictures' / 'a.webp').unlink()
    (made / 'pictures' / 'b.webp').write_text('new', encoding='utf-8')
    capsys.readouterr()

    make_design_guide.replace_page(made, out)

    assert sorted(path.name for path in (out / 'pictures').iterdir()) == ['b.webp', 'of-the-user.png']
    printed = capsys.readouterr().out
    assert 'Changed: pictures/b.webp\n' in printed
    assert printed.endswith('take them away: pictures/a.webp\n')


def test_after_an_interruption_the_files_that_are_missing_count_as_changed(
    make_design_guide, made, tmp_path, monkeypatch, capsys
):
    out = tmp_path / 'out'
    make_design_guide.replace_page(made, out)
    (made / 'pictures' / 'b.webp').write_text('new', encoding='utf-8')
    (made / 'pictures' / 'c.webp').write_text('c', encoding='utf-8')
    with monkeypatch.context() as patch:
        patch.setattr(shutil, 'copyfile', lambda *_: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            make_design_guide.replace_page(made, out)
    capsys.readouterr()

    make_design_guide.replace_page(made, out)

    assert 'Changed: pictures/b.webp, pictures/c.webp\n' in capsys.readouterr().out


def test_the_page_of_the_guide_does_not_guess_what_a_damaged_list_of_files_contained(make_design_guide, made, tmp_path):
    (tmp_path / 'files.json').write_text('{"index.html": "a', encoding='utf-8')

    with pytest.raises(SystemExit, match='can not be read'):
        make_design_guide.replace_page(made, tmp_path)


@pytest.mark.parametrize('manifest', [None, '["a"]', '{"other.js": ""}'])
def test_the_page_of_the_guide_is_never_written_into_a_folder_of_somebody_else(
    make_design_guide, made, tmp_path, manifest
):
    out = tmp_path / 'home'
    (out / 'pictures').mkdir(parents=True)
    (out / 'pictures' / 'holiday.png').write_text('mine', encoding='utf-8')
    if manifest:
        (out / 'files.json').write_text(manifest, encoding='utf-8')
    before = sorted(out.rglob('*'))

    with pytest.raises(SystemExit, match='did not make'):
        make_design_guide.replace_page(made, out)

    assert sorted(out.rglob('*')) == before


def test_the_page_has_the_whole_guide_and_its_pictures(qapp, make_design_guide, tmp_path):
    from gui_pictures.states import pages_with_states

    usual, states = make_design_guide.USUAL_STATES, pages_with_states()
    pages_of_the_guide = re.findall(r'^### .+ \(`(.+)`\)$', make_design_guide.GUIDE.read_text(encoding='utf-8'), re.M)
    assert sorted(usual) == sorted(pages_of_the_guide)
    assert [page for page, state in usual.items() if state not in states[page]] == []
    pictures, out = tmp_path / 'pictures', tmp_path / 'out'
    for state in (*usual.values(), 'components'):
        (pictures / state).mkdir(parents=True)
        for theme in ('light', 'dark'):
            image = QImage(40, 20, QImage.Format.Format_RGB32)
            image.fill(0)
            size = 'dialog' if state in ('components', usual['dialogs']) else 'wide'
            assert image.save(str(pictures / state / f'{size}-{theme}.png'))

    make_design_guide.write_page(make_design_guide.GUIDE.read_text(encoding='utf-8'), pictures, out)

    page = (out / 'index.html').read_text(encoding='utf-8')
    shown = re.findall(r'src="([^"]+)"', page)
    assert sorted(shown) == sorted(path.name for path in out.glob('*.webp'))
    assert len(shown) == 2 * (len(usual) + 1)
    assert set(re.findall(r'href="#([^"]+)"', page)) <= set(re.findall(r'id="([^"]+)"', page))
    assert not re.search(r'\{\{\w+\}\}', page)
    assert not re.search(r'<link|<script|@import|url\(|src="(?:\w+:)?//', page)
    assert f'alt="{states["download"][usual["download"]]}, dark"' in page
    assert f'--accent: light-dark({LIGHT.accent},' in page
    assert '<td>Moodle scannen / Erneut scannen</td>' in page


def test_no_html_of_the_guide_gets_into_its_page(make_design_guide):
    page = make_design_guide._guide_as_html('Text <script>alert(1)</script> and [a link](user/gui.md).', {})

    assert '<script>' not in page
    assert 'href="https://github.com/C0D3D3V/Moodle-DL/blob/main/docs/user/gui.md"' in page


def test_the_mails_are_shown_as_in_a_light_and_a_dark_program(make_page_pictures, tmp_path):
    result = run_page_pictures('mail-news', '--draft', '--out', str(tmp_path / 'out'))

    assert result.returncode == 0, result.stderr
    folder = tmp_path / 'out' / 'de' / 'mail-news'
    dark, light = ((folder / f'mail-{theme}.html').read_text(encoding='utf-8') for theme in ('dark', 'light'))
    assert '@media all{' in dark.replace(' {', '{')
    assert '@media not all{' in light.replace(' {', '{')
    assert 'src="ribbon.png"' in dark
    assert (folder / 'ribbon.png').is_file()
    assert sorted(path.name for path in (tmp_path / 'out' / 'en').iterdir()) == ['mail-news']


@pytest.mark.parametrize('font', ['normal_font', 'large_font'])
@pytest.mark.parametrize('language', ['english', 'german'])
def test_the_sample_of_the_components_shows_the_whole_question(qtbot, monkeypatch, request, language, font):
    if language == 'german':
        request.getfixturevalue('german')
    request.getfixturevalue('large_font' if font == 'large_font' else 'theme')
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from gui_pictures.components import sample_of_components

    sample = sample_of_components()
    qtbot.addWidget(sample)

    question = sample.findChild(QDialog)
    assert question.scroll.verticalScrollBar().maximum() == 0
    assert question.scroll.geometry().bottom() < question.buttons.geometry().top()
    assert question.buttons.geometry().bottom() < question.height()


def test_mails_are_made_only_once_for_each_language(make_page_pictures, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(make_page_pictures, 'take_pictures', lambda _states, _folder, _font, ways: asked.append(ways))
    monkeypatch.setattr(make_page_pictures, 'clean_up_when_stopped', lambda: None)

    for name in ('mail-news', 'components'):
        monkeypatch.setattr(sys, 'argv', ['make_page_pictures.py', name, '--out', str(tmp_path / 'out')])
        make_page_pictures.main()

    assert asked == [[('en', 'light'), ('de', 'light')], make_page_pictures.ALL_WAYS]


def test_the_sample_of_the_components_has_the_words_of_the_program():
    "A text that the catalog does not have in this context would stay English in the German picture."
    contexts = ElementTree.parse(ROOT / 'moodle_dl' / 'gui' / 'i18n' / 'moodledl_de.ts').iter('context')
    catalog = {(context.findtext('name'), text.text) for context in contexts for text in context.iter('source')}
    tree = ast.parse((SCRIPTS / 'gui_pictures' / 'components.py').read_text(encoding='utf-8'))
    calls = [
        node for node in ast.walk(tree) if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == '_translate'
    ]
    texts = {tuple(argument.value for argument in call.args if isinstance(argument, ast.Constant)) for call in calls}

    assert len(texts) > 15
    assert {text for text in texts if len(text) == 2} - catalog == set()
