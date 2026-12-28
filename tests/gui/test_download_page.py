"""The Download page: what a tick does, which actions a state offers, and what stays after the end."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl.gui.pages.download_models import HAS_ACTION_ROLE  # noqa: E402
from moodle_dl.types import DownloadStatus, TaskState, TaskStatus  # noqa: E402
from tests.gui.helpers import WAIT_MS, shot  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def page(window_with_courses):
    return window_with_courses.download_page


def shown_buttons(page) -> set[str]:
    buttons = (page.cancel_btn, page.scan_btn, page.start_btn, page.skip_selected_btn, page.always_skip_selected_btn)
    return {button.text() for button in buttons if button.isVisible()}


def press_space_on_row(page, row: int, qtbot) -> None:
    table = page.table_view
    table.setCurrentIndex(table.model().index(row, table.model().COL_FILENAME))
    qtbot.keyClick(table, Qt.Key.Key_Space)


def test_page_says_what_a_tick_does_and_counts_the_ticked_files(page, qtbot):
    hint_before = page.skip_hint.text()
    buttons_before = shown_buttons(page)

    press_space_on_row(page, 0, qtbot)
    with_one = (page.skip_hint.text(), shown_buttons(page) - buttons_before)
    press_space_on_row(page, 1, qtbot)
    with_two = shown_buttons(page) - buttons_before
    shot(page.window(), 'download-two-files-ticked')
    press_space_on_row(page, 0, qtbot)
    press_space_on_row(page, 1, qtbot)

    header = page._preview_model.headerData(0, Qt.Orientation.Horizontal)
    assert header == 'Skip?'
    assert hint_before == 'All files in this list are downloaded. Tick the ones you want to skip.'
    assert buttons_before == {'Scan again', 'Start download'}
    assert with_one[0].startswith('1 file is ticked. It is downloaded too')
    assert with_one[1] == {'Skip 1 file this time', 'Always skip 1 file'}
    assert with_two == {'Skip 2 files this time', 'Always skip 2 files'}
    assert page.skip_hint.text() == hint_before
    assert shown_buttons(page) == buttons_before


def test_mouse_ticks_a_file_only_in_the_column_of_the_tick(page, qtbot):
    table, model = page.table_view, page._preview_model

    for column in (model.COL_FILENAME, model.COL_SELECT):
        position = table.visualRect(model.index(0, column)).center()
        qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=position)

    assert model.selected_rows() == {0}


def test_file_that_is_always_skipped_can_be_downloaded_again_with_the_keyboard(page, qtbot, workdir):
    press_space_on_row(page, 0, qtbot)
    page.always_skip_selected_btn.click()
    skipped = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['always_skip_files']
    headline_with_one_file = page.panel.headline.text()

    press_space_on_row(page, 0, qtbot)

    assert len(skipped) == 1
    assert headline_with_one_file == '1 file to download'
    assert page.panel.headline.text() == '2 files to download'
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['always_skip_files'] == []


def test_skipping_all_files_for_this_time_leaves_only_a_new_scan(page, qtbot):
    press_space_on_row(page, 0, qtbot)
    press_space_on_row(page, 1, qtbot)

    page.skip_selected_btn.click()

    assert page.panel.headline.text() == 'Nothing to download'
    assert shown_buttons(page) == {'Scan again'}


def test_result_stays_on_the_page_until_the_next_scan(page, qtbot, monkeypatch):
    announced = []
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.announce', lambda _page, text: announced.append(text))
    page.start_btn.click()
    buttons_while_downloading = shown_buttons(page)
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    page.window().act_settings.trigger()
    page.window().act_download.trigger()

    model = page.table_view.model()
    assert buttons_while_downloading == {'Cancel all'}
    assert [model.index(row, model.COL_STATUS).data() for row in range(model.rowCount())] == ['Done', 'Done']
    assert page.progress_bar.value() == 100
    assert page.panel.headline.text() == 'All files are downloaded'
    assert shown_buttons(page) == {'Scan again'}
    assert announced[-1] == 'All files are downloaded. Download complete. 2 succeeded, 0 failed.'

    page.scan_btn.click()
    qtbot.waitUntil(lambda: page.panel.headline.text() == 'Everything is up to date', timeout=WAIT_MS)
    shot(page.window(), 'download-up-to-date')


def test_keyboard_focus_moves_on_to_the_next_step(page, qtbot):
    page.start_btn.setFocus()

    qtbot.keyClick(page.start_btn, Qt.Key.Key_Space)
    focus_while_downloading = page.window().focusWidget()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    assert focus_while_downloading is page.cancel_btn
    assert page.window().focusWidget() is page.scan_btn


def test_failed_scan_says_what_to_do_and_keeps_the_error(page, qtbot, fake_moodle):
    fake_moodle.ws['core_webservice_get_site_info'] = {'exception': 'x', 'errorcode': 'broken', 'message': 'It broke'}

    page.scan_btn.click()
    qtbot.waitUntil(lambda: page.panel.headline.text() == 'The scan did not work', timeout=WAIT_MS)

    shot(page.window(), 'download-scan-error')
    assert 'scan again' in page.stats_label.text()
    assert 'It broke' in page.empty_state._text.text()
    assert shown_buttons(page) == {'Scan again'}


@pytest.fixture
def running_download(page, monkeypatch):
    "A download that stands still: one file is done, one is loading."
    monkeypatch.setattr('moodle_dl.gui.workers.DownloadWorker.start', lambda _worker: None)
    courses = page._preview_model.get_remaining_courses()
    tasks = []
    for number, (state, bytes_downloaded) in enumerate(((TaskState.FINISHED, 18), (TaskState.STARTED, 5))):
        status = TaskStatus()
        status.state, status.bytes_downloaded = state, bytes_downloaded
        course = courses[number]
        tasks.append(SimpleNamespace(task_id=number, course=course, file=course.files[0], status=status))
    status = DownloadStatus()
    status.files_to_download, status.files_downloaded = 2, 1
    status.bytes_to_download, status.bytes_downloaded = 40, 20
    page.start_btn.click()
    page._on_download_started(SimpleNamespace(status=status, all_tasks=tasks))
    return tasks


def test_running_download_shows_its_progress(page, running_download):
    shot(page.window(), 'download-running')

    assert page.panel.headline.text() == 'Downloading, 1 of 2 files done'
    assert page.progress_bar.value() == 50
    model = page.table_view.model()
    assert model.index(1, model.COL_STATUS).data(Qt.ItemDataRole.AccessibleTextRole) == 'Downloading, 33 %'
    assert [model.index(row, model.COL_SKIP).data(HAS_ACTION_ROLE) for row in (0, 1)] == [False, True]


def test_space_skips_the_file_that_is_loading(page, running_download, qtbot):
    press_space_on_row(page, 0, qtbot)
    press_space_on_row(page, 1, qtbot)

    assert [task.status.skip_requested for task in running_download] == [False, True]


@pytest.mark.parametrize('is_confirmed', [True, False])
def test_cancel_asks_before_it_stops_the_download(page, running_download, monkeypatch, is_confirmed):
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.confirm', lambda *_, **__: is_confirmed)

    page.cancel_btn.click()

    assert page._download_worker._cancel_requested is is_confirmed
    assert page.cancel_btn.isVisible() is not is_confirmed
    assert (page.panel.headline.text() == 'Cancelling...') is is_confirmed
