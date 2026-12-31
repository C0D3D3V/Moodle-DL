"""A login that expires while the window works: the page Download says it, and after a new login it goes on."""

import json
import threading

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QDialog  # noqa: E402

from moodle_dl.core.site_check import SiteCheckKind  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.pages import download_page as download_page_module  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.gui.widgets.forms import TextLabel  # noqa: E402
from tests.conftest import make_opts, write_config  # noqa: E402
from tests.fake_moodle import add_course_with_two_files, moodle_error  # noqa: E402
from tests.gui.helpers import WAIT_MS, enter_password, let_qt_finish, shot, wait_for_the_login  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402
from tests.gui.test_login_ways import fail_check, fill_the_disk  # noqa: E402
from tests.moved_moodle import many_names  # noqa: E402

pytestmark = pytest.mark.gui

EXPIRED = 'Your login has expired. Log in again, then the scan continues.'
EXPIRED_IN_A_DOWNLOAD = 'Your login has expired. Log in again, then a new scan finds the files that failed.'


@pytest.fixture
def site(https_moodle):
    add_course_with_two_files(https_moodle, b'%PDF-1.4 x')
    return https_moodle


@pytest.fixture
def open_window(qtbot, workdir, site, monkeypatch):
    "Waits for the end of the first scan, with a list or with an error."
    told = []
    monkeypatch.setattr(download_page_module, 'tell', lambda _page, title, *_, **__: told.append(title))

    def open_it() -> MainWindow:
        write_config(workdir, site, use_http=False, userid=site.user_id, max_parallel_downloads=1)
        window = MainWindow(make_opts(workdir, '--skip-cert-verify'))
        window.told = told
        qtbot.addWidget(window)
        window.resize(800, 600)
        window.show()
        wait_for_the_end(window, qtbot)
        with qtbot.waitActive(window, timeout=WAIT_MS):
            window.activateWindow()
        return window

    return open_it


def wait_for_the_end(window, qtbot) -> None:
    page = window.download_page
    qtbot.waitUntil(lambda: not page.scan_btn.isHidden() and not page._workers.is_running, timeout=WAIT_MS)
    let_qt_finish()


def log_in_again(window, qtbot, site) -> None:
    window.download_page.login_needed_message.new_login_btn.click()
    wait_for_the_login(window.login_page, qtbot)
    enter_password(window.login_page, site.username, site.password)


def saved_files(workdir) -> set[str]:
    return {path.name for path in workdir.rglob('*.pdf')}


def test_a_scan_with_an_expired_login_leads_to_a_new_one_and_goes_on(open_window, qtbot, site):
    site.expire_login()
    window = open_window()
    page = window.download_page
    shown = (
        page.login_needed_message.text(),
        page.login_needed_message.level,
        page.login_needed_message.new_login_btn.isVisible(),
    )
    headline = page.panel.headline.text()
    kinds = page.login_needed_message.new_login_btn.property('kind'), page.scan_btn.property('kind')

    log_in_again(window, qtbot, site)
    qtbot.waitUntil(lambda: page._phase == Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)

    assert shown == (EXPIRED, 'error', True)
    assert headline == 'The scan did not work'
    assert kinds == ('primary', '')
    assert window.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD
    assert page.login_message.text() == 'You are logged in again.'
    assert page.login_needed_message.isHidden()
    assert page._preview_model.rowCount() == 2


@pytest.mark.parametrize('was_focused', [True, False])
def test_the_button_gets_the_focus_only_from_the_run(open_window, qtbot, site, was_focused):
    window = open_window()
    page = window.download_page
    site.expire_login()

    entry = next(entry for entry in window.navigation.findChildren(QAbstractButton) if entry.isVisible())
    (page.scan_btn if was_focused else entry).setFocus()
    before = window.focusWidget()
    page.scan_btn.click()
    wait_for_the_end(window, qtbot)

    assert window.focusWidget() is (page.login_needed_message.new_login_btn if was_focused else entry)
    assert before is (page.scan_btn if was_focused else entry)


