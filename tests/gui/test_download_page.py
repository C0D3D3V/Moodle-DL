"""The Download page: what a tick does, which actions a state offers, and what stays after the end."""

import json
import logging
import re
import sqlite3
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl.downloader.download_service import DownloadService  # noqa: E402
from moodle_dl.downloader.skippable_wait import SkippableWait  # noqa: E402
from moodle_dl.file_naming import FileNaming
from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.dialogs.missing_files_dialog import MissingFilesDialog  # noqa: E402
from moodle_dl.gui.i18n import key_text  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.pages.download_models import TaskTableModel  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.gui.widgets.file_table import FILE_ROW_ROLE, FileTable  # noqa: E402
from moodle_dl.gui.widgets.skip_bar import SkipBar  # noqa: E402
from moodle_dl.gui.workers import DownloadWorker, FetchWorker  # noqa: E402
from moodle_dl.moodle.mods.forum import DISCUSSIONS_PER_PAGE  # noqa: E402
from moodle_dl.types import Course, DownloadStatus, File, TaskState, TaskStatus  # noqa: E402
from tests.conftest import make_opts, write_config  # noqa: E402
from tests.fake_forum import Forum  # noqa: E402
from tests.fake_moodle import TOKEN, file_error, resource_module, section  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def page(window_with_courses):
    return window_with_courses.download_page


def usable_buttons(page) -> set[str]:
    buttons = (page.cancel_btn, page.scan_btn, page.start_btn, page.skip_bar.skip_btn, page.skip_bar.always_skip_btn)
    return {button.text() for button in buttons if button.isVisible() and button.isEnabled()}


def states_of_the_files(page) -> dict[str, str]:
    model = page.table_view.model()
    rows = [model.file_row(row) for row in range(model.rowCount())]
    return {file_row.name: file_row.state for file_row in rows}


def wait_for(qtbot, page, headline: str) -> None:
    qtbot.waitUntil(lambda: page.panel.headline.text() == headline, timeout=WAIT_MS)


def press_space_on_row(page, row: int, qtbot) -> None:
    table = page.table_view
    table.setCurrentIndex(table.model().index(row, table.model().COL_FILENAME))
    qtbot.keyClick(table, Qt.Key.Key_Space)


def test_page_says_what_a_tick_does_and_counts_the_ticked_files(page, qtbot):
    hint_before = page.skip_bar.hint.text()
    buttons_before = usable_buttons(page)

    press_space_on_row(page, 0, qtbot)
    with_one = (page.skip_bar.hint.text(), usable_buttons(page) - buttons_before)
    press_space_on_row(page, 1, qtbot)
    with_two = usable_buttons(page) - buttons_before
    shot(page.window(), 'download-two-files-ticked')
    press_space_on_row(page, 0, qtbot)
    press_space_on_row(page, 1, qtbot)

    header = page._preview_model.headerData(0, Qt.Orientation.Horizontal)
    assert header == 'Skip?'
    assert hint_before == 'All files in this list will be downloaded. Tick the ones you want to skip.'
    assert buttons_before == {'Scan again', 'Start download'}
    assert with_one[0].startswith('1 file is ticked. Choose: skip it only this time, or always.')
    assert with_one[1] == {'Skip this time', 'Always skip'}
    assert with_two == {'Skip this time', 'Always skip'}
    assert page.skip_bar.hint.text() == hint_before
    assert usable_buttons(page) == buttons_before


def test_mouse_ticks_a_file_only_in_the_column_of_the_tick(page, qtbot):
    table, model = page.table_view, page._preview_model

    for column in (model.COL_FILENAME, model.COL_SELECT):
        position = table.visualRect(model.index(0, column)).center()
        qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=position)

    assert model.selected_rows() == {0}


def test_file_that_is_always_skipped_can_be_downloaded_again_with_the_keyboard(page, qtbot, workdir):
    press_space_on_row(page, 0, qtbot)
    page.skip_bar.always_skip_btn.click()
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

    page.skip_bar.skip_btn.click()

    assert page.panel.headline.text() == 'Nothing to download'
    assert usable_buttons(page) == {'Scan again'}


@pytest.fixture
def held_notifications(monkeypatch):
    "The notifications are sent only after the test allows it."
    may_send = threading.Event()

    monkeypatch.setattr('moodle_dl.gui.workers.send_news', lambda *_: may_send.wait(WAIT_MS / 1000))
    yield may_send
    may_send.set()


def test_result_stays_on_the_page_until_the_next_scan(page, qtbot, monkeypatch):
    announced = []
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.announce', lambda _page, text: announced.append(text))
    page.start_btn.click()
    buttons_while_downloading = usable_buttons(page)
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    page.window().act_settings.trigger()
    page.window().act_download.trigger()

    model = page.table_view.model()
    assert buttons_while_downloading == {'Cancel all'}
    assert [model.index(row, model.COL_STATUS).data() for row in range(model.rowCount())] == ['Done', 'Done']
    assert page.progress_bar.value() == 100
    assert page.panel.headline.text() == 'All files are downloaded'
    assert usable_buttons(page) == {'Scan again'}
    assert announced[-1].startswith('All files are downloaded. 2 downloaded.')

    page.scan_btn.click()
    qtbot.waitUntil(lambda: page.panel.headline.text() == 'No new files', timeout=WAIT_MS)
    shot(page.window(), 'download-up-to-date')


