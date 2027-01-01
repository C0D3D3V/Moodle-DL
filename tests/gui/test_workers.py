"Background threads of the GUI never crash the program, also when the window that started them is gone."

import asyncio
import gc
import threading
import weakref

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Response

pytest.importorskip('PySide6')

import shiboken6  # noqa: E402
from PySide6.QtCore import QObject, Qt  # noqa: E402

from moodle_dl.gui.worker_slot import WorkerSlot  # noqa: E402
from moodle_dl.gui.workers import AsyncWorker  # noqa: E402
from tests.conftest import run_cli, write_config  # noqa: E402
from tests.fake_moodle import FakeMoodle, resource_module, section  # noqa: E402
from tests.gui.helpers import WAIT_MS, add_course  # noqa: E402
from tests.gui.isolation import with_an_own_profile  # noqa: E402
from tests.waiting import LIMIT_SECONDS, wait_until  # noqa: E402

pytestmark = pytest.mark.gui


CLOSE_WHILE_COURSES_ARE_FETCHED = """
from pathlib import Path
from PySide6.QtCore import QTimer
import moodle_dl.gui
from moodle_dl.gui.main_window import MainWindow
moodle_dl.gui.SECONDS_FOR_WORKERS_AT_EXIT = {seconds_for_workers}
show = MainWindow.show
def show_and_close_while_moodle_works(window):
    show(window)
    QTimer.singleShot(0, window.config_page._on_fetch_courses)
    timer = QTimer(window)
    def close_as_soon_as_moodle_is_asked():
        if window.config_page._workers.is_running and Path({is_asked!r}).exists():
            timer.stop()
            window.close()
            Path({is_closed!r}).touch()
    timer.timeout.connect(close_as_soon_as_moodle_is_asked)
    timer.start(20)
MainWindow.show = show_and_close_while_moodle_works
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


CLOSE_WHILE_YT_DLP_HANGS = """
import threading
from PySide6.QtCore import QTimer
import moodle_dl.gui
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL
from moodle_dl.gui.main_window import MainWindow
moodle_dl.gui.SECONDS_FOR_WORKERS_AT_EXIT = 0
hangs = threading.Event()
GuardedYoutubeDL.download = lambda *_: (hangs.set(), threading.Event().wait())
show = MainWindow.show
def show_and_close_when_it_hangs(window):
    show(window)
    timer = QTimer(window)
    def next_step():
        if window.download_page.start_btn.isEnabled():
            window.download_page.start_btn.click()
        elif hangs.is_set():
            timer.stop()
            window.close()
    timer.timeout.connect(next_step)
    timer.start(50)
