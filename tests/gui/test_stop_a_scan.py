"""The button that stops a scan, and what the page does after it."""

import threading

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from werkzeug.utils import redirect  # noqa: E402

from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.gui.workers import FetchWorker  # noqa: E402
from tests.fake_moodle import moodle_error  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402

pytestmark = pytest.mark.gui

STOPPED = 'You stopped the scan'
STILL_ENDING = 'The last run is still ending...'


@pytest.fixture(autouse=True)
def presses_count_only_when_the_test_says_so(set_double_click_interval):
    set_double_click_interval(10 * WAIT_MS)


@pytest.fixture
def page(window_with_courses, qtbot):
    with qtbot.waitActive(window_with_courses, timeout=WAIT_MS):
        window_with_courses.activateWindow()
    return window_with_courses.download_page


@pytest.fixture
def announced(monkeypatch):
    texts = []
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.announce', lambda _page, text: texts.append(text))
    return texts


@pytest.fixture
def silent_moodle(fake_moodle):
    "Does not answer the first question of a scan before the test allows it."
    function = 'core_webservice_get_site_info'
    answer = fake_moodle.ws[function]
    is_asked, may_answer = threading.Event(), threading.Event()

    def wait_and_answer(form):
        is_asked.set()
        may_answer.wait(WAIT_MS / 1000)
        return answer(form) if callable(answer) else answer

    fake_moodle.ws[function] = wait_and_answer
    fake_moodle.is_asked, fake_moodle.may_answer = is_asked, may_answer
    yield fake_moodle
    may_answer.set()


@pytest.fixture
def held_worker(monkeypatch):
    "A scan that has a result, but whose thread runs on until the test allows its end."
    may_end = threading.Event()
    run = FetchWorker.run
    monkeypatch.setattr(FetchWorker, 'run', lambda worker: (run(worker), may_end.wait(WAIT_MS / 1000)))
    yield may_end
    may_end.set()


def wait_for(qtbot, page, headline: str) -> None:
    qtbot.waitUntil(lambda: page.panel.headline.text() == headline, timeout=WAIT_MS)


def buttons_in_sight(page) -> list[str]:
    return [button.text() for button in (*page._run_buttons, page.full_scan_btn) if button.isVisible()]


@pytest.fixture
def stop(page, let_every_press_count):
    def press() -> None:
        let_every_press_count(page)
        page.stop_scan_btn.click()

    return press


def go_away_and_come_back(page) -> None:
    page.window().act_settings.trigger()
    page.window().act_download.trigger()


def test_the_page_does_not_wait_for_a_moodle_that_does_not_answer(page, qtbot, silent_moodle, workdir, announced, stop):
    config = (workdir / 'config.json').read_bytes()
    page.scan_btn.click()
    qtbot.waitUntil(silent_moodle.is_asked.is_set, timeout=WAIT_MS)
    buttons_during_the_scan = buttons_in_sight(page)
    shot(page.window(), 'download-scanning')

    stop()
    shown = page.panel.headline.text(), page.stats_label.text(), page.empty_state._title.text()
    buttons_after_it = buttons_in_sight(page)
    shot(page.window(), 'download-scan-stopped')
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    silent_moodle.may_answer.set()
    page.scan_btn.click()
    wait_for(qtbot, page, '2 files to download')

    assert buttons_during_the_scan == ['Stop scan']
    assert shown == (STOPPED, 'Nothing was downloaded. The next scan starts from the beginning.', 'No list yet')
    assert buttons_after_it == ['Scan again', 'Full scan...']
    assert announced[1] == f'{STOPPED}. {shown[1]}'
    assert (workdir / 'config.json').read_bytes() == config


@pytest.fixture
def stop_when_the_result_waits(page, monkeypatch):
    "The result is already on its way to the page when the user presses the button."
    has_result = threading.Event()
    run = FetchWorker.run
    monkeypatch.setattr(FetchWorker, 'run', lambda worker: (run(worker), has_result.set()))
    monkeypatch.setattr(page, '_is_second_click', lambda: False)

    def scan_and_stop():
        page.scan_btn.click()
        # The page hears nothing meanwhile.
        assert has_result.wait(WAIT_MS / 1000)
        page.stop_scan_btn.click()
        let_qt_finish()

    return scan_and_stop