def test_keyboard_focus_moves_on_to_the_next_step(page, qtbot):
    page.start_btn.setFocus()

    qtbot.keyClick(page.start_btn, Qt.Key.Key_Space)
    focus_while_downloading = page.window().focusWidget()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    assert focus_while_downloading is page.cancel_btn
    assert page.window().focusWidget() is page.scan_btn


def test_options_that_somebody_changes_in_the_file_apply_to_the_next_scan(page, qtbot, workdir, root_log_level):
    page.opts.command_line_options['max_parallel_downloads'] = 4
    config_path = workdir / 'config.json'
    options = json.loads(config_path.read_text(encoding='utf-8'))
    options |= {'max_parallel_api_calls': 3, 'max_parallel_downloads': 9, 'verbose': True}
    config_path.write_text(json.dumps(options), encoding='utf-8')

    page.scan_btn.click()
    qtbot.waitUntil(page.start_btn.isEnabled, timeout=WAIT_MS)

    # A flag of the command line still wins.
    assert (page.opts.max_parallel_api_calls, page.opts.max_parallel_downloads) == (3, 4)
    assert root_log_level() == logging.DEBUG


def test_failed_scan_says_what_to_do_and_keeps_the_error(page, qtbot, fake_moodle):
    fake_moodle.ws['core_webservice_get_site_info'] = {'exception': 'x', 'errorcode': 'broken', 'message': 'It broke'}

    page.scan_btn.click()
    qtbot.waitUntil(lambda: page.panel.headline.text() == 'The scan did not work', timeout=WAIT_MS)

    shot(page.window(), 'download-scan-error')
    assert 'scan again' in page.stats_label.text()
    assert 'It broke' in page.empty_state._text.text()
    assert usable_buttons(page) == {'Scan again'}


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
        tasks.append(
            SimpleNamespace(
                task_id=number,
                course=course,
                file=course.files[0],
                status=status,
                request_skip=SkippableWait(status).request_skip,
            )
        )
    status = DownloadStatus()
    status.files_to_download, status.files_downloaded = 2, 1
    status.bytes_to_download, status.bytes_downloaded = 40, 20
    page.start_btn.click()
    service = SimpleNamespace(status=status, all_tasks=tasks)
    service.request_stop = lambda: DownloadService.request_stop(service)
    page._download_worker.control.start_download(service)
    let_qt_finish()
    return tasks


def test_running_download_shows_its_progress(page, running_download):
    shot(page.window(), 'download-running')

    assert page.panel.headline.text() == 'Downloading, 1 of 2 files done'
    assert page.progress_bar.value() == 50
    model = page.table_view.model()
    assert model.index(1, model.COL_STATUS).data(Qt.ItemDataRole.AccessibleTextRole) == 'Downloading, 33 %'
    actions = [model.index(row, model.COL_ACTION).data(FILE_ROW_ROLE).action for row in (0, 1)]
    assert actions == ['', 'Skip sheet.pdf']


def test_names_get_the_room_of_the_buttons_after_the_run(page, running_download, held_notifications):
    table, model = page.table_view, page.table_view.model()

    def look():
        return table.isColumnHidden(model.COL_ACTION), table.columnWidth(model.COL_FILENAME), table.rowHeight(0)

    was_hidden, width_before, height_before = look()
    page._on_download_finished([])
    is_hidden, width_after, height_after = look()

    assert (was_hidden, is_hidden) == (False, True)
    assert width_after > width_before
    assert height_after == height_before


def test_space_skips_the_file_that_is_loading(page, running_download, qtbot):
    press_space_on_row(page, 0, qtbot)
    press_space_on_row(page, 1, qtbot)

    assert [task.status.skip_requested for task in running_download] == [False, True]


@pytest.mark.parametrize('is_confirmed', [True, False])
def test_cancel_asks_before_it_stops_the_download(page, running_download, monkeypatch, is_confirmed):
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.confirm', lambda *_, **__: is_confirmed)

    page.cancel_btn.click()

    assert page._download_worker.control.is_stop_requested is is_confirmed
    assert page.cancel_btn.isVisible() is not is_confirmed
    assert (page.panel.headline.text() == 'Cancelling...') is is_confirmed


@pytest.mark.parametrize('size', [None, '5', 5.5, 2**63, -1, True, [5]], ids=str)
def test_file_with_an_unusual_size_stops_neither_the_scan_nor_the_download(
    window_with_courses, qtbot, fake_moodle, monkeypatch, size
):
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.tell', lambda *_, details: None)
    page = window_with_courses.download_page
    url = fake_moodle.add_file('33/mod_resource/content/1/odd.pdf', b'%PDF-1.4 odd\n')
    sheet = resource_module(702, 'Sheet', url, 'odd.pdf', 13, 1)
    sheet['contents'][0]['filesize'] = size
    fake_moodle.ws['core_enrol_get_users_courses'] = []
    fake_moodle.add_course(305, 'Odd sizes', [section(33, 'Week 1', [sheet])])

    page.scan_btn.click()
    wait_for(qtbot, page, '1 file to download')

    file_row = page._preview_model.file_row(0)
    assert page._preview_model.size_of(file_row) == 'unknown size'
    assert usable_buttons(page) == {'Scan again', 'Start download'}
    page.start_btn.click()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)
    assert usable_buttons(page) == {'Scan again'}