MainWindow.show = show_and_close_when_it_hangs
"""


def run_gui(workdir, prepare: str):
    return run_cli('--path', str(workdir), '--gui', '--verbose', prepare=with_an_own_profile(workdir.parent) + prepare)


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


def test_only_the_window_thread_deletes_a_worker_that_an_exception_still_holds(qtbot):
    class Worker(AsyncWorker):
        async def do_work(self):
            try:
                raise ValueError
            except ValueError as error:
                # Its traceback has this frame, so only the garbage collector ends the circle.
                self.error = error

    worker = Worker()
    of_the_worker = weakref.ref(worker)
    is_there_before_the_window_deletes_it = []

    def collect_in_another_thread():
        collector = threading.Thread(target=gc.collect)
        collector.start()
        collector.join()
        is_there_before_the_window_deletes_it.append(of_the_worker() is not None)

    worker.finished.connect(collect_in_another_thread, Qt.ConnectionType.QueuedConnection)
    worker.start()
    del worker

    qtbot.waitUntil(lambda: bool(is_there_before_the_window_deletes_it), timeout=WAIT_MS)

    assert is_there_before_the_window_deletes_it == [True]
    qtbot.waitUntil(lambda: is_gone(of_the_worker), timeout=WAIT_MS)


def is_gone(reference: weakref.ref) -> bool:
    gc.collect()
    return reference() is None


def test_a_worker_of_a_closed_window_does_not_stay(qtbot):
    class Worker(AsyncWorker):
        async def do_work(self):
            pass

    worker = Worker()
    of_the_worker = weakref.ref(worker)
    worker.start()
    AsyncWorker.silence_running()
    assert AsyncWorker.wait_for_running(WAIT_MS / 1000)
    del worker

    qtbot.waitUntil(lambda: is_gone(of_the_worker), timeout=WAIT_MS)


@pytest.mark.parametrize(
    ('answers', 'seconds_for_workers'),
    [(True, 60), (False, 0)],
    ids=['worker ends in time', 'worker is stopped'],
)
def test_closing_the_window_while_moodle_answers_slowly_is_no_crash(
    fake_moodle, workdir, tmp_path, answers, seconds_for_workers
):
    write_config(workdir, fake_moodle)
    is_asked, is_closed = tmp_path / 'is asked', tmp_path / 'is closed'
    program_has_ended = threading.Event()
    answer = fake_moodle.ws['core_webservice_get_site_info']

    requests = []

    def answer_late(form):
        requests.append(form)
        # The scan at the start asks too, and it can be the first one.
        if len(requests) == 2:
            is_asked.touch()
        if answers:
            wait_until(is_closed.exists)
        else:
            program_has_ended.wait(LIMIT_SECONDS)
        return answer(form)

    fake_moodle.ws['core_webservice_get_site_info'] = answer_late
    prepare = CLOSE_WHILE_COURSES_ARE_FETCHED.format(
        seconds_for_workers=seconds_for_workers, is_asked=str(is_asked), is_closed=str(is_closed)
    )

    result = run_gui(workdir, prepare)
    program_has_ended.set()

    assert result.returncode == 0, result.stderr
    output = result.stderr + result.stdout
    assert ('FetchCoursesWorker did not end in time' in output) == (seconds_for_workers == 0)
    # Where it waits, for whoever reads the log
    assert ('in fetch_courses' in output) == (seconds_for_workers == 0)


@pytest.mark.parametrize(
    'seconds_between_chunks',
    [0.1, WAIT_MS / 1000],
    ids=['slow download', 'stalled download'],
)
def test_closing_the_window_during_a_download_leaves_no_broken_file_and_asks_nothing(
    fake_moodle, workdir, monkeypatch, seconds_between_chunks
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
    prepare = CLOSE_WHILE_A_FILE_IS_DOWNLOADED.format(seconds_for_workers=WAIT_MS / 1000)

    result = run_gui(workdir, prepare)
    program_has_ended.set()

    assert result.returncode == 0, result.stderr
    assert 'MESSAGE BOX' not in result.stdout
    assert 'did not end in time' not in result.stderr + result.stdout
    assert [path for path in (workdir / 'Databases').rglob('*') if path.is_file()] == []


def test_the_program_ends_although_a_video_hangs_in_yt_dlp(fake_moodle, workdir):
    write_config(workdir, fake_moodle, download_linked_files=True)
    with HTTPServer(host='127.0.0.1') as video_site:
        video_site.expect_request('/lecture').respond_with_data('<html></html>', content_type='text/html')
        module = resource_module(9, 'Lecture', video_site.url_for('/lecture'), 'Lecture', 0, 1)
        module['modname'] = module['contents'][0]['type'] = 'url'
        fake_moodle.add_course(303, 'Databases', [section(31, 'Intro', [module])])

        result = run_gui(workdir, CLOSE_WHILE_YT_DLP_HANGS)

    assert result.returncode == 0, result.stderr
    assert 'did not end in time' in result.stderr + result.stdout
    assert [path for path in (workdir / 'Databases').rglob('*') if path.is_file()] == []


def test_a_finished_worker_is_deleted_without_the_garbage_collector(qtbot):
    class Worker(AsyncWorker):
        async def do_work(self):
            pass

    owner, worker = QObject(), Worker()
    slot = WorkerSlot(owner)

    with qtbot.waitSignals([slot.ended, worker.destroyed], timeout=WAIT_MS):
        slot.start(worker, {})

    assert not shiboken6.isValid(worker)
    assert not slot.is_running


def test_page_is_told_when_a_worker_ends_without_a_result(qtbot):
    class Worker(AsyncWorker):
        async def do_work(self):
            raise asyncio.CancelledError

    owner, errors = QObject(), []
    slot = WorkerSlot(owner)

    slot.start(Worker(), {'error_occurred': errors.append})

    qtbot.waitUntil(lambda: errors == ['The work was stopped before it was done.'], timeout=WAIT_MS)
