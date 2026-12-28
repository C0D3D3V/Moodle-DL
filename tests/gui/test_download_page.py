"""The Download page: what a tick does, which actions a state offers, and what stays after the end."""

import json
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from werkzeug import Response  # noqa: E402

from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.dialogs.database_dialog import DatabaseManagementDialog  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.widgets.file_table import FILE_ROW_ROLE  # noqa: E402
from moodle_dl.gui.workers import DownloadWorker, FetchWorker, NotifyWorker  # noqa: E402
from moodle_dl.types import DownloadStatus, TaskState, TaskStatus  # noqa: E402
from tests.conftest import make_opts, write_config  # noqa: E402
from tests.fake_forum import Forum  # noqa: E402
from tests.fake_moodle import TOKEN, FakeMoodle, file_error, resource_module, section  # noqa: E402
from tests.gui.helpers import WAIT_MS, shot  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def page(window_with_courses):
    return window_with_courses.download_page


def usable_buttons(page) -> set[str]:
    buttons = (page.cancel_btn, page.scan_btn, page.start_btn, page.skip_selected_btn, page.always_skip_selected_btn)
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
    hint_before = page.skip_hint.text()
    buttons_before = usable_buttons(page)

    press_space_on_row(page, 0, qtbot)
    with_one = (page.skip_hint.text(), usable_buttons(page) - buttons_before)
    press_space_on_row(page, 1, qtbot)
    with_two = usable_buttons(page) - buttons_before
    shot(page.window(), 'download-two-files-ticked')
    press_space_on_row(page, 0, qtbot)
    press_space_on_row(page, 1, qtbot)

    header = page._preview_model.headerData(0, Qt.Orientation.Horizontal)
    assert header == 'Skip?'
    assert hint_before == 'All files in this list are downloaded. Tick the ones you want to skip.'
    assert buttons_before == {'Scan again', 'Start download'}
    assert with_one[0].startswith('1 file is ticked. Choose: skip it only this time, or always.')
    assert with_one[1] == {'Skip 1 file this time', 'Always skip 1 file'}
    assert with_two == {'Skip 2 files this time', 'Always skip 2 files'}
    assert page.skip_hint.text() == hint_before
    assert usable_buttons(page) == buttons_before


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
    assert usable_buttons(page) == {'Scan again'}


@pytest.fixture
def stalled_files(fake_moodle, monkeypatch):
    "Names of files that Moodle starts to send, but does not finish before the test ends."
    names = set()
    may_end = threading.Event()
    send_file = FakeMoodle._handle_file

    def send(site, request):
        if request.path.rpartition('/')[2] not in names:
            return send_file(site, request)

        def chunks():
            for _ in range(int(20 * WAIT_MS / 1000)):
                yield b'x' * 70_000
                if may_end.wait(0.05):
                    return

        return Response(chunks(), content_type='application/pdf', headers={'Content-Length': str(10**9)})

    monkeypatch.setattr(FakeMoodle, '_handle_file', send)
    yield names
    may_end.set()


@pytest.fixture
def held_notifications(monkeypatch):
    "The notifications are sent only after the test allows it."
    may_send = threading.Event()

    async def wait(worker):
        may_send.wait(WAIT_MS / 1000)
        worker.notify_finished.emit()

    monkeypatch.setattr(NotifyWorker, 'do_work', wait)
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
    assert announced[-1].startswith('All files are downloaded. Download complete. 2 succeeded, 0 failed.')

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
    actions = [model.index(row, model.COL_ACTION).data(FILE_ROW_ROLE).action for row in (0, 1)]
    assert actions == ['', 'Skip sheet.pdf']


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
    assert page.stats_label.text() == 'Download complete. 1 succeeded, 0 failed. 1 skipped.'
    assert told == []


def test_cancelled_download_says_what_is_done(page, qtbot, stalled_files, monkeypatch):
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


def test_failed_file_is_listed_with_its_reason(page, qtbot, fake_moodle, monkeypatch):
    told = []
    monkeypatch.setattr(
        'moodle_dl.gui.pages.download_page.tell', lambda _page, title, _text, details: told.append((title, details))
    )
    fake_moodle.file_errors['10/mod_resource/content/1/sheet.pdf'] = file_error('nopermissions', 'No permission')

    page.start_btn.click()
    wait_for(qtbot, page, 'Finished, but some files are missing')
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    shot(page.window(), 'download-one-failed')
    assert states_of_the_files(page) == {'intro.pdf': 'Done', 'sheet.pdf': 'Failed'}
    ((title, details),) = told
    assert title == 'Some files could not be downloaded'
    assert details.startswith('sheet.pdf: ')
    assert 'No permission' in details