def test_file_that_the_user_skips_is_neither_failed_nor_missing(page, qtbot, stalled_files, monkeypatch):
    told = []
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.tell', lambda *args, **details: told.append(args))
    stalled_files.add('sheet.pdf')
    page.start_btn.click()
    qtbot.waitUntil(
        lambda: states_of_the_files(page) == {'intro.pdf': 'Done', 'sheet.pdf': 'Downloading'}, timeout=WAIT_MS
    )

    press_space_on_row(page, list(states_of_the_files(page)).index('sheet.pdf'), qtbot)
    wait_for(qtbot, page, 'Finished, without the files that you skipped')
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    shot(page.window(), 'download-one-skipped')
    assert states_of_the_files(page) == {'intro.pdf': 'Done', 'sheet.pdf': 'Skipped'}
    assert page.stats_label.text() == '1 downloaded. 1 skipped.'
    assert told == []


def test_cancelled_download_says_what_is_done(page, qtbot, stalled_files, monkeypatch):
    told = []
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.tell', lambda *args, **_: told.append(args))
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.confirm', lambda *_, **__: True)
    stalled_files.add('sheet.pdf')
    page.start_btn.click()
    qtbot.waitUntil(
        lambda: states_of_the_files(page) == {'intro.pdf': 'Done', 'sheet.pdf': 'Downloading'}, timeout=WAIT_MS
    )

    page.cancel_btn.click()
    wait_for(qtbot, page, 'You cancelled the download')
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    shot(page.window(), 'download-cancelled')
    assert states_of_the_files(page) == {'intro.pdf': 'Done', 'sheet.pdf': 'Cancelled'}
    assert page.stats_label.text() == '1 of 2 files are downloaded. The next scan finds the others again.'
    assert told == []


def test_failed_file_is_listed_with_its_reason(page, qtbot, fake_moodle, monkeypatch):
    told = []
    monkeypatch.setattr(
        'moodle_dl.gui.pages.download_page.tell', lambda _page, title, _text, details: told.append((title, details))
    )
    fake_moodle.file_errors['10/mod_resource/content/1/sheet.pdf'] = file_error('nopermissions', 'No permission')

    page.start_btn.click()
    wait_for(qtbot, page, 'Finished, 1 of 2 files not downloaded')
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    shot(page.window(), 'download-one-failed')
    assert states_of_the_files(page) == {'intro.pdf': 'Done', 'sheet.pdf': 'Failed'}
    ((title, details),) = told
    assert title == '1 file could not be downloaded'
    assert details.startswith('sheet.pdf: ')
    assert 'No permission' in details


def test_file_that_failed_before_the_cancel_keeps_its_reason(page, running_download, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.confirm', lambda *_, **__: True)
    failed, open_task = running_download
    failed.status.state, failed.status.error = TaskState.FAILED, ValueError('No permission')

    page.cancel_btn.click()

    assert [failed.status.skip_requested, open_task.status.skip_requested] == [False, True]
    assert states_of_the_files(page) == {'intro.pdf': 'Failed', 'sheet.pdf': 'Cancelled'}


def test_bar_stays_where_it_was_after_a_cancel(page, running_download, monkeypatch, held_notifications):
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.confirm', lambda *_, **__: True)

    page.cancel_btn.click()
    page._on_download_finished([])

    assert page.panel.headline.text() == 'You cancelled the download'
    assert page.progress_bar.value() == 50


def test_after_an_error_of_the_download_no_file_offers_an_action(page, running_download):
    page._on_download_error('The disk is full')

    shot(page.window(), 'download-error')
    model = page.table_view.model()
    assert states_of_the_files(page) == {'intro.pdf': 'Done', 'sheet.pdf': 'Not finished'}
    assert [model.file_row(row).action for row in range(model.rowCount())] == ['', '']
    assert usable_buttons(page) == {'Scan again'}


def test_scan_waits_until_the_notifications_are_sent(page, qtbot, held_notifications, monkeypatch):
    scans = []
    monkeypatch.setattr(FetchWorker, 'start', lambda worker: scans.append(worker))
    page.start_btn.click()
    wait_for(qtbot, page, 'All files are downloaded')
    details_while_sending = page.stats_label.text()
    window = page.window()

    window.settings_page.config_saved.emit()
    window.act_settings.trigger()
    window.act_download.trigger()
    scans_while_sending = len(scans)
    held_notifications.set()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)
    window.act_settings.trigger()
    window.act_download.trigger()
    qtbot.waitUntil(lambda: len(scans) == 1, timeout=WAIT_MS)

    assert details_while_sending.endswith('The notifications are sent...')
    assert scans_while_sending == 0


