"Background threads of the GUI never crash the program, also when the window that started them is gone."

import asyncio
import gc
import threading

import pytest
from werkzeug import Response

pytest.importorskip('PySide6')

from PySide6.QtCore import QObject  # noqa: E402

from moodle_dl.gui.garbage_collection import MainThreadCollector  # noqa: E402
from moodle_dl.gui.worker_slot import WorkerSlot  # noqa: E402
from moodle_dl.gui.workers import AsyncWorker  # noqa: E402
from tests.conftest import run_cli, write_config  # noqa: E402
from tests.fake_moodle import FakeMoodle  # noqa: E402
from tests.gui.helpers import WAIT_MS, add_course  # noqa: E402

pytestmark = pytest.mark.gui

ISOLATE_QT_SETTINGS = """
from PySide6.QtCore import QSettings, QStandardPaths
import moodle_dl.gui.gui_settings
moodle_dl.gui.gui_settings.QSettings = lambda *_: QSettings({settings_file!r}, QSettings.Format.IniFormat)
QStandardPaths.setTestModeEnabled(True)
"""

CLOSE_WHILE_COURSES_ARE_FETCHED = """
from PySide6.QtCore import QTimer
import moodle_dl.gui
from moodle_dl.gui.main_window import MainWindow
moodle_dl.gui.SECONDS_FOR_WORKERS_AT_EXIT = {seconds_for_workers}
show = MainWindow.show
def show_and_close_soon(window):
    show(window)
    QTimer.singleShot(0, window.config_page._on_fetch_courses)
    QTimer.singleShot(200, window.close)
MainWindow.show = show_and_close_soon
"""

CLOSE_WHILE_A_FILE_IS_DOWNLOADED = """
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog
import moodle_dl.gui
from moodle_dl.gui.main_window import MainWindow
moodle_dl.gui.SECONDS_FOR_WORKERS_AT_EXIT = {seconds_for_workers}
QDialog.exec = lambda dialog: print('MESSAGE BOX', dialog.accessibleName(), flush=True)
show = MainWindow.show
def show_and_close_during_the_download(window):
    show(window)
    page = window.download_page
    timer = QTimer(window)
    def next_step():
        if page.start_btn.isEnabled():
            page.start_btn.click()
        elif page._download_service is not None and page._download_service.status.bytes_downloaded > 0:
            timer.stop()
            window.close()
    timer.timeout.connect(next_step)
    timer.start(50)
MainWindow.show = show_and_close_during_the_download
"""


def run_gui(workdir, prepare: str):
    isolate_settings = ISOLATE_QT_SETTINGS.format(settings_file=str(workdir.parent / 'qt-settings.ini'))
    return run_cli('--path', str(workdir), '--gui', prepare=isolate_settings + prepare)


def test_a_worker_whose_owner_is_gone_runs_to_its_end(qtbot):
    may_end = threading.Event()
    has_ended = threading.Event()

    class Worker(AsyncWorker):
        async def do_work(self):
            may_end.wait(WAIT_MS / 1000)
            has_ended.set()

    Worker().start()
    gc.collect()
    may_end.set()

    qtbot.waitUntil(has_ended.is_set, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: not AsyncWorker._running, timeout=WAIT_MS)


@pytest.mark.parametrize(
    ('answer_after_seconds', 'seconds_for_workers'),
    [(2, 60), (WAIT_MS / 1000, 0)],
    ids=['worker ends in time', 'worker is stopped'],
)
def test_closing_the_window_while_moodle_answers_slowly_is_no_crash(
    fake_moodle, workdir, answer_after_seconds, seconds_for_workers
):
    write_config(workdir, fake_moodle)
    program_has_ended = threading.Event()
    answer = fake_moodle.ws['core_webservice_get_site_info']

    def answer_late(form):
        program_has_ended.wait(answer_after_seconds)
        return answer(form)

    fake_moodle.ws['core_webservice_get_site_info'] = answer_late
    prepare = CLOSE_WHILE_COURSES_ARE_FETCHED.format(seconds_for_workers=seconds_for_workers)

    result = run_gui(workdir, prepare)
    program_has_ended.set()

    assert result.returncode == 0, result.stderr
    assert ('did not end in time' in result.stderr + result.stdout) == (seconds_for_workers == 0)


@pytest.mark.parametrize(
    ('seconds_between_chunks', 'seconds_for_workers'),
    [(0.1, 60), (WAIT_MS / 1000, 0.5)],
    ids=['slow download', 'stalled download'],
)
def test_closing_the_window_during_a_download_leaves_no_broken_file_and_asks_nothing(
    fake_moodle, workdir, monkeypatch, seconds_between_chunks, seconds_for_workers
):
    add_course(fake_moodle)
    write_config(workdir, fake_moodle)
    program_has_ended = threading.Event()

    def answer_in_chunks(_site, _request):
        def chunks():
            for _ in range(300):
                yield b'x' * 70_000
                if program_has_ended.wait(seconds_between_chunks):
                    return

        return Response(chunks(), content_type='application/pdf', headers={'Content-Length': str(300 * 70_000)})

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer_in_chunks)
    prepare = CLOSE_WHILE_A_FILE_IS_DOWNLOADED.format(seconds_for_workers=seconds_for_workers)

    result = run_gui(workdir, prepare)
    program_has_ended.set()

    assert result.returncode == 0, result.stderr
    assert 'MESSAGE BOX' not in result.stdout
    assert ('did not end in time' in result.stderr + result.stdout) == (seconds_for_workers < 1)
    assert [path for path in (workdir / 'Databases').rglob('*') if path.is_file()] == []


def test_garbage_of_a_worker_is_collected_only_in_the_main_thread(qtbot, qapp, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.garbage_collection._MILLISECONDS_BETWEEN_COLLECTIONS', 1)
    collecting_threads = []
    garbage_is_gone = threading.Event()

    def note_the_thread(phase, _info):
        if phase == 'start':
            collecting_threads.append(threading.current_thread())

    class Garbage:
        def __init__(self):
            self.cycle = self

        def __del__(self):
            garbage_is_gone.set()

    class Worker(AsyncWorker):
        async def do_work(self):
            Garbage()
            many_objects = [[number] for number in range(100_000)]
            assert many_objects

    gc.enable()
    collector = MainThreadCollector(qapp)
    gc.callbacks.append(note_the_thread)
    try:
        Worker().start()
        qtbot.waitUntil(garbage_is_gone.is_set, timeout=WAIT_MS)
    finally:
        gc.callbacks.remove(note_the_thread)
        collector.deleteLater()

    assert set(collecting_threads) == {threading.main_thread()}


def test_page_is_told_when_a_worker_ends_without_a_result(qtbot):
    class Worker(AsyncWorker):
        async def do_work(self):
            raise asyncio.CancelledError

    owner, errors = QObject(), []
    slot = WorkerSlot(owner)

    slot.start(Worker(), {'error_occurred': errors.append})

    qtbot.waitUntil(lambda: errors == ['The work was stopped before it was done.'], timeout=WAIT_MS)