def test_a_full_scan_goes_on_as_a_full_scan(open_window, qtbot, site, monkeypatch):
    window = open_window()
    page = window.download_page
    site.expire_login()
    page._scan_for_the_user(is_full=True)
    wait_for_the_end(window, qtbot)
    headline = page.panel.headline.text()
    started = []
    monkeypatch.setattr(page, '_scan', lambda is_full: started.append(is_full))

    log_in_again(window, qtbot, site)
    qtbot.waitUntil(lambda: bool(started), timeout=WAIT_MS)

    assert headline == 'The full scan did not work'
    assert started == [True]


def test_a_download_with_an_expired_login_keeps_what_arrived_and_goes_on(open_window, qtbot, site, workdir):
    window = open_window()
    page = window.download_page
    site.expires_before = 'stalled.pdf'

    page.start_btn.click()
    wait_for_the_end(window, qtbot)
    first_files, rows = saved_files(workdir), page._task_model.rowCount()
    message, kind = page.login_needed_message.text(), page.scan_btn.property('kind')
    details = page.panel.details.text()
    log_in_again(window, qtbot, site)
    qtbot.waitUntil(lambda: page._phase == Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)
    found = [file.content_filename for _, file in page._preview_model.entries()]
    page.start_btn.click()
    wait_for_the_end(window, qtbot)

    assert (message, kind, rows) == (EXPIRED_IN_A_DOWNLOAD, '', 2)
    assert details == '1 downloaded. 1 failed.'
    assert first_files == {'done.pdf'}
    # The page says it already.
    assert window.told == []
    assert found == ['stalled.pdf']
    assert saved_files(workdir) == {'done.pdf', 'stalled.pdf'}


def test_a_login_while_the_news_are_sent_starts_the_scan(open_window, qtbot, site, monkeypatch):
    window = open_window()
    page = window.download_page
    is_sending, may_end = threading.Event(), threading.Event()

    def send_slowly(*_) -> None:
        is_sending.set()
        may_end.wait(WAIT_MS / 1000)

    monkeypatch.setattr('moodle_dl.gui.workers.send_news', send_slowly)
    site.expires_before = 'stalled.pdf'
    page.start_btn.click()
    try:
        qtbot.waitUntil(lambda: is_sending.is_set() and page.login_needed_message.isVisible(), timeout=WAIT_MS)
        log_in_again(window, qtbot, site)
        qtbot.waitUntil(lambda: page.login_message.isVisible(), timeout=WAIT_MS)
    finally:
        may_end.set()
    qtbot.waitUntil(lambda: page._phase in (Phase.PREVIEW, Phase.DONE), timeout=WAIT_MS)

    assert page._phase == Phase.PREVIEW
    assert [file.content_filename for _, file in page._preview_model.entries()] == ['stalled.pdf']


@pytest.mark.parametrize('are_courses_shown', [True, False])
def test_the_page_courses_leads_to_the_new_login_too(open_window, qtbot, site, are_courses_shown):
    window = open_window()
    courses, download = window.config_page, window.download_page
    if are_courses_shown:
        window.act_config.trigger()
        qtbot.waitUntil(lambda: courses._courses_loaded, timeout=WAIT_MS)
        site.expire_login()
        courses.fetch_btn.click()
    else:
        site.expire_login()
        window.act_config.trigger()
    message = courses.login_needed_message
    qtbot.waitUntil(message.isVisible, timeout=WAIT_MS)
    text, rows = message.text(), len(courses._course_rows)
    main_buttons = [
        button
        for button in courses.findChildren(QAbstractButton)
        if button.isVisible() and button.property('kind') == 'primary' and button is not courses.save_btn
    ]
    shot(window, f'courses-login-expired-{are_courses_shown}')
    problems = cut_off_texts(window) + pages_that_scroll_sideways(window)

    message.new_login_btn.click()
    wait_for_the_login(window.login_page, qtbot)
    enter_password(window.login_page, site.username, site.password)
    qtbot.waitUntil(download.login_message.isVisible, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: download._phase == Phase.PREVIEW and not download._workers.is_running, timeout=WAIT_MS)

    assert text == EXPIRED
    assert (rows > 0) is are_courses_shown
    assert main_buttons == [message.new_login_btn]
    assert problems == []
    assert window.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD
    assert download.login_message.text() == 'You are logged in again.'
    assert message.isHidden()