def test_a_logout_during_a_download_leaves_the_notifications_to_the_next_run(page, qtbot, stalled_files, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: True)
    sent = []
    monkeypatch.setattr('moodle_dl.gui.workers.send_news', lambda *_: sent.append(True))
    stalled_files.add('sheet.pdf')
    page.start_btn.click()
    qtbot.waitUntil(
        lambda: states_of_the_files(page) == {'intro.pdf': 'Done', 'sheet.pdf': 'Downloading'}, timeout=WAIT_MS
    )
    database = page._plan.database

    page.window().act_logout.trigger()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    assert sent == []
    assert [file.content_filename for course in database.changes_to_notify() for file in course.files] == ['intro.pdf']


def test_a_scan_that_is_stopped_says_so_and_loses_nothing(page, qtbot, fake_moodle, workdir):
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    is_asked, may_answer = threading.Event(), threading.Event()
    fake_moodle.ws['mod_page_get_pages_by_courses'] = lambda _form: (is_asked.set(), may_answer.wait(), {})[-1]
    results = []
    worker = FetchWorker(page.config, page.opts)
    worker.scan_stopped.connect(lambda: results.append('stopped'))
    worker.fetch_finished.connect(lambda *_: results.append('finished'))
    worker.error_occurred.connect(results.append)

    try:
        worker.start()
        qtbot.waitUntil(is_asked.is_set, timeout=WAIT_MS)
        worker.request_stop()
        qtbot.waitUntil(lambda: bool(results), timeout=WAIT_MS)
        result_before_the_answer = list(results)
    finally:
        may_answer.set()
    page.scan_btn.click()
    wait_for(qtbot, page, '2 files to download')

    assert result_before_the_answer == results == ['stopped']


def test_a_logout_stops_the_scan_although_moodle_has_not_answered(page, qtbot, fake_moodle, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: True)
    is_asked, may_answer = threading.Event(), threading.Event()
    fake_moodle.ws['mod_page_get_pages_by_courses'] = lambda _form: (is_asked.set(), may_answer.wait(), {})[-1]

    try:
        page.scan_btn.click()
        qtbot.waitUntil(is_asked.is_set, timeout=WAIT_MS)
        page.window().act_logout.trigger()

        qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    finally:
        may_answer.set()


def test_after_a_logout_a_new_scan_waits_for_the_old_download(page, qtbot, stalled_files, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: True)
    # The old download ignores the wish to stop until the test allows it.
    leave = DownloadWorker.leave
    monkeypatch.setattr(DownloadWorker, 'leave', lambda _worker: None)
    scans = []
    start_scan = FetchWorker.start
    monkeypatch.setattr(FetchWorker, 'start', lambda worker: (scans.append(worker), start_scan(worker)))
    stalled_files.update({'intro.pdf', 'sheet.pdf'})
    window = page.window()
    page.start_btn.click()
    qtbot.waitUntil(lambda: set(states_of_the_files(page).values()) == {'Downloading'}, timeout=WAIT_MS)
    old_download = page._download_worker
    ends = []
    old_download.finished.connect(lambda: ends.append(True))

    window.act_logout.trigger()
    rows_after_the_logout = page.table_view.model().rowCount()
    window.config.set_tokens(TOKEN, None)
    window._on_login_success()
    window.act_download.trigger()
    headline_while_waiting = page.panel.headline.text()
    shot(window, 'download-waiting-for-the-last-run')
    scans_while_waiting = len(scans)
    leave(old_download)
    qtbot.waitUntil(page.start_btn.isEnabled, timeout=WAIT_MS)

    assert rows_after_the_logout == 0
    assert headline_while_waiting == 'The last run is still ending...'
    assert scans_while_waiting == 0
    assert len(scans) == 1
    assert ends == [True]
    assert page.panel.headline.text() == '2 files to download'


def test_result_of_a_scan_that_is_already_queued_does_not_survive_a_logout(page, monkeypatch, qtbot):
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: True)
    courses = page._preview_model.get_remaining_courses()

    class ScanThatHasJustEnded(FetchWorker):
        def start(self):
            self.fetch_finished.emit(courses, None)

    monkeypatch.setattr('moodle_dl.gui.pages.download_page.FetchWorker', ScanThatHasJustEnded)
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    page.scan_btn.click()

    page.window().act_logout.trigger()
    let_qt_finish()

    assert page._preview_model.rowCount() == 0
    assert page.panel.headline.text() == 'Ready to look for new files'


@pytest.mark.parametrize('change', ['course options', 'missing files'])
def test_changes_in_a_dialog_lead_to_a_new_scan_after_a_download(page, qtbot, monkeypatch, workdir, change):
    monkeypatch.setattr('moodle_dl.gui.dialogs.missing_files_dialog.confirm', lambda *_, **__: True)
    window = page.window()
    page.start_btn.click()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    if change == 'missing files':
        next(workdir.rglob('sheet.pdf')).unlink()

        def tick_and_download_again(dialog):
            qtbot.waitUntil(lambda: dialog.tree.topLevelItemCount() == 1, timeout=WAIT_MS)
            dialog.tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
            qtbot.waitUntil(dialog.action_btn.isEnabled, timeout=WAIT_MS)
            dialog.action_btn.click()
            qtbot.waitUntil(dialog.refresh_btn.isEnabled, timeout=WAIT_MS)
            dialog.close()

        monkeypatch.setattr(MissingFilesDialog, 'exec', tick_and_download_again)
        window.act_missing_files.trigger()
        wait_for(qtbot, page, '1 file to download')
    else:

        def save(dialog):
            dialog.save_btn.click()
            return dialog.result()

        monkeypatch.setattr(CourseOptionsDialog, 'exec', save)
        window.act_config.trigger()
        qtbot.waitUntil(lambda: 303 in window.config_page._course_rows, timeout=WAIT_MS)
        window.config_page._course_rows[303].options_btn.click()
        window.act_download.trigger()
        wait_for(qtbot, page, 'No new files')


