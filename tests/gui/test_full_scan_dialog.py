"""The window of "Full scan..." also cleans saved quizzes and lessons, with the scan or without it."""

import os
import stat
import threading

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton  # noqa: E402

from moodle_dl.core import improving_pages  # noqa: E402
from moodle_dl.core.run_lock import run_lock  # noqa: E402
from moodle_dl.core.session import Session  # noqa: E402
from moodle_dl.gui.dialogs import confirm, full_scan  # noqa: E402
from moodle_dl.gui.dialogs.full_scan import FullScanDialog  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.workers import AsyncWorker, FetchWorker  # noqa: E402
from moodle_dl.moodle.old_pages import PageKind, read_kind_of_page  # noqa: E402
from tests.conftest import load_configured, make_opts, sync  # noqa: E402
from tests.fake_moodle import resource_module, section  # noqa: E402
from tests.fake_quiz import REVIEW, add_quiz, attempt  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402
from tests.old_pages import make_old_page  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def extents(monkeypatch):
    "Whether each scan that was started is a full one"
    scans = []
    start = FetchWorker.start

    def remember_and_start(worker):
        scans.append(worker.opts.full_sync)
        start(worker)

    monkeypatch.setattr(FetchWorker, 'start', remember_and_start)
    return scans


@pytest.fixture
def old_pages(workdir, fake_moodle):
    "Three pages of an old version, and a file that is new since"
    quiz = {'id': 602, 'name': 'Quiz', 'modname': 'quiz'}
    fake_moodle.add_course(101, 'Algebra', [section(11, 'Week 1', [quiz])])
    add_quiz(fake_moodle, *(attempt(number, 'finished') for number in (1, 2, 3)))
    fake_moodle.ws[REVIEW] = {'questions': [{'slot': 1, 'number': 1, 'html': '<p>Text</p>'}]}
    sync(*load_configured(workdir, fake_moodle, download_quizzes=True, download_forums=True))
    pages = sorted(workdir.rglob('Quiz (attempt*.html'))
    for page in pages:
        page.write_bytes(make_old_page(b'<p>Text</p>\n'))
    url = fake_moodle.add_file('9/mod_resource/content/1/new.pdf', b'new')
    module = resource_module(701, 'New', url, 'new.pdf', 3, 1)
    fake_moodle.add_course(101, 'Algebra', [section(11, 'Week 1', [quiz, module])])
    return pages


@pytest.fixture
def page(workdir, old_pages, extents, qtbot):
    "After the first scan, which has found one file"
    window = MainWindow(make_opts(workdir))
    qtbot.addWidget(window)
    window.resize(800, 600)
    window.show()
    download_page = window.download_page
    qtbot.waitUntil(
        lambda: download_page.start_btn.isVisible() and not download_page._workers.is_running, timeout=WAIT_MS
    )
    extents.clear()
    return download_page


@pytest.fixture
def open_dialog(page, qtbot, monkeypatch):
    "@return: A function that presses the button and hands the open dialog to another one after the count"

    def open_and(act, waits_for_the_count=True):
        seen = []

        def exec_dialog(dialog):
            seen.append(dialog)
            dialog.show()
            if waits_for_the_count:
                qtbot.waitUntil(lambda: not dialog._workers.is_running, timeout=WAIT_MS)
                let_qt_finish()
            act(dialog)
            qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=WAIT_MS)
            return dialog.result()

        monkeypatch.setattr(FullScanDialog, 'exec', exec_dialog)
        page.full_scan_btn.setFocus()
        page.full_scan_btn.click()
        assert len(seen) == 1

    return open_and


def kinds(pages):
    return [read_kind_of_page(path) for path in pages]


OLD, CLEAN = [PageKind.OLD] * 3, [PageKind.OTHER] * 3


def test_box_is_off_and_without_a_tick_no_file_changes(page, old_pages, open_dialog, extents, qtbot):
    def look_and_cancel(dialog):
        assert dialog.clean_box.isEnabled()
        assert not dialog.clean_box.isChecked()
        assert not dialog.clean_btn.isEnabled()
        assert dialog.clean_box.accessibleDescription().startswith('3 saved pages from older versions load scripts')
        dialog.clean_box.click()
        assert dialog.clean_btn.isEnabled()
        dialog.keep_btn.click()

    open_dialog(look_and_cancel)
    assert (kinds(old_pages), extents) == (OLD, [])

    def start_without_a_tick(dialog):
        assert not dialog.clean_box.isChecked()
        dialog.scan_btn.click()

    open_dialog(start_without_a_tick)
    qtbot.waitUntil(lambda: page.start_btn.isVisible() and not page._workers.is_running, timeout=WAIT_MS)
    assert (kinds(old_pages), extents, page.pages_message.isHidden()) == (OLD, [True], True)