def test_file_that_failed_before_the_cancel_keeps_its_reason(page, running_download, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.confirm', lambda *_, **__: True)
    failed, open_task = running_download
    failed.status.state, failed.status.error = TaskState.FAILED, ValueError('No permission')
    page._download_worker.download_service = page._download_service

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


def test_after_a_logout_a_new_scan_waits_for_the_old_download(page, qtbot, stalled_files, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: True)
    # The old download ignores the wish to stop until the test allows it.
    request_cancel = DownloadWorker.request_cancel
    monkeypatch.setattr(DownloadWorker, 'request_cancel', lambda _worker: None)
    scans = []
    start_scan = FetchWorker.start
    monkeypatch.setattr(FetchWorker, 'start', lambda worker: (scans.append(worker), start_scan(worker)))
    stalled_files.update({'intro.pdf', 'sheet.pdf'})
    window = page.window()
    page.start_btn.click()
    qtbot.waitUntil(lambda: set(states_of_the_files(page).values()) == {'Downloading'}, timeout=WAIT_MS)
    old_download = page._download_worker

    window.act_logout.trigger()
    rows_after_the_logout = page.table_view.model().rowCount()
    window.config.set_tokens(TOKEN, None)
    window._on_login_success()
    window.act_download.trigger()
    headline_while_waiting = page.panel.headline.text()
    shot(window, 'download-waiting-for-the-last-run')
    scans_while_waiting = len(scans)
    request_cancel(old_download)
    qtbot.waitUntil(page.start_btn.isEnabled, timeout=WAIT_MS)

    assert rows_after_the_logout == 0
    assert headline_while_waiting == 'The last run is still ending...'
    assert scans_while_waiting == 0
    assert len(scans) == 1
    assert old_download.isFinished()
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
    qtbot.wait(50)

    assert page._preview_model.rowCount() == 0
    assert page.panel.headline.text() == 'Ready to look for new files'


@pytest.mark.parametrize('change', ['course options', 'missing files'])
def test_changes_in_a_dialog_lead_to_a_new_scan_after_a_download(page, qtbot, monkeypatch, workdir, change):
    monkeypatch.setattr('moodle_dl.gui.dialogs.database_dialog.confirm', lambda *_, **__: True)
    window = page.window()
    page.start_btn.click()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    if change == 'missing files':
        next(workdir.rglob('sheet.pdf')).unlink()

        def tick_and_download_again(dialog):
            qtbot.waitUntil(lambda: dialog.tree.topLevelItemCount() == 1, timeout=WAIT_MS)
            dialog.tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
            dialog.delete_btn.click()
            qtbot.waitUntil(dialog.refresh_btn.isEnabled, timeout=WAIT_MS)
            dialog.close()

        monkeypatch.setattr(DatabaseManagementDialog, 'exec', tick_and_download_again)
        window.act_manage_db.trigger()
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
        ({'course_filter_mode': 'whitelist', 'download_course_ids': []}, 'No course is chosen'),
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


@pytest.mark.parametrize('size', [(640, 460), (800, 600), (1080, 720)], ids=str)
def test_list_stays_in_place_when_a_file_is_ticked(german, page, qtbot, size):
    page.window().resize(*size)
    qtbot.wait(100)
    table = page.table_view
    before = table.mapTo(page.window(), table.rect().topLeft())

    press_space_on_row(page, 0, qtbot)
    qtbot.wait(100)

    assert table.mapTo(page.window(), table.rect().topLeft()) == before


def test_hint_does_not_say_that_skipped_files_are_downloaded(page, qtbot):
    press_space_on_row(page, 0, qtbot)
    page.always_skip_selected_btn.click()
    with_one_skipped = page.skip_hint.text()
    press_space_on_row(page, 1, qtbot)
    page.always_skip_selected_btn.click()
    with_all_skipped = page.skip_hint.text()
    shot(page.window(), 'download-all-always-skipped')

    tooltip = page._preview_model.index(0, 0).data(Qt.ItemDataRole.ToolTipRole)
    assert with_one_skipped.startswith('All files are downloaded, except the crossed out ones.')
    assert with_all_skipped.startswith('All files in this list are always skipped.')
    assert tooltip == 'Stop skipping intro.pdf'
    assert page.skip_selected_btn.toolTip() == 'The next scan shows the file again.'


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


def test_full_scan_finds_what_a_scan_leaves_out_and_the_next_scan_is_normal(qtbot, fake_moodle, workdir, extents):
    forum = Forum(fake_moodle, posts=2)
    write_config(workdir, fake_moodle, download_forums=True)
    main_window = MainWindow(make_opts(workdir))
    qtbot.addWidget(main_window)
    main_window.show()
    page = main_window.download_page
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)
    page.start_btn.click()
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)
    # Older than what is saved, like a post that an older version missed.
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
    keeps_the_focus = page.panel.hasFocus() and page.full_scan_bar.isHidden()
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


def test_flag_full_sync_counts_only_for_the_first_scan(qtbot, fake_moodle, workdir, extents):
    Forum(fake_moodle, posts=1)
    write_config(workdir, fake_moodle, download_forums=True)
    main_window = MainWindow(make_opts(workdir, '--full-sync'))
    qtbot.addWidget(main_window)
    main_window.show()
    page = main_window.download_page
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)

    page.scan_btn.click()
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)

    assert extents == [True, False]


def test_full_scan_that_became_outdated_is_repeated_as_a_full_scan(window_with_courses, qtbot, extents):
    page = window_with_courses.download_page
    page.full_scan_btn.click()
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)

    window_with_courses.act_settings.trigger()
    page.invalidate()
    window_with_courses.act_download.trigger()
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)

    assert extents == [True, True]


@pytest.mark.parametrize(
    ('options', 'expected', 'is_usable'),
    [
        ({'download_forums': False}, 'so there is nothing to read again', False),
        ({'download_forums': True}, 'Reads all forums again, also old posts. Calendars are switched off.', True),
        (
            {'download_forums': False, 'download_calendars': True},
            'Reads all calendars again, also old events. Forums are switched off.',
            True,
        ),
        ({'download_forums': True, 'download_calendars': True}, 'Reads all forums and calendars again', True),
    ],
    ids=['nothing', 'forums', 'calendars', 'both'],
)
def test_page_says_what_a_full_scan_reads(window_with_courses, options, expected, is_usable):
    page = window_with_courses.download_page
    window_with_courses.act_settings.trigger()
    for name, value in options.items():
        window_with_courses.config.set_property(name, value)

    window_with_courses.act_download.trigger()

    assert expected in page.full_scan_hint.text()
    assert ('Submissions and lessons are left out.' in page.full_scan_hint.text()) is is_usable
    assert page.full_scan_btn.accessibleDescription() == page.full_scan_hint.text()
    assert page.full_scan_btn.isEnabled() is is_usable