@pytest.mark.parametrize(
    ('config_options', 'headline'),
    [
        ({'course_filter_mode': 'whitelist', 'download_course_ids': []}, 'No course is ticked'),
        ({'max_file_size': 1}, 'No new files'),
    ],
    ids=['no course', 'size limit'],
)
def test_empty_scan_does_not_promise_that_everything_is_there(window_with_courses, qtbot, config_options, headline):
    page = window_with_courses.download_page
    for key, value in config_options.items():
        page.config.set_property(key, value)

    page.scan_btn.click()
    wait_for(qtbot, page, headline)

    shot(window_with_courses, f'download-{headline.lower().replace(" ", "-")}')
    texts = f'{page.stats_label.text()} {page.empty_state._text.text()}'
    assert 'Courses' in texts
    assert 'every file of your courses' not in texts


def test_page_says_that_a_flag_keeps_the_files_away(page, qtbot):
    page.opts.without_downloading_files = True

    page.start_btn.click()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    assert page.panel.headline.text() == 'Saved as known, nothing was downloaded'
    assert '--without-downloading-files' in page.stats_label.text()


def test_list_stays_in_place_when_a_file_is_ticked(qtbot, german):
    bar = SkipBar()
    qtbot.addWidget(bar)
    bar.show()
    heights = {}
    # At some of these widths, one of the texts needs a line more than the others.
    for width in range(300, 1100, 20):
        for ticked in (0, 1, 40):
            bar.show_counts(ticked, 0, 40)
            bar.resize(width, 200)
            let_qt_finish()
            heights.setdefault(width, set()).add(bar.minimumSizeHint().height())

    assert {width: different for width, different in heights.items() if len(different) > 1} == {}


def test_every_new_state_is_read_out_loud(window_with_courses, qtbot, fake_moodle, monkeypatch):
    page = window_with_courses.download_page
    announced = []
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.announce', lambda _page, text: announced.append(text))
    page.scan_btn.click()
    wait_for(qtbot, page, '2 files to download')
    page.start_btn.click()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    del fake_moodle.ws['core_webservice_get_site_info']
    page.scan_btn.click()
    wait_for(qtbot, page, 'The scan did not work')
    page._show_waiting_for_the_last_run()
    page._on_download_error('No space left')

    headlines = [re.split(r'\.(?= |$)', text)[0] for text in announced]
    assert headlines[0] == 'Looking for new files..'
    assert headlines[1] == '2 files to download'
    assert headlines[2].startswith('Downloading, ')
    assert headlines[3:] == [
        'All files are downloaded',
        'Looking for new files..',
        'The scan did not work',
        'The last run is still ending..',
        'The download stopped with an error',
    ]
    assert announced[-1].endswith('No space left')


def test_scan_again_before_the_last_scan_has_ended_starts_by_itself(page, qtbot, monkeypatch):
    announced = []
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.announce', lambda _page, text: announced.append(text))
    may_end = threading.Event()
    run = FetchWorker.run
    monkeypatch.setattr(FetchWorker, 'run', lambda worker: (run(worker), may_end.wait(WAIT_MS / 1000)))
    page.scan_btn.click()
    wait_for(qtbot, page, '2 files to download')

    page.scan_btn.click()
    headline_while_waiting = page.panel.headline.text()
    may_end.set()
    wait_for(qtbot, page, '2 files to download')

    assert headline_while_waiting == 'The last run is still ending...'
    assert [text.partition('. ')[0] for text in announced] == [
        'Looking for new files...',
        '2 files to download',
        'The last run is still ending...',
        'Looking for new files...',
        '2 files to download',
    ]


def test_hint_does_not_say_that_skipped_files_are_downloaded(page, qtbot):
    press_space_on_row(page, 0, qtbot)
    page.skip_bar.always_skip_btn.click()
    with_one_skipped = page.skip_bar.hint.text()
    press_space_on_row(page, 1, qtbot)
    page.skip_bar.always_skip_btn.click()
    with_all_skipped = page.skip_bar.hint.text()
    shot(page.window(), 'download-all-always-skipped')

    tooltip = page._preview_model.index(0, 0).data(Qt.ItemDataRole.ToolTipRole)
    assert with_one_skipped.startswith('All files will be downloaded, except the crossed out ones.')
    assert with_all_skipped.startswith('All files in this list are always skipped.')
    assert tooltip == 'Stop skipping intro.pdf'
    assert page.skip_bar.skip_btn.toolTip().startswith('The next scan shows the file again.')