@pytest.mark.parametrize('result', ['list', 'error', 'expired login', 'moved Moodle', 'question about the folder'])
def test_a_result_that_arrives_after_the_stop_is_ignored(
    page, stop_when_the_result_waits, fake_moodle, monkeypatch, result
):
    if result == 'error':
        fake_moodle.ws['core_webservice_get_site_info'] = moodle_error('broken', 'It broke')
    elif result == 'expired login':
        fake_moodle.expire_login()
    elif result == 'moved Moodle':
        fake_moodle.ws['core_webservice_get_site_info'] = redirect('http://elsewhere.example/', 308)
    elif result == 'question about the folder':
        monkeypatch.setattr(FetchWorker, '_is_folder_settled', lambda worker, _: worker.move_is_unclear.emit(None))

    stop_when_the_result_waits()

    assert page.panel.headline.text() == STOPPED
    assert page.login_needed_message.isHidden()


def test_a_scan_after_the_stop_waits_for_the_end_and_starts_by_itself(page, qtbot, held_worker, let_every_press_count):
    page._workers.start(FetchWorker(page.config, page.opts), {})
    page.scan_btn.click()
    while_waiting = page.panel.headline.text(), buttons_in_sight(page)
    let_every_press_count(page)
    page.stop_waiting_btn.click()
    after_stop_waiting = page.panel.headline.text()

    page.scan_btn.click()
    waits_again = page.panel.headline.text()
    held_worker.set()
    wait_for(qtbot, page, '2 files to download')

    assert while_waiting == (STILL_ENDING, ['Stop waiting'])
    assert after_stop_waiting == STOPPED
    assert waits_again == STILL_ENDING


def test_only_a_saved_change_starts_a_scan_when_the_user_comes_back(page, qtbot, silent_moodle, stop):
    page.scan_btn.click()
    stop()
    silent_moodle.may_answer.set()

    go_away_and_come_back(page)
    after_coming_back = page.panel.headline.text()
    page.window().config_page.config_saved.emit()
    go_away_and_come_back(page)
    wait_for(qtbot, page, '2 files to download')

    assert after_coming_back == STOPPED


def test_a_double_click_on_scan_again_does_not_stop_the_scan(page, qtbot, silent_moodle):
    page.scan_btn.click()
    let_qt_finish()

    qtbot.mouseClick(page.stop_scan_btn, Qt.MouseButton.LeftButton)

    assert page._phase is Phase.SCANNING


def test_the_keyboard_reaches_the_button_with_one_tab_and_two_presses_of_space_do_not(
    page, qtbot, silent_moodle, let_every_press_count
):
    page.scan_btn.setFocus()

    qtbot.keyClick(page.scan_btn, Qt.Key.Key_Space)
    qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Space)
    phase_after_two_presses, focus = page._phase, QApplication.focusWidget()
    qtbot.keyClick(focus, Qt.Key.Key_Tab)
    focus_after_tab = QApplication.focusWidget()
    let_every_press_count(page)
    qtbot.keyClick(focus_after_tab, Qt.Key.Key_Space)

    assert (phase_after_two_presses, focus) == (Phase.SCANNING, page.panel)
    assert focus_after_tab is page.stop_scan_btn
    assert page._phase is Phase.STOPPED
    assert QApplication.focusWidget() is page.scan_btn


def test_after_a_stopped_full_scan_scan_again_is_a_normal_one(page, qtbot, silent_moodle, monkeypatch, stop):
    extents = []
    start = FetchWorker.start
    monkeypatch.setattr(FetchWorker, 'start', lambda worker: (extents.append(worker.opts.full_sync), start(worker)))
    page._scan_for_the_user(is_full=True)

    stop()
    shown = page.panel.headline.text(), page.stats_label.text()
    silent_moodle.may_answer.set()
    page.scan_btn.click()
    wait_for(qtbot, page, '2 files to download')

    assert shown[0] == 'You stopped the full scan'
    assert shown[1].startswith('Nothing was downloaded. "Scan again" starts a normal scan, "Full scan..." starts')
    assert extents == [True, False]


def test_a_folder_that_was_moved_is_still_named_after_a_stop(page, qtbot, stop_when_the_result_waits, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(FetchWorker, '_is_folder_settled', lambda worker, _: worker.moved_folder_followed.emit() is None)
        stop_when_the_result_waits()

    page.scan_btn.click()
    wait_for(qtbot, page, '2 files to download')
    first_list = page.stats_label.text()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    page.scan_btn.click()
    wait_for(qtbot, page, '2 files to download')

    assert 'Your folder is in another place now.' in first_list
    assert 'Your folder is in another place now.' not in page.stats_label.text()