def test_a_login_from_the_courses_during_a_download_leads_to_a_scan(open_window, qtbot, site, workdir, monkeypatch):
    window = open_window()
    courses, download = window.config_page, window.download_page
    has_begun, may_go_on = threading.Event(), threading.Event()
    handle_file = site._handle_file

    def hold_first_file(request):
        answer = handle_file(request)
        if not has_begun.is_set():
            has_begun.set()
            may_go_on.wait(WAIT_MS / 1000)
        return answer

    monkeypatch.setattr(site, '_handle_file', hold_first_file)
    reported = []
    monkeypatch.setattr('moodle_dl.gui.workers.send_news', lambda _services, _database, failed: reported.append(failed))
    monkeypatch.setattr('moodle_dl.gui.workers.report_failed_run', lambda _services, error: reported.append(error))
    download.start_btn.click()
    try:
        qtbot.waitUntil(has_begun.is_set, timeout=WAIT_MS)
        site.expire_login()
        window.act_config.trigger()
        qtbot.waitUntil(courses.login_needed_message.isVisible, timeout=WAIT_MS)
        courses.login_needed_message.new_login_btn.click()
        wait_for_the_login(window.login_page, qtbot)
        enter_password(window.login_page, site.username, site.password)
        qtbot.waitUntil(download.login_message.isVisible, timeout=WAIT_MS)
        phase = download._phase
    finally:
        may_go_on.set()
    qtbot.waitUntil(lambda: download._phase in (Phase.PREVIEW, Phase.DONE), timeout=WAIT_MS)

    assert phase == Phase.DOWNLOADING
    assert download._phase == Phase.PREVIEW
    # What had begun before the end of the login still arrives.
    assert len(saved_files(workdir)) == 1
    assert download._preview_model.rowCount() == 1
    assert window.told == []
    assert reported == [[]]
    assert download.login_message.text() == 'You are logged in again.'
    assert download.login_needed_message.isHidden()


@pytest.mark.parametrize('code', ['sitemaintenance', 'sitepolicynotagreed', 'accessexception'])
def test_another_problem_offers_no_new_login(open_window, site, code):
    for function in list(site.ws):
        site.ws[function] = moodle_error(code, 'No')

    page = open_window().download_page

    assert page.panel.headline.text() == 'The scan did not work'
    assert page.login_needed_message.isHidden()
    assert not page.login_needed_message.new_login_btn.isVisible()


def test_back_from_the_login_during_a_check_leaves_everything_usable(open_window, qtbot, site, monkeypatch, workdir):
    site.expire_login()
    window = open_window()
    before = (workdir / 'config.json').read_bytes()
    login = window.login_page
    with monkeypatch.context() as patch:
        fail_check(patch, SiteCheckKind.NOT_REACHABLE)
        window.download_page.login_needed_message.new_login_btn.click()
        wait_for_the_login(login, qtbot)
    login.address_step.continue_btn.click()
    qtbot.keyClick(window.focusWidget(), Qt.Key.Key_Escape)
    login.address_step.back_to_files_btn.click()
    wait_for_the_login(login, qtbot)

    page = window.download_page
    assert window.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD
    assert page.login_needed_message.text() == EXPIRED
    assert (workdir / 'config.json').read_bytes() == before
    log_in_again(window, qtbot, site)
    qtbot.waitUntil(lambda: page._phase == Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)