def test_refresh_reports_only_files_that_changed(page, running_download):
    reported = []
    page._task_model.dataChanged.connect(lambda first, _last: reported.append(first.row()))

    page._task_model.refresh()
    running_download[1].status.bytes_downloaded = 10
    page._task_model.refresh()

    assert reported == [1]


@pytest.fixture
def extents(monkeypatch):
    "Whether each scan so far was a full one."
    scans = []
    start = FetchWorker.start

    def remember_and_start(worker):
        scans.append(worker.opts.full_sync)
        start(worker)

    monkeypatch.setattr(FetchWorker, 'start', remember_and_start)
    return scans


@pytest.fixture
def answer_about_a_full_scan(monkeypatch):
    "What the page asked before a full scan. The user agrees."
    questions = []

    def agree(_parent, title, text, action, keep, icon):
        questions.append(text)
        return True

    monkeypatch.setattr('moodle_dl.gui.dialogs.full_scan.confirm', agree)
    return questions


@pytest.fixture
def page_with_a_forum(qtbot, fake_moodle, workdir, extents, answer_about_a_full_scan):
    "Opens the window with the given flags. Its first scan has found one post with two files."
    Forum(fake_moodle, posts=1)
    write_config(workdir, fake_moodle, download_forums=True)

    def open_window(*flags):
        main_window = MainWindow(make_opts(workdir, *flags))
        qtbot.addWidget(main_window)
        main_window.show()
        qtbot.waitUntil(main_window.download_page.start_btn.isVisible, timeout=WAIT_MS)
        return main_window

    return open_window


def test_full_scan_finds_what_a_scan_leaves_out_and_the_next_scan_is_normal(
    qtbot, fake_moodle, workdir, extents, answer_about_a_full_scan
):
    forum = Forum(fake_moodle, posts=DISCUSSIONS_PER_PAGE)
    write_config(workdir, fake_moodle, download_forums=True)
    main_window = MainWindow(make_opts(workdir))
    qtbot.addWidget(main_window)
    main_window.show()
    page = main_window.download_page
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)
    page.start_btn.click()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)
    # A post that an older version missed. It is on the second page of the list, where a normal scan does not look.
    forum.subjects[0], forum.modified[0] = 'Forgotten', 1
    for path in (forum.attachment(0), forum.picture(0)):
        fake_moodle.add_file(path, b'forgotten')
    page.scan_btn.click()
    wait_for(qtbot, page, 'No new files')
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    page.full_scan_btn.setFocus()
    qtbot.keyClick(page.full_scan_btn, Qt.Key.Key_Space)
    texts_of_the_scan = (page.panel.headline.text(), page.panel.details.text())
    shot(main_window, 'download-full-scan')
    keeps_the_focus = page.panel.hasFocus() and page.full_scan_btn.isHidden()
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)
    found = states_of_the_files(page)
    qtbot.keyClick(page, Qt.Key.Key_F5)
    wait_for(qtbot, page, 'No new files')

    assert texts_of_the_scan == (
        'The full scan is running...',
        'This can take some minutes if your forums have many posts.',
    )
    assert keeps_the_focus
    assert set(found.values()) == {'New'}
    assert {'0.pdf', '0.png'} <= set(found)
    assert extents == [False, False, True, False]
    assert not main_window.opts.full_sync


def test_flag_full_sync_counts_only_for_the_first_scan(page_with_a_forum, qtbot, extents):
    page = page_with_a_forum('--full-sync').download_page

    page.scan_btn.click()
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)

    assert extents == [True, False]


def come_back_after_saving(main_window, qtbot) -> None:
    page = main_window.download_page
    main_window.act_settings.trigger()
    page.invalidate()
    main_window.act_download.trigger()
    qtbot.waitUntil(lambda: page.scan_btn.isVisible() and not page._workers.is_running, timeout=WAIT_MS)


def test_full_scan_is_repeated_only_while_its_files_wait_for_the_download(page_with_a_forum, qtbot, extents):
    main_window = page_with_a_forum()
    page = main_window.download_page
    page.full_scan_btn.click()
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)

    come_back_after_saving(main_window, qtbot)
    page.start_btn.click()
    qtbot.waitUntil(lambda: page.scan_btn.isVisible() and not page._workers.is_running, timeout=WAIT_MS)
    come_back_after_saving(main_window, qtbot)
    page.full_scan_btn.click()
    wait_for(qtbot, page, 'No new files')
    come_back_after_saving(main_window, qtbot)

    assert extents == [False, True, True, False, True, False]


def test_failed_full_scan_offers_the_normal_one_and_the_full_one(page_with_a_forum, qtbot, fake_moodle, extents):
    main_window = page_with_a_forum()
    page = main_window.download_page
    answer = fake_moodle.ws.pop('core_webservice_get_site_info')
    page.full_scan_btn.click()
    wait_for(qtbot, page, 'The full scan did not work')
    shot(main_window, 'download-full-scan-error')
    hint = page.panel.details.text()
    fake_moodle.ws['core_webservice_get_site_info'] = answer

    page.scan_btn.click()
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)

    assert '"Scan again" starts a normal scan, "Full scan..." repeats the full one.' in hint
    assert extents == [False, True, False]


