"""The student logs in at another address in the window, and the files in the folder are from the old one."""

import json
import sqlite3
import threading
from contextlib import closing

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl.core import moved_moodle  # noqa: E402
from moodle_dl.gui.dialogs import confirm  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.moodle.former_addresses import AddressChange  # noqa: E402
from moodle_dl.moved_database import change_address  # noqa: E402
from tests.conftest import load_configured, make_opts, sync, write_config  # noqa: E402
from tests.fake_moodle import TOKEN, moodle_error  # noqa: E402
from tests.gui.helpers import WAIT_MS, add_course, enter_password, let_qt_finish, open_ways, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402
from tests.moved_moodle import parse  # noqa: E402
from tests.waiting import LIMIT_SECONDS  # noqa: E402

pytestmark = pytest.mark.gui

OLD = 'https://moodle.old.example/'
FOLLOWED = 'Your Moodle has a new address now. Moodle-DL has adjusted to that, your files are unchanged.'


@pytest.fixture
def archive(workdir, fake_moodle):
    "The files are from the old address, where nobody answers any more."
    add_course(fake_moodle)
    sync(*load_configured(workdir, fake_moodle, userid=7))
    change_address(str(workdir / 'moodle_state.db'), AddressChange(parse(fake_moodle.base_url), parse(OLD)))
    write_config(workdir, fake_moodle, moodle_domain='moodle.old.example', use_http=False, token='old', userid=7)
    fake_moodle.downloads.clear()
    return workdir


@pytest.fixture
def questions(monkeypatch):
    "Presses the buttons with these names, one for each question, and collects the questions."
    answers, asked = [], []

    def press(dialog):
        dialog.show()
        let_qt_finish()
        asked.append((dialog.accessibleName(), dialog.accessibleDescription()))
        assert dialog.focusWidget().objectName() == 'keep'
        assert cut_off_texts(dialog) + pages_that_scroll_sideways(dialog) == []
        answer = answers.pop(0)
        if isinstance(answer, str):
            dialog.findChild(confirm.QWidget, answer).click()
        else:
            answer(dialog)
        return dialog.result()

    monkeypatch.setattr(confirm._MessageDialog, 'exec', press)
    yield answers, asked
    assert answers == []


@pytest.fixture
def window(qtbot, archive, monkeypatch):
    monkeypatch.setattr('moodle_dl.core.login._leads_to', lambda *_: False)
    window = MainWindow(make_opts(archive))
    qtbot.addWidget(window)
    window.resize(800, 600)
    window.show()
    qtbot.waitUntil(lambda: not window.download_page._workers.is_running, timeout=WAIT_MS)
    return window


def saved(archive):
    return json.loads((archive / 'config.json').read_text(encoding='utf-8'))


def log_in(window, qtbot, fake_moodle):
    page = window.login_page
    window.download_page.stop_work()
    window._show_page(window.PAGE_LOGIN)
    page._begin_anew(is_login_again=True)
    open_ways(page, qtbot, fake_moodle.base_url)
    enter_password(page, 'student', 'correct horse')


def wait_for_the_scan(qtbot, page):
    qtbot.waitUntil(lambda: page._phase is Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)


def sites_in(archive):
    with closing(sqlite3.connect(archive / 'moodle_state.db')) as connection:
        return {
            address.partition('/webservice')[0]
            for (address,) in connection.execute('SELECT content_fileurl FROM files')
        }


def test_a_yes_moves_the_files_with_the_next_scan(window, qtbot, archive, fake_moodle, questions):
    answers, asked = questions
    answers.append(
        lambda dialog: (shot(dialog, 'login-moodle-moved'), dialog.findChild(confirm.QWidget, 'has_moved').click())
    )

    log_in(window, qtbot, fake_moodle)
    wait_for_the_scan(qtbot, window.download_page)

    [(title, text)] = asked
    assert title == 'Has your Moodle moved?'
    assert text.startswith('The files in this folder are from moodle.old.example. Now you are logging in at ')
    assert 'already leads' not in text
    page = window.download_page
    assert FOLLOWED in page.panel.details.text()
    shot(window, 'moodle-followed')
    assert page._preview_model.rowCount() == 0
    assert sites_in(archive) == {fake_moodle.base_url.rstrip('/')}
    assert 'moodle_moved_from' not in saved(archive)
    assert not window.login_page.has_account_changed

    page.scan_btn.click()
    wait_for_the_scan(qtbot, page)
    assert FOLLOWED not in page.panel.details.text()


def test_the_sentence_about_the_move_and_the_hint_about_a_course_stand_together(
    window, qtbot, archive, fake_moodle, questions
):
    fake_moodle.add_course(999, 'Broken', [])
    fake_moodle.ws['core_course_get_contents'] = lambda form: (
        moodle_error('codingerror', 'Invalid availability text')
        if form['courseid'] == '999'
        else fake_moodle.course_contents[int(form['courseid'])]
    )
    questions[0].append('has_moved')

    log_in(window, qtbot, fake_moodle)
    wait_for_the_scan(qtbot, window.download_page)

    page = window.download_page
    assert page.panel.details.text() == (
        f'You have all files of the other courses and options that you ticked. {FOLLOWED}'
    )
    assert page.left_out_courses_message.isVisible()
    assert '"Broken"' in page.left_out_courses_message.text()
    shot(window, 'moodle-followed-and-course-left-out')