@pytest.mark.parametrize('is_first_save_broken', [True, False])
def test_another_account_leads_to_the_courses_and_forgets_the_list(
    open_window, qtbot, site, monkeypatch, workdir, is_first_save_broken
):
    monkeypatch.setattr(QDialog, 'exec', lambda _dialog: QDialog.DialogCode.Accepted)
    window = open_window()
    page, own_id = window.download_page, site.user_id
    site.expires_before = 'stalled.pdf'
    page.start_btn.click()
    wait_for_the_end(window, qtbot)

    site.user_id = own_id + 1
    if is_first_save_broken:
        with monkeypatch.context() as patch:
            fill_the_disk(site, patch)
            log_in_again(window, qtbot, site)
            wait_for_the_login(window.login_page, qtbot)
        site.user_id = own_id
        enter_password(window.login_page, site.username, site.password)
    else:
        log_in_again(window, qtbot, site)
    qtbot.waitUntil(lambda: window.stack.currentIndex() != MainWindow.PAGE_LOGIN, timeout=WAIT_MS)
    let_qt_finish()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    is_same_account = is_first_save_broken
    assert (saved['token'], saved['userid']) == (site.token, site.user_id)
    expected = MainWindow.PAGE_DOWNLOAD if is_same_account else MainWindow.PAGE_CONFIG
    assert window.stack.currentIndex() == expected
    assert page._task_model.rowCount() == 0
    assert page.login_needed_message.isHidden()
    for slot in (page._workers, window.config_page._workers):
        qtbot.waitUntil(lambda slot=slot: not slot.is_running, timeout=WAIT_MS)


@pytest.mark.parametrize('font', ['normal', 'large'])
@pytest.mark.parametrize('language', ['english', 'german'])
def test_the_message_fits_into_a_small_window(request, qtbot, site, language, font):
    if language == 'german':
        request.getfixturevalue('german')
    if font == 'large':
        request.getfixturevalue('large_font')
    window = request.getfixturevalue('open_window')()
    site.expires_before = 'stalled.pdf'
    page = window.download_page

    page.start_btn.click()
    wait_for_the_end(window, qtbot)
    shot(window, f'download-login-expired-{language}-{font}')
    problems = cut_off_texts(window) + pages_that_scroll_sideways(window)
    page.scan_btn.click()
    wait_for_the_end(window, qtbot)
    shot(window, f'scan-login-expired-{language}-{font}')

    assert problems + cut_off_texts(window) + pages_that_scroll_sideways(window) == []


# --- The Moodle leads to another address ---

OLD, NEW, UNENCRYPTED = (
    'https://moodle.uni.example:{https_port}',
    'https://learn.uni.example:{https_port}',
    'http://moodle.uni.example:{http_port}',
)


@pytest.fixture
def names(monkeypatch):
    with many_names(monkeypatch) as names:
        for template in (OLD, NEW, UNENCRYPTED):
            add_course_with_two_files(names.add_moodle(names.address(template)), b'%PDF-1.4 x')
        yield names


@pytest.fixture
def open_window_of_the_old_address(qtbot, workdir, names, monkeypatch):
    told = []
    monkeypatch.setattr(download_page_module, 'tell', lambda _page, title, advice, **_: told.append((title, advice)))

    def open_it(target: str = '') -> MainWindow:
        old = names.site_of[names.address(OLD)]
        if target:
            names.target_of = {names.address(OLD): names.address(target)}
        write_config(workdir, old, use_http=False, userid=old.user_id, max_parallel_downloads=1)
        window = MainWindow(make_opts(workdir, '--skip-cert-verify'))
        window.told = told
        qtbot.addWidget(window)
        window.resize(800, 600)
        window.show()
        wait_for_the_end(window, qtbot)
        return window

    return open_it