def test_return_to_the_page_after_a_failed_full_scan_starts_a_normal_one(
    page_with_a_forum, qtbot, fake_moodle, extents
):
    main_window = page_with_a_forum()
    page = main_window.download_page
    answer = fake_moodle.ws.pop('core_webservice_get_site_info')
    page.full_scan_btn.click()
    wait_for(qtbot, page, 'The full scan did not work')
    fake_moodle.ws['core_webservice_get_site_info'] = answer

    come_back_after_saving(main_window, qtbot)

    assert page.start_btn.isVisible()
    assert extents == [False, True, False]


@pytest.mark.parametrize('skip', ['_skip_entries', '_always_skip_entries'])
def test_page_says_when_a_file_can_not_be_skipped(page_with_two_posts, monkeypatch, skip):
    page = page_with_two_posts

    def fail(*_args):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(page._plan.database, 'store_pending_files', fail)

    getattr(page, skip)({0})

    assert page.panel.headline.text() == 'The files are not skipped'
    assert 'database is locked' in page.panel.details.text()
    assert page._preview_model.rowCount() == 6
    assert page._preview_model.always_skipped_rows() == set()
    assert page.config.get_always_skip_files() == []
    assert page.start_btn.isVisible()


def test_only_failed_files_are_worth_another_scan(running_download):
    model = TaskTableModel()
    running_download[0].status.state = TaskState.NOT_AVAILABLE
    running_download[1].status.state = TaskState.FINISHED
    model.set_tasks(running_download)

    assert model.describe_result(False, False)[3] == '1 downloaded. 1 not available on Moodle or too large.'


def test_dialog_without_a_change_starts_no_scan_after_a_failed_one(
    window_with_courses, qtbot, fake_moodle, extents, monkeypatch
):
    page = window_with_courses.download_page
    del fake_moodle.ws['core_webservice_get_site_info']
    page.scan_btn.click()
    wait_for(qtbot, page, 'The scan did not work')
    monkeypatch.setattr(MissingFilesDialog, 'exec', lambda _dialog: 0)

    window_with_courses.act_missing_files.trigger()

    assert page.panel.headline.text() == 'The scan did not work'
    assert extents == [False]


@pytest.mark.parametrize(
    ('options', 'expected'),
    [
        ({'download_forums': True}, 'Calendars are switched off'),
        ({'download_forums': False, 'download_calendars': True}, 'Forums are switched off'),
        ({'download_forums': True, 'download_calendars': True}, 'is read as in every scan.'),
    ],
    ids=['forums', 'calendars', 'both'],
)
def test_question_before_a_full_scan_says_what_it_reads(
    window_with_courses, answer_about_a_full_scan, extents, options, expected
):
    for name, value in options.items():
        window_with_courses.config.set_property(name, value)

    window_with_courses.download_page.full_scan_btn.click()

    (question,) = answer_about_a_full_scan
    assert question.startswith('This reads all old forum posts and calendar events again')
    assert 'also submissions and lessons, is read as in every scan.' in question
    assert question.split('\n\n')[-1].count(expected) == 1
    assert extents == [True]


def test_no_full_scan_without_forums_and_calendars(window_with_courses, extents, monkeypatch):
    texts = []
    monkeypatch.setattr(
        'moodle_dl.gui.dialogs.full_scan.tell', lambda _parent, _title, text, is_warning: texts.append(text)
    )
    window_with_courses.config.set_property('download_forums', False)

    window_with_courses.download_page.full_scan_btn.click()

    assert 'forums and calendars are switched off' in texts[0]
    assert extents == []


@pytest.fixture
def page_with_many_files(window_with_courses, qtbot):
    page = window_with_courses.download_page
    course = Course(1, 'Recordings', naming=FileNaming(restricted=False))
    for number in range(40):
        course.files.append(File(1, 'S', 1, 'M', '/', f'{number:02}.mp4', '', 10, 1, 'resource', 'file', False))
    page._on_fetch_finished([course], page._plan)
    return page


def test_keyboard_keeps_its_place_after_files_were_skipped(page_with_many_files, qtbot):
    page = page_with_many_files
    for row in (18, 20):
        press_space_on_row(page, row, qtbot)

    page.skip_bar.skip_btn.setFocus()
    qtbot.keyClick(page.skip_bar.skip_btn, Qt.Key.Key_Space)

    current = page.table_view.currentIndex()
    assert page.table_view.hasFocus()
    assert page._preview_model.file_row(current.row()).name in ('19.mp4', '21.mp4')
    assert page._preview_model.rowCount() == 38


def test_ctrl_a_ticks_all_files(page_with_many_files, qtbot):
    page = page_with_many_files
    page._always_skip_entries({3})

    for _ in range(2):
        qtbot.keyClick(page.table_view, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)

    assert page._preview_model.selected_rows() == set(range(40)) - {3}
    assert f'{key_text("Ctrl+A")} ticks all files.' in page.skip_bar.skip_btn.toolTip()


def test_file_that_is_always_skipped_stays_the_same_when_one_above_it_is_skipped(page_with_many_files):
    page = page_with_many_files
    page._always_skip_entries({5})

    page._skip_entries({1, 3, 7})

    (crossed_out,) = page._preview_model.always_skipped_rows()
    (course,) = page._preview_model.get_remaining_courses()
    left = {f'{number:02}.mp4' for number in range(40)} - {'01.mp4', '03.mp4', '05.mp4', '07.mp4'}
    assert page._preview_model.file_row(crossed_out).name == '05.mp4'
    assert {file.content_filename for file in course.files} == left