def press_escape(dialog):
    confirm.QDialog.keyPressEvent(
        dialog, confirm.QKeyEvent(confirm.QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    )


@pytest.mark.parametrize(
    'answer', ['keep', press_escape, lambda dialog: dialog.close()], ids=['button', 'Escape', 'close']
)
def test_who_does_not_decide_keeps_the_old_login(window, qtbot, archive, fake_moodle, questions, answer):
    before = saved(archive)
    questions[0].append(answer)

    log_in(window, qtbot, fake_moodle)
    qtbot.waitUntil(lambda: window.login_page.ways_step.news.text() == 'Nothing was changed.', timeout=WAIT_MS)

    assert saved(archive) == before
    assert sites_in(archive) == {OLD.rstrip('/')}


def test_another_moodle_leaves_the_archive_alone(window, qtbot, archive, fake_moodle, questions):
    answers, asked = questions
    answers.append('another_moodle')

    with qtbot.waitSignal(window.login_page.login_successful, timeout=WAIT_MS):
        log_in(window, qtbot, fake_moodle)

    assert len(asked) == 1
    assert saved(archive)['token'] == TOKEN
    assert 'moodle_moved_from' not in saved(archive)
    assert sites_in(archive) == {OLD.rstrip('/')}


def test_the_yes_survives_cookies_that_can_not_be_deleted(window, qtbot, archive, fake_moodle, questions, monkeypatch):
    answers, asked = questions
    tries = []

    def fail_once(*_):
        tries.append(1)
        if len(tries) == 1:
            raise PermissionError(13, 'Permission denied')

    monkeypatch.setattr('moodle_dl.core.login.remove_cookies_of', fail_once)
    answers += ['has_moved', 'do_it']

    log_in(window, qtbot, fake_moodle)
    wait_for_the_scan(qtbot, window.download_page)

    assert [title for title, _ in asked] == ['Has your Moodle moved?', 'You are not logged in yet']
    assert sites_in(archive) == {fake_moodle.base_url.rstrip('/')}


def test_a_failed_move_is_explained_and_the_next_scan_tries_again(
    window, qtbot, archive, fake_moodle, questions, monkeypatch
):
    def fail(*_):
        raise OSError(28, 'No space left on device')

    page = window.download_page
    questions[0].append('has_moved')
    with monkeypatch.context() as fault:
        fault.setattr(moved_moodle, 'change_address', fail)
        log_in(window, qtbot, fake_moodle)
        qtbot.waitUntil(lambda: 'new address yet' in page.panel.details.text(), timeout=WAIT_MS)

    assert page.panel.headline.text() == 'The scan did not work'
    details = page.panel.details.text()
    assert details.startswith(
        'Your files do not have the new address yet. Nothing was changed, and you stay logged in. '
    )
    assert 'is full. Free up space, then scan again.' in details
    assert page.empty_state.text() == 'Your files on this computer are not changed [Errno 28] No space left on device'
    shot(window, 'moodle-not-followed')
    assert saved(archive)['moodle_moved_from'] == OLD
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    page.scan_btn.click()
    wait_for_the_scan(qtbot, page)
    assert FOLLOWED in page.panel.details.text()


def test_after_a_stop_the_next_scan_still_tells_it(window, qtbot, archive, fake_moodle, questions, monkeypatch):
    page = window.download_page
    questions[0].append('has_moved')
    change = moved_moodle.change_address
    is_seen = []

    def change_and_look(*arguments):
        is_seen.append(True)
        stopped.wait(LIMIT_SECONDS)
        return change(*arguments)

    stopped = threading.Event()
    monkeypatch.setattr(moved_moodle, 'change_address', change_and_look)
    log_in(window, qtbot, fake_moodle)
    qtbot.waitUntil(lambda: page.panel.headline.text() == 'Your files are getting the new address...', timeout=WAIT_MS)
    qtbot.waitUntil(lambda: bool(is_seen), timeout=WAIT_MS)
    assert page.empty_state.text() == 'One moment Then the scan goes on by itself.'
    shot(window, 'moodle-being-followed')
    monkeypatch.setattr(page, '_is_second_click', lambda: False)
    page.stop_scan_btn.click()
    stopped.set()
    qtbot.waitUntil(lambda: page._has_followed_moodle and not page._workers.is_running, timeout=WAIT_MS)
    assert page.panel.headline.text() == 'You stopped the scan'

    page.scan_btn.click()
    wait_for_the_scan(qtbot, page)
    assert FOLLOWED in page.panel.details.text()


def test_the_question_fits_in_german_with_a_large_font(german, large_font, window, qtbot, fake_moodle, questions):
    answers, asked = questions

    def look(dialog):
        shot(dialog, 'login-moodle-moved-german')
        buttons = [dialog.findChild(confirm.QWidget, name) for name in ('keep', 'another_moodle', 'has_moved')]
        assert all(dialog.rect().contains(button.mapTo(dialog, button.rect().center())) for button in buttons)
        dialog.reject()

    answers.append(look)
    log_in(window, qtbot, fake_moodle)
    qtbot.waitUntil(lambda: bool(asked), timeout=WAIT_MS)

    assert asked[0][0] == 'Ist dein Moodle umgezogen?'