def test_a_moodle_that_has_moved_is_named_and_a_login_there_goes_on(
    open_window_of_the_old_address, qtbot, names, workdir
):
    window = open_window_of_the_old_address(NEW)
    page, login = window.download_page, window.login_page
    new = names.site_of[names.address(NEW)]
    message = page.login_needed_message.text()
    requests_before = list(new.requests)

    page.login_needed_message.new_login_btn.click()
    wait_for_the_login(login, qtbot)
    reason = [label.text() for label in login.ways_step.findChildren(TextLabel)]
    warning = login.ways_step.address_warning.text()
    # No question whether it is another account: the test would wait for an answer.
    enter_password(login, new.username, new.password)
    qtbot.waitUntil(lambda: page._phase == Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)

    moved = f'Your Moodle is now probably at {new.domain}. Nothing was sent there.'
    assert message == f'{moved} Log in again and check the address, then the scan continues.'
    # The page names the address once.
    assert 'Your files and settings stay.' in reason
    assert warning == f'{moved} Go on only if you know this address.'
    assert [text for text in reason if new.domain in text] == [new.domain, warning]
    assert requests_before == []
    assert page._preview_model.rowCount() == 2
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['moodle_domain'] == new.domain


def test_files_that_lead_elsewhere_are_failed_files(open_window_of_the_old_address, qtbot, names):
    window = open_window_of_the_old_address()
    page = window.download_page
    names.target_of = {names.address(OLD): names.address(NEW)}
    names.is_led = lambda path: 'pluginfile' in path

    page.start_btn.click()
    wait_for_the_end(window, qtbot)

    assert page.login_needed_message.isHidden()
    [(title, advice)] = window.told
    assert title == '2 files could not be downloaded'
    assert advice.startswith('Another scan does not help. Try to open the files in your browser.')
    assert page.stats_label.text().endswith(advice)
    assert page.scan_btn.property('kind') == ''
    assert names.received_at(names.address(NEW)) == []


def test_a_move_during_the_download_is_told_once(open_window_of_the_old_address, qtbot, names):
    window = open_window_of_the_old_address()
    page = window.download_page
    names.target_of = {names.address(OLD): names.address(NEW)}

    page.start_btn.click()
    wait_for_the_end(window, qtbot)

    assert page.login_needed_message.text().endswith('then a new scan finds the files that failed.')
    assert 'probably at learn.uni.example' in page.login_needed_message.text()
    assert window.told == []
    assert names.received_at(names.address(NEW)) == []


@pytest.mark.parametrize('font', ['normal', 'large'])
@pytest.mark.parametrize('language', ['english', 'german'])
@pytest.mark.parametrize(
    ('state', 'target', 'status'),
    [('moved', NEW, 308), ('moved-for-now', NEW, 302), ('unencrypted', UNENCRYPTED, 308)],
)
def test_the_message_about_the_address_fits_into_a_small_window(
    request, qtbot, names, language, font, state, target, status
):
    names.status = status
    if language == 'german':
        request.getfixturevalue('german')
    if font == 'large':
        request.getfixturevalue('large_font')
    window = request.getfixturevalue('open_window_of_the_old_address')(target)
    name = f'{state}-{language}-{font}'
    problems = cut_off_texts(window) + pages_that_scroll_sideways(window)
    shot(window, f'scan-{name}')

    window.download_page.login_needed_message.new_login_btn.click()
    wait_for_the_login(window.login_page, qtbot)
    let_qt_finish()
    shot(window, f'login-{name}')

    assert problems + cut_off_texts(window) + pages_that_scroll_sideways(window) == []


@pytest.fixture
def reports(monkeypatch):
    "What the channels hear about failed runs"
    reports = []
    monkeypatch.setattr('moodle_dl.gui.workers.report_failed_run', lambda _services, error: reports.append(str(error)))
    monkeypatch.setattr('moodle_dl.notifications.get_all_notify_services', lambda _config: [object()])
    monkeypatch.setattr('moodle_dl.gui.workers.send_news', lambda *_: False)
    return reports