def test_list_starts_at_its_top_when_the_run_is_over(page, running_download):
    page._task_model.set_tasks(running_download * 30)
    page.table_view.scrollToBottom()
    was_at_the_top = page.table_view.verticalScrollBar().value() == 0

    page._on_download_error('No space left')

    assert not was_at_the_top
    assert page.table_view.verticalScrollBar().value() == 0


def test_cancel_after_the_last_file_promises_nothing_more(running_download):
    model = TaskTableModel()
    for task in running_download:
        task.status.state = TaskState.FINISHED
    model.set_tasks(running_download)

    number = len(running_download)
    assert model.describe_result(True, False)[3] == f'{number} of {number} files are downloaded.'


def test_problems_stand_first_once_the_run_is_over(qtbot):
    states = [TaskState.FINISHED, TaskState.FINISHED, TaskState.FAILED, TaskState.NOT_AVAILABLE]
    course = Course(1, 'Algebra', naming=FileNaming(restricted=False))
    tasks = [
        SimpleNamespace(
            task_id=number,
            course=course,
            file=File(1, 'S', 1, 'M', '/', f'{number}.pdf', '', 10, 1, 'resource', 'file', False),
            status=TaskStatus(),
        )
        for number in range(len(states))
    ]
    for task, state in zip(tasks, states, strict=True):
        task.status.state = state
    model, table = TaskTableModel(), FileTable()
    qtbot.addWidget(table)
    model.set_tasks(tasks)
    table.show_model(model)
    table.setCurrentIndex(model.index(1, model.COL_FILENAME))

    model.end_run()

    assert [model.file_row(row).name for row in range(4)] == ['2.pdf', '3.pdf', '0.pdf', '1.pdf']
    assert table.currentIndex().row() == 3
    assert model.describe_result(False, False)[2:] == (
        'Finished, 2 of 4 files not downloaded',
        '2 downloaded. 1 failed. 1 not available on Moodle or too large. Scan again to try them once more.',
    )


def test_result_that_arrives_while_the_window_closes_starts_nothing(window_with_courses, qtbot):
    page = window_with_courses.download_page
    page.start_btn.click()
    worker = page._download_worker
    # The result waits in the event queue.
    assert worker.wait(WAIT_MS)

    window_with_courses.close()
    let_qt_finish()

    assert page._phase == Phase.DOWNLOADING


def test_shortcuts_are_shown_only_while_they_work(window_with_courses):
    page = window_with_courses.download_page
    found = page.shortcuts.text()
    page._show_scan_error('No answer', is_full=False)
    after_an_error = page.shortcuts.text()
    page._show_scanning()

    assert found == f'F5 scans, {key_text("Ctrl+D")} starts the download'
    assert after_an_error == 'F5 scans'
    assert page.shortcuts.text() == ''


@pytest.fixture
def page_with_two_posts(qtbot, fake_moodle, workdir):
    Forum(fake_moodle, posts=2)
    write_config(workdir, fake_moodle, download_forums=True)
    main_window = MainWindow(make_opts(workdir))
    qtbot.addWidget(main_window)
    main_window.show()
    wait_for(qtbot, main_window.download_page, '6 files to download')
    yield main_window.download_page
    main_window.close()


def tick(page, names: set[str]) -> None:
    model = page._preview_model
    for row in range(model.rowCount()):
        if model.file_row(row).name in names:
            model.setData(model.index(row, model.COL_SELECT), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)


def download_and_scan_again(page, qtbot) -> None:
    for run_button in (page.start_btn, page.scan_btn):
        run_button.click()
        qtbot.waitUntil(lambda: page.scan_btn.isVisible() and not page._workers.is_running, timeout=WAIT_MS)


FILES_OF_THE_OLDER_POST = {'1.pdf', '1.png', '[1] Unknown'}


def test_files_of_a_forum_that_were_skipped_this_time_are_shown_by_the_next_scan(page_with_two_posts, qtbot):
    page = page_with_two_posts
    tick(page, FILES_OF_THE_OLDER_POST)
    page.skip_bar.skip_btn.click()

    download_and_scan_again(page, qtbot)

    assert states_of_the_files(page) == dict.fromkeys(FILES_OF_THE_OLDER_POST, 'New')
    assert page.panel.headline.text() == '3 files to download'


def test_files_of_a_forum_that_are_always_skipped_stay_in_the_list_and_come_back(page_with_two_posts, qtbot):
    page = page_with_two_posts
    tick(page, FILES_OF_THE_OLDER_POST)
    page.skip_bar.always_skip_btn.click()
    download_and_scan_again(page, qtbot)
    after_the_download = states_of_the_files(page)

    for row in range(3):
        press_space_on_row(page, row, qtbot)
    download_and_scan_again(page, qtbot)

    assert after_the_download == dict.fromkeys(FILES_OF_THE_OLDER_POST, 'Always skipped')
    assert page.panel.headline.text() == 'No new files'