def test_cleaning_without_a_scan_asks_moodle_nothing_and_keeps_the_list(
    page, old_pages, open_dialog, extents, fake_moodle
):
    page._preview_model.setData(page._preview_model.index(0, 0), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    ticks = page._preview_model.selected_rows()
    fake_moodle.calls.clear()

    def clean(dialog):
        dialog.clean_box.click()
        shot(dialog, 'full-scan-clean')
        dialog.clean_btn.click()

    open_dialog(clean)

    assert (kinds(old_pages), extents, fake_moodle.calls) == (CLEAN, [], [])
    assert page.pages_message.text() == '3 saved pages are clean now.'
    assert page.pages_message.level == 'success'
    assert page.start_btn.isVisible()
    assert ticks == page._preview_model.selected_rows() == {0}
    shot(page.window(), 'pages-cleaned')


def test_cleaning_works_after_the_login_has_expired(page, old_pages, open_dialog, fake_moodle, qtbot):
    fake_moodle.expire_login()
    page.scan_btn.click()
    qtbot.waitUntil(page.login_needed_message.isVisible, timeout=WAIT_MS)

    open_dialog(lambda dialog: (dialog.clean_box.click(), dialog.clean_btn.click()))

    assert kinds(old_pages) == CLEAN


def test_scan_with_the_tick_cleans_first_and_the_message_goes_with_the_next_scan(
    page, old_pages, open_dialog, extents, qtbot
):
    open_dialog(lambda dialog: (dialog.clean_box.click(), dialog.scan_btn.click()))

    assert kinds(old_pages) == CLEAN
    assert extents == [True]
    assert page.pages_message.isVisible()
    qtbot.waitUntil(lambda: page.start_btn.isVisible() and not page._workers.is_running, timeout=WAIT_MS)
    assert page._preview_model.rowCount() == 1
    assert page.pages_message.isVisible()
    page.scan_btn.click()
    assert page.pages_message.isHidden()


@pytest.fixture
def cleaning_in_steps(monkeypatch):
    "Each page waits until the test lets it go on."
    go_on = threading.Semaphore(0)
    improve = improving_pages._improve

    def wait_and_improve(*args):
        assert go_on.acquire(timeout=WAIT_MS / 1000)
        improve(*args)

    monkeypatch.setattr(improving_pages, '_improve', wait_and_improve)
    yield go_on
    go_on.release(100)


@pytest.mark.parametrize('button', ['clean_btn', 'scan_btn'])
def test_stop_finishes_the_page_in_work_and_starts_no_scan(
    page, old_pages, open_dialog, extents, cleaning_in_steps, qtbot, button
):
    def clean_and_stop(dialog):
        dialog.clean_box.click()
        getattr(dialog, button).click()
        cleaning_in_steps.release()
        qtbot.waitUntil(lambda: '1 of 3 done' in dialog.message.text(), timeout=WAIT_MS)
        assert dialog.focusWidget() is dialog.keep_btn
        assert dialog.keep_btn.text() == 'Stop cleaning'
        assert not any(control.isEnabled() for control in (dialog.clean_box, dialog.clean_btn, dialog.scan_btn))
        shot(dialog, 'full-scan-cleaning')
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        assert dialog.isVisible()
        cleaning_in_steps.release()

    open_dialog(clean_and_stop)

    assert sorted(kind.name for kind in kinds(old_pages)) == ['OLD', 'OTHER', 'OTHER']
    assert extents == []
    assert page.pages_message.text() == (
        '2 saved pages are clean now. You stopped. 1 page is not clean yet. "Full scan..." offers it again.'
    )
    assert page.pages_message.level == 'warning'


def test_stop_before_the_first_page_names_all_pages(page, old_pages, open_dialog, monkeypatch):
    may_search = threading.Event()
    find = improving_pages.find_old_pages

    def wait_and_find(*args):
        assert may_search.wait(WAIT_MS / 1000)
        return find(*args)

    def clean_and_stop(dialog):
        monkeypatch.setattr(improving_pages, 'find_old_pages', wait_and_find)
        dialog.clean_box.click()
        dialog.clean_btn.click()
        dialog.keep_btn.click()
        may_search.set()

    open_dialog(clean_and_stop)

    assert kinds(old_pages) == OLD
    assert page.pages_message.text() == ('You stopped. 3 pages are not clean yet. "Full scan..." offers them again.')
    assert page.pages_message.level == 'warning'


def test_pages_that_can_not_be_cleaned_are_counted(page, old_pages, open_dialog):
    old_pages[0].write_bytes(old_pages[0].read_bytes() + b'<p>mine</p>')
    old_pages[1].chmod(stat.S_IREAD)
    if os.access(old_pages[1], os.W_OK):
        pytest.skip('This user may write everywhere')

    open_dialog(lambda dialog: (dialog.clean_box.click(), dialog.clean_btn.click()))
    old_pages[1].chmod(stat.S_IREAD | stat.S_IWRITE)

    assert page.pages_message.text() == (
        '1 saved page is clean now. 1 page stays as it is, because its beginning or end was changed. It can'
        ' still load scripts from other servers. 1 page could not be changed. Perhaps it is open in another'
        ' program or write protected. Close it and press "Full scan..."'
        ' again. The log has the names.'
    )
    assert page.pages_message.level == 'warning'


def test_nothing_to_clean_is_said(page, old_pages, open_dialog):
    for path in old_pages:
        path.unlink()

    def look(dialog):
        assert dialog.note.text() == 'Saved quizzes and lessons: nothing to clean.'
        assert dialog.note.isVisible()
        assert not dialog.clean_box.isVisible()
        assert dialog.clean_btn.isHidden()
        assert dialog.scan_btn.isEnabled()
        dialog.keep_btn.click()

    open_dialog(look)
    assert page.pages_message.isHidden()


@pytest.mark.parametrize(
    ('number', 'sentence'),
    [
        (
            1,
            '1 page stays as it is, because its beginning or end was changed.'
            ' It can still load scripts from other servers.',
        ),
        (
            3,
            '3 pages stay as they are, because their beginning or end was changed.'
            ' They can still load scripts from other servers.',
        ),
    ],
)
def test_changed_pages_are_named_if_there_is_nothing_else(old_pages, open_dialog, monkeypatch, number, sentence):
    read = []
    monkeypatch.setattr(full_scan, 'announce', lambda _widget, text: read.append(text))
    for path in old_pages[:number]:
        path.write_bytes(path.read_bytes() + b'<p>mine</p>')
    for path in old_pages[number:]:
        path.unlink()

    def look(dialog):
        assert dialog.note.text() == (f'Saved quizzes and lessons: nothing to clean. {sentence} The log has the names.')
        assert read == [dialog.note.text()]
        assert dialog.clean_btn.isHidden()
        shot(dialog, 'full-scan-changed-pages')
        dialog.keep_btn.click()

    open_dialog(look)


def test_pages_that_can_not_be_counted_do_not_stop_the_scan(page, open_dialog, extents, monkeypatch):
    def fail(*_args):
        raise OSError(5, 'The drive is gone')

    monkeypatch.setattr('moodle_dl.gui.workers.find_old_pages', fail)

    def look(dialog):
        assert dialog.note.text().startswith('The saved quizzes and lessons could not be checked: ')
        assert 'The drive is gone' in dialog.note.text()
        dialog.scan_btn.click()

    open_dialog(look)
    assert extents == [True]


def test_folder_that_has_moved_is_scanned_first(open_dialog, monkeypatch):
    monkeypatch.setattr(improving_pages, 'are_paths_settled', lambda _session: False)

    def look(dialog):
        assert dialog.note.text().endswith('can be cleaned after the next scan, because your folder has moved.')
        assert dialog.clean_btn.isHidden()
        dialog.keep_btn.click()

    open_dialog(look)


def test_scan_starts_while_the_pages_are_still_counted(page, old_pages, open_dialog, extents):
    def start(dialog):
        assert dialog.clean_box.isVisible()
        assert not dialog.clean_box.isEnabled()
        assert not dialog.clean_btn.isEnabled()
        dialog.scan_btn.click()

    open_dialog(start, waits_for_the_count=False)

    assert (kinds(old_pages), extents) == (OLD, [True])


def test_dialog_that_closes_while_it_counts_says_nothing_later(page, open_dialog, qtbot):
    open_dialog(lambda dialog: dialog.close(), waits_for_the_count=False)
    qtbot.waitUntil(lambda: not AsyncWorker._running, timeout=WAIT_MS)
    let_qt_finish()

    assert page.pages_message.isHidden()


def test_window_that_closes_during_the_cleaning_is_no_crash(page, old_pages, open_dialog, cleaning_in_steps, qtbot):
    window = page.window()
    window._closes_without_question = True

    def clean_and_close_everything(dialog):
        dialog.clean_box.click()
        dialog.clean_btn.click()
        cleaning_in_steps.release()
        qtbot.waitUntil(lambda: '1 of 3 done' in dialog.message.text(), timeout=WAIT_MS)
        window.close()
        AsyncWorker.cancel_running()
        cleaning_in_steps.release()
        assert AsyncWorker.wait_for_running(WAIT_MS / 1000)
        dialog.hide()

    open_dialog(clean_and_close_everything)
    let_qt_finish()

    assert sorted(kind.name for kind in kinds(old_pages)) == ['OLD', 'OTHER', 'OTHER']


def test_nothing_changes_while_another_run_works(page, old_pages, open_dialog, extents, workdir, qtbot):
    session = Session(page.opts, page.config)

    def try_twice(dialog):
        dialog.clean_box.click()
        with run_lock(session):
            dialog.scan_btn.click()
            qtbot.waitUntil(lambda: dialog.message.level == 'warning', timeout=WAIT_MS)
        assert dialog.message.text() == (
            'Moodle-DL is working in this folder right now. Try again when it has finished. Nothing was changed.'
        )
        assert dialog.isVisible()
        assert dialog.clean_box.isChecked()
        assert dialog.focusWidget() is dialog.clean_box
        assert kinds(old_pages) == OLD
        assert extents == []
        assert dialog.keep_btn.text() == 'Cancel'
        dialog.clean_btn.click()

    open_dialog(try_twice)

    assert kinds(old_pages) == CLEAN


def test_cleaning_works_without_forums_and_calendars(page, old_pages, open_dialog, extents):
    page.config.set_property('download_forums', False)

    def clean(dialog):
        buttons = [button.text() for button in dialog.findChildren(QPushButton) if button.isVisible()]
        assert buttons == ['Close', 'Clean without a scan']
        assert dialog.accessibleName() == 'There is nothing to read again'
        dialog.clean_box.click()
        shot(dialog, 'full-scan-clean-only')
        dialog.clean_btn.click()

    open_dialog(clean)
    assert (kinds(old_pages), extents) == (CLEAN, [])

    def look(dialog):
        assert [button.text() for button in dialog.findChildren(QPushButton) if button.isVisible()] == ['Close']
        dialog.keep_btn.click()

    open_dialog(look)


def test_keys_and_what_is_read_out(page, open_dialog, monkeypatch, qtbot):
    read = []
    monkeypatch.setattr(full_scan, 'announce', lambda _widget, text: read.append(text))

    def look(dialog):
        assert dialog.focusWidget() is dialog.keep_btn
        assert dialog.keep_btn.isDefault()
        assert len(read) == 1
        assert read[0].startswith('Clean quizzes and lessons. 3 saved pages')
        dialog.clean_box.click()
        dialog.clean_box.setFocus()
        order = [dialog.clean_box]
        for _ in range(4):
            qtbot.keyClick(QApplication.focusWidget() or dialog.focusWidget(), Qt.Key.Key_Tab)
            order.append(dialog.focusWidget())
        info = dialog.findChild(QToolButton, 'info_clean_quizzes_and_lessons')
        assert order == [dialog.clean_box, info, dialog.keep_btn, dialog.clean_btn, dialog.scan_btn]
        assert info.accessibleName() == 'Info: Clean quizzes and lessons'
        dialog.keep_btn.click()

    open_dialog(look)


def test_everything_fits_into_a_small_window_with_large_german_letters(
    page, open_dialog, cleaning_in_steps, german, large_font, monkeypatch, qtbot
):
    monkeypatch.setattr(confirm, '_usable_height', lambda _dialog: 600)

    def assert_fits(dialog):
        let_qt_finish()
        assert dialog.width() <= 800
        assert dialog.height() <= 600
        assert pages_that_scroll_sideways(dialog) == []
        assert cut_off_texts(dialog) == []
        for button in dialog.findChildren(QPushButton):
            if button.isVisible() and button.parent() is dialog.buttons:
                assert button.visibleRegion().boundingRect() == button.rect()

    def look(dialog):
        assert dialog.clean_box.text() == 'Tests und Lektionen bereinigen'
        assert_fits(dialog)
        dialog.findChild(QToolButton, 'info_clean_quizzes_and_lessons').click()
        assert_fits(dialog)
        dialog.clean_box.click()
        dialog.clean_btn.click()
        assert dialog.keep_btn.text() == 'Bereinigen abbrechen'
        assert_fits(dialog)
        cleaning_in_steps.release(3)

    open_dialog(look)