def wait_for_the_reports(window, qtbot) -> None:
    qtbot.waitUntil(lambda: not window.download_page._reports.is_running, timeout=WAIT_MS)


def test_the_channels_hear_once_that_the_moodle_has_moved(open_window_of_the_old_address, qtbot, names, reports):
    window = open_window_of_the_old_address(NEW)
    wait_for_the_reports(window, qtbot)

    window.download_page.scan_btn.click()
    wait_for_the_end(window, qtbot)
    wait_for_the_reports(window, qtbot)

    [report] = reports
    assert report.startswith('Your Moodle is now probably at learn.uni.example')
    assert window.download_page.login_needed_message.isVisible()


def test_the_channels_hear_once_of_a_move_during_a_download(open_window_of_the_old_address, qtbot, names, reports):
    window = open_window_of_the_old_address()
    names.target_of = {names.address(OLD): names.address(NEW)}

    window.download_page.start_btn.click()
    wait_for_the_end(window, qtbot)
    # Its scan finds the same reason.
    window.download_page.scan_btn.click()
    wait_for_the_end(window, qtbot)
    wait_for_the_reports(window, qtbot)

    [report] = reports
    assert report.startswith('Your Moodle is now probably at learn.uni.example')


def test_a_moodle_that_leads_away_after_the_scan_was_stopped_gets_no_answer(
    open_window_of_the_old_address, qtbot, names, reports, let_every_press_count
):
    window = open_window_of_the_old_address()
    page = window.download_page
    is_asked, may_answer = threading.Event(), threading.Event()
    # The first call waits in a thread that a stop leaves alone.
    names.target_of = {names.address(OLD): names.address(NEW)}
    names.is_led = lambda _path: (is_asked.set(), may_answer.wait(WAIT_MS / 1000))[1]
    names.received.clear()
    page.scan_btn.click()
    try:
        qtbot.waitUntil(is_asked.is_set, timeout=WAIT_MS)
        let_every_press_count(page)
        page.stop_scan_btn.click()
        qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
        threads = [thread for thread in threading.enumerate() if thread.name == 'blocking call']
    finally:
        may_answer.set()
    for thread in threads:
        thread.join(WAIT_MS / 1000)
    let_qt_finish()

    assert len(threads) == 1
    assert not threads[0].is_alive()
    assert len(names.received) == 1
    assert names.received_at(names.address(NEW)) == []
    assert page.panel.headline.text() == 'You stopped the scan'
    assert page.login_needed_message.isHidden()
    assert reports == []


def test_a_redirect_that_is_not_for_good_does_not_ask_for_a_login_at_once(open_window_of_the_old_address, names):
    names.status = 302

    window = open_window_of_the_old_address(NEW)

    host = names.address(NEW).partition('://')[2]
    assert window.download_page.login_needed_message.text() == (
        f'Your Moodle is redirecting to {host} at the moment. Nothing was sent there. If it stays like that, log in'
        ' again and check the address.'
    )


def test_a_login_that_would_go_elsewhere_names_the_address(open_window_of_the_old_address, qtbot, names):
    "The check of the address does not see it, because only the login itself is led away."
    window = open_window_of_the_old_address()
    names.site_of[names.address(OLD)].expire_login()
    window.download_page.scan_btn.click()
    wait_for_the_end(window, qtbot)
    window.download_page.login_needed_message.new_login_btn.click()
    wait_for_the_login(window.login_page, qtbot)
    names.target_of = {names.address(OLD): names.address(NEW)}
    names.is_led = lambda path: path == '/login/token.php'

    enter_password(window.login_page, 'student', 'correct horse')
    wait_for_the_login(window.login_page, qtbot)

    host = names.address(NEW).partition('://')[2]
    texts = [label.text() for label in window.login_page.ways_step.findChildren(TextLabel)]
    assert f'Your Moodle is now probably at {host}. Nothing was sent there. Check the address.' in texts
    assert names.received_at(names.address(NEW)) == []
