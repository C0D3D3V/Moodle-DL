"""Drive the PySide6 GUI headless against the fake Moodle site.

Runs on the `offscreen` Qt platform. Set MOODLE_DL_UI_SHOTS=<dir> to write a PNG of every checked state.
"""

import json
import threading

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (
    QCheckBox,  # noqa: E402
    QDialog,  # noqa: E402
)
from werkzeug import Response  # noqa: E402

from moodle_dl.censoring import register_secret  # noqa: E402
from moodle_dl.config_schema import view_logging_option  # noqa: E402
from moodle_dl.core.login_ways import LoginWay  # noqa: E402
from moodle_dl.core.public_courses import ChosenPublicCourses  # noqa: E402
from moodle_dl.database import StateRecorder  # noqa: E402
from moodle_dl.gui.dialogs.missing_files_dialog import MissingFilesDialog  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.widgets.info import InfoButton  # noqa: E402
from moodle_dl.gui.workers import AsyncWorker  # noqa: E402
from moodle_dl.types import OPEN_ATTEMPTS_WARNING, VIEW_LOGGING_MODS, VIEW_LOGGING_WARNING, File  # noqa: E402
from tests.conftest import changed_files, load_configured, make_opts, write_config  # noqa: E402
from tests.fake_moodle import TOKEN, section  # noqa: E402
from tests.fake_web_login import make_answer  # noqa: E402
from tests.gui.fake_browser import FakeWebLoginView  # noqa: E402
from tests.gui.helpers import (  # noqa: E402
    PDF,
    WAIT_MS,
    add_course,
    enter_password,
    let_qt_finish,
    open_built_in_browser,
    open_ways,
    shot,
    wait_for_the_end_of_the_download,
    wait_for_the_login,
)

pytestmark = pytest.mark.gui


def test_without_config_the_login_page_shows_and_navigation_is_locked(window):
    main_window = window()

    assert main_window.stack.currentIndex() == MainWindow.PAGE_LOGIN
    assert not main_window.act_config.isEnabled()
    assert not main_window.act_download.isEnabled()
    shot(main_window, 'login-empty')


def test_password_login_saves_the_token_and_lists_courses(window, qtbot, fake_moodle, workdir):
    add_course(fake_moodle)
    main_window = window()
    page = main_window.login_page

    open_ways(page, qtbot, fake_moodle.base_url)
    enter_password(page, fake_moodle.username, fake_moodle.password)

    qtbot.waitUntil(lambda: main_window.stack.currentIndex() == MainWindow.PAGE_CONFIG, timeout=WAIT_MS)
    assert '"token"' in (workdir / 'config.json').read_text(encoding='utf-8')
    qtbot.waitUntil(lambda: 303 in main_window.config_page._course_checkboxes, timeout=WAIT_MS)
    assert 'Databases' in main_window.config_page._course_checkboxes[303].text()
    shot(main_window, 'courses-after-login')


def test_existing_config_scans_and_downloads_from_the_download_page(window, qtbot, fake_moodle, workdir):
    add_course(fake_moodle)
    write_config(workdir, fake_moodle)
    main_window = window()

    assert main_window.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD
    page = main_window.download_page
    qtbot.waitUntil(lambda: page.start_btn.isEnabled(), timeout=WAIT_MS)
    assert page._preview_model.rowCount() == 1
    shot(main_window, 'download-preview')

    qtbot.mouseClick(page.start_btn, Qt.MouseButton.LeftButton)

    wait_for_the_end_of_the_download(qtbot, page)
    assert (workdir / 'Databases' / 'Intro' / 'intro.pdf').read_bytes() == PDF
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)
    shot(main_window, 'download-done')
    assert page.progress_bar.value() == page.progress_bar.maximum() == 100
    assert states_of_the_files(page) == {'Done'}
    assert not page.cancel_btn.isVisible()
    assert not page.start_btn.isVisible()


def states_of_the_files(page) -> set[str]:
    model = page.table_view.model()
    return {model.index(row, model.COL_STATUS).data() for row in range(model.rowCount())}


def test_picture_that_moodle_does_not_have_is_shown_as_not_available(window, qtbot, fake_moodle, workdir):
    picture = f'<img src="{fake_moodle.base_url}pluginfile.php/17/mod_label/intro/gone.png">'
    label = {'id': 501, 'name': 'Label', 'modname': 'label', 'description': picture}
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [label])])
    write_config(workdir, fake_moodle, download_descriptions=True)
    main_window = window()
    page = main_window.download_page
    qtbot.waitUntil(lambda: page.start_btn.isEnabled(), timeout=WAIT_MS)

    qtbot.mouseClick(page.start_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(page.scan_btn.isVisible, timeout=WAIT_MS)

    shot(main_window, 'download-not-available')
    assert '1 downloaded. 1 not available on Moodle' in page.stats_label.text()
    assert states_of_the_files(page) == {'Done', 'Not available'}


def test_error_of_a_worker_does_not_show_the_token(qtbot):
    register_secret('token-of-a-worker-0123')

    class FailingWorker(AsyncWorker):
        async def do_work(self):
            raise RuntimeError('Failed: https://moodle.invalid/?token=token-of-a-worker-0123')

    worker = FailingWorker()
    messages = []
    worker.error_occurred.connect(messages.append)

    worker.run()

    assert messages == ['Failed: https://moodle.invalid/?...']


def test_window_with_a_run_that_downloads_no_files_saves_the_state_and_closes(qtbot, fake_moodle, workdir):
    add_course(fake_moodle)
    config, _ = load_configured(workdir, fake_moodle)
    opts = make_opts(workdir, '--without-downloading-files')
    main_window = MainWindow(opts)
    qtbot.addWidget(main_window)
    page = main_window.download_page
    qtbot.waitUntil(page.start_btn.isEnabled, timeout=WAIT_MS)

    qtbot.mouseClick(page.start_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not page.scan_btn.isHidden(), timeout=WAIT_MS)
    main_window.close()

    stored_files = changed_files(StateRecorder(config, opts).get_stored_files())
    assert [file.content_filename for file in stored_files] == ['intro.pdf']
    assert not (workdir / 'Databases').exists()


def test_downloads_that_log_a_view_are_off_until_the_user_opts_in(window, qtbot, fake_moodle, workdir):
    add_course(fake_moodle)
    write_config(workdir, fake_moodle, download_course_ids=[303], course_filter_mode='whitelist')
    main_window = window()
    main_window.act_config.trigger()
    page = main_window.config_page
    qtbot.waitUntil(lambda: 303 in page._course_checkboxes, timeout=WAIT_MS)
    page.tabs.setCurrentWidget(page.options_tab)
    checkbox = page.findChild(QCheckBox, 'download_kalvidres_and_log_view')
    page.options_scroll.ensureWidgetVisible(checkbox)
    shot(main_window, 'courses-view-logging-off')
    was_checked = checkbox.isChecked()

    checkbox.setChecked(True)
    shot(main_window, 'courses-view-logging-on')
    qtbot.mouseClick(page.save_btn, Qt.MouseButton.LeftButton)

    assert not was_checked
    assert VIEW_LOGGING_WARNING in checkbox.parentWidget().title()
    assert all(page.findChild(QCheckBox, view_logging_option(mod)) for mod in VIEW_LOGGING_MODS)
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['download_kalvidres_and_log_view'] is True
    assert saved['download_lti_and_log_view'] is False
    assert saved['download_helixmedia_and_log_view'] is False


def test_submissions_and_lessons_are_labelled_as_logging_a_view(window, qtbot, fake_moodle, workdir):
    add_course(fake_moodle)
    write_config(workdir, fake_moodle, download_course_ids=[303], course_filter_mode='whitelist')
    main_window = window()
    main_window.act_config.trigger()
    page = main_window.config_page
    qtbot.waitUntil(lambda: 303 in page._course_checkboxes, timeout=WAIT_MS)
    page.tabs.setCurrentWidget(page.options_tab)
    options = ('download_submissions', 'download_lessons', 'download_all_lesson_pages')
    checkboxes = [page.findChild(QCheckBox, option) for option in options]
    all_pages_checkbox = checkboxes[-1]
    was_all_pages_enabled = all_pages_checkbox.isEnabled()
    were_checked = [checkbox.isChecked() for checkbox in checkboxes]

    for checkbox in checkboxes:
        checkbox.setChecked(True)
    page.options_scroll.ensureWidgetVisible(all_pages_checkbox, 0, 120)
    shot(main_window, 'courses-submissions-and-lessons')
    qtbot.mouseClick(page.save_btn, Qt.MouseButton.LeftButton)

    assert were_checked == [False, False, False]
    assert not was_all_pages_enabled
    assert all_pages_checkbox.isEnabled()
    assert all(VIEW_LOGGING_WARNING in checkbox.parentWidget().title() for checkbox in checkboxes)
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['download_submissions'] is True
    assert saved['download_lessons'] is True
    assert saved['download_all_lesson_pages'] is True


def test_open_attempts_belong_to_the_quizzes_and_say_their_risk(window, qtbot, fake_moodle, workdir):
    add_course(fake_moodle)
    write_config(workdir, fake_moodle, download_course_ids=[303], course_filter_mode='whitelist')
    main_window = window()
    main_window.act_config.trigger()
    page = main_window.config_page
    qtbot.waitUntil(lambda: 303 in page._course_checkboxes, timeout=WAIT_MS)
    page.tabs.setCurrentWidget(page.options_tab)
    quizzes, open_attempts = page.opt_quizzes, page.opt_open_attempts
    was_enabled, was_ticked = open_attempts.isEnabled(), open_attempts.isChecked()

    quizzes.setChecked(True)
    open_attempts.setChecked(True)
    quizzes.setChecked(False)
    is_grey_with_its_tick = open_attempts.isChecked() and not open_attempts.isEnabled()
    quizzes.setChecked(True)
    info_button = page.findChild(InfoButton, 'info_download_open_quiz_attempts')
    # Like a click with the mouse
    info_button.setFocus()
    info_button.click()
    let_qt_finish()
    shot(main_window, 'courses-open-attempts')
    qtbot.mouseClick(page.save_btn, Qt.MouseButton.LeftButton)

    assert (was_enabled, was_ticked) == (False, False)
    assert is_grey_with_its_tick
    assert open_attempts.accessibleDescription() == OPEN_ATTEMPTS_WARNING
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['download_quizzes'] is True
    assert saved['download_open_quiz_attempts'] is True


def test_activity_whose_download_failed_is_listed_under_missing_files(qtbot, fake_moodle, workdir):
    config, opts = load_configured(workdir, fake_moodle, download_lti_and_log_view=True)
    file = File(
        module_id=501,
        section_name='Week 1',
        section_id=11,
        module_name='Lecture recording',
        content_filepath='/',
        content_filename='Lecture recording',
        content_fileurl='https://moodle.invalid/mod/lti/view.php?id=501',
        content_filesize=0,
        content_timemodified=0,
        module_modname='cookie_mod-lti',
        content_type='cookie_mod',
        content_isexternalfile=True,
    )
    StateRecorder(config, opts).start_logged_view(file, 303, 'Databases')
    dialog = MissingFilesDialog(config, opts)
    qtbot.addWidget(dialog)

    qtbot.waitUntil(lambda: dialog.tree.topLevelItemCount() == 1, timeout=WAIT_MS)
    assert dialog.tree.topLevelItem(0).child(0).text(0) == 'Lecture recording'


def test_saving_options_while_the_courses_can_not_be_loaded_keeps_the_chosen_courses(
    window, qtbot, fake_moodle, workdir
):
    write_config(workdir, fake_moodle, download_course_ids=[303], course_filter_mode='whitelist')
    fake_moodle.ws['core_enrol_get_users_courses'] = {'exception': 'x', 'errorcode': 'broken', 'message': 'It broke'}
    main_window = window()
    main_window.act_config.trigger()
    page = main_window.config_page
    qtbot.waitUntil(lambda: 'It broke' in page.no_courses.text(), timeout=WAIT_MS)
    shot(main_window, 'courses-error')
    # What to do stands before the technical details.
    text = page.no_courses.text()
    assert text.index('Load them again') < text.index('It broke')
    assert page.tabs.tabText(0) == 'Which courses'
    # The page offers the button only once.
    offered = [button.isVisible() for button in (page.fetch_again_btn, page.fetch_btn)]

    page.opt_forums.setChecked(True)
    page.save_btn.click()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['download_forums'] is True
    assert saved['download_course_ids'] == [303]
    assert saved['course_filter_mode'] == 'whitelist'
    assert page.save_bar.message.text() == 'Your choice is saved.'
    assert offered == [True, False]


@pytest.mark.parametrize(
    ('mode', 'key', 'saved_ids'),
    [('whitelist', 'download_course_ids', [999, 303]), ('blacklist', 'dont_download_course_ids', [999, 304])],
)
def test_saving_keeps_the_choice_for_a_course_that_moodle_does_not_list(
    window, qtbot, fake_moodle, workdir, mode, key, saved_ids
):
    add_course(fake_moodle)
    fake_moodle.add_course(304, 'Networks', [])
    write_config(workdir, fake_moodle, course_filter_mode=mode, **{key: saved_ids})
    main_window = window()
    main_window.act_config.trigger()
    page = main_window.config_page
    qtbot.waitUntil(lambda: 304 in page._course_checkboxes, timeout=WAIT_MS)

    page.save_btn.click()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved[key] == saved_ids
    assert saved['course_filter_mode'] == mode


@pytest.mark.parametrize(
    ('mode', 'key', 'saved_value', 'new_key', 'new_ids'),
    [
        ('whitelist', 'download_course_ids', 'Analysis', 'download_course_ids', [304]),
        ('blacklist', 'dont_download_course_ids', 'Analysis', 'dont_download_course_ids', [303]),
        ('both', 'download_course_ids', [303], 'dont_download_course_ids', [303]),
    ],
)
def test_an_unreadable_choice_of_courses_is_replaced_only_by_a_new_choice(
    window, qtbot, fake_moodle, workdir, mode, key, saved_value, new_key, new_ids
):
    add_course(fake_moodle)
    fake_moodle.add_course(304, 'Networks', [])
    write_config(workdir, fake_moodle, course_filter_mode=mode, **{key: saved_value})
    main_window = window()
    main_window.act_config.trigger()
    page = main_window.config_page
    qtbot.waitUntil(lambda: 304 in page._course_checkboxes, timeout=WAIT_MS)

    ticks = [checkbox.isChecked() for checkbox in page._course_checkboxes.values()]
    explanation = page.no_course_message.text()
    page.tabs.setCurrentWidget(page.options_tab)
    page.opt_forums.setChecked(True)
    page.save_btn.click()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['download_forums'] is True
    assert (saved['course_filter_mode'], saved[key]) == (mode, saved_value)
    assert ticks == [False, False]
    assert explanation == ('Moodle-DL can not read which courses you have chosen. Tick them again, then save.')
    assert page.no_course_message.isVisible()
    assert page.save_bar.message.text() == (
        'Your options are saved, but not a choice of courses. Tick your courses again.'
    )

    page._course_checkboxes[304].setChecked(True)
    page.save_btn.click()

    assert page.save_bar.message.text() == 'Your choice is saved.'
    assert page.no_course_message.isHidden()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved[new_key] == new_ids


def test_failed_login_is_explained_on_the_page(window, qtbot, fake_moodle):
    main_window = window()
    page = main_window.login_page
    open_ways(page, qtbot, fake_moodle.base_url)
    step = page.ways_step

    enter_password(page, fake_moodle.username, 'wrong')
    wait_for_the_login(page, qtbot)

    shot(main_window, 'login-error')
    assert step.password_message.text().startswith('Moodle does not know this combination')
    assert main_window.focusWidget() is step.password_input


@pytest.mark.parametrize('is_confirmed', [True, False])
def test_logout_leaves_nothing_of_the_old_login(window_with_courses, monkeypatch, workdir, is_confirmed):
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: is_confirmed)

    window_with_courses.act_logout.trigger()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    is_login_page = window_with_courses.stack.currentIndex() == MainWindow.PAGE_LOGIN
    assert ('token' not in saved) is is_confirmed
    assert is_login_page is is_confirmed
    assert window_with_courses.navigation.isVisible() is not is_confirmed
    assert window_with_courses.act_settings.isEnabled() is not is_confirmed
    assert (window_with_courses.download_page._preview_model.rowCount() == 0) is is_confirmed


def open_the_browser(page, qtbot, fake_moodle, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.pages.login_in_built_in_browser.WebLoginView', FakeWebLoginView)
    open_ways(page, qtbot, fake_moodle.base_url)
    return open_built_in_browser(page, qtbot)


def test_sso_login_goes_on_to_the_courses_after_the_answer_of_the_browser(
    window, qtbot, fake_moodle, workdir, monkeypatch
):
    add_course(fake_moodle)
    main_window = window()
    page = main_window.login_page
    monkeypatch.setattr('moodle_dl.core.web_login.secrets.token_hex', lambda _length: 'passport')
    browser = open_the_browser(page, qtbot, fake_moodle, monkeypatch)

    browser.answer_received.emit(make_answer(fake_moodle.base_url.rstrip('/'), 'passport', TOKEN))

    qtbot.waitUntil(lambda: main_window.stack.currentIndex() == MainWindow.PAGE_CONFIG, timeout=WAIT_MS)
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['token'] == TOKEN
    assert page._views.currentWidget() is page.address_step
    qtbot.waitUntil(lambda: 303 in main_window.config_page._course_checkboxes, timeout=WAIT_MS)


def test_courses_of_the_old_login_do_not_arrive_after_a_logout(window, qtbot, fake_moodle, workdir, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: True)
    add_course(fake_moodle)
    write_config(workdir, fake_moodle)
    main_window = window()
    qtbot.waitUntil(main_window.download_page.start_btn.isEnabled, timeout=WAIT_MS)
    page = main_window.config_page
    may_answer = threading.Event()
    answer = fake_moodle.ws['core_enrol_get_users_courses']

    def answer_late(_form):
        may_answer.wait(WAIT_MS / 1000)
        return answer

    fake_moodle.ws['core_enrol_get_users_courses'] = answer_late
    main_window.act_config.trigger()

    main_window.act_logout.trigger()
    may_answer.set()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    let_qt_finish()
    courses_after_the_logout = dict(page._course_checkboxes)
    main_window.config.set_tokens(TOKEN, None)
    fake_moodle.ws['core_enrol_get_users_courses'] = []
    fake_moodle.add_course(400, 'Course of the next user', [])
    main_window._on_login_success()
    qtbot.waitUntil(lambda: bool(page._course_checkboxes), timeout=WAIT_MS)

    assert courses_after_the_logout == {}
    assert list(page._course_checkboxes) == [400]


def test_logout_empties_the_courses_page(window_with_courses, qtbot, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: True)
    page = window_with_courses.config_page
    window_with_courses.act_config.trigger()
    qtbot.waitUntil(lambda: bool(page._course_checkboxes), timeout=WAIT_MS)
    page.course_filter_input.setText('Alg')
    tab_with_courses = page.tabs.tabText(0)

    window_with_courses.act_logout.trigger()

    assert tab_with_courses == 'Which courses (2 of 2)'
    assert page.tabs.tabText(0) == 'Which courses'
    assert page.course_filter_input.text() == ''
    assert not page.select_all_btn.isEnabled()
    assert not page.radio_whitelist.isEnabled()


def test_search_without_a_match_says_so(window_with_courses, qtbot):
    page = window_with_courses.config_page
    window_with_courses.act_config.trigger()
    qtbot.waitUntil(lambda: bool(page._course_checkboxes), timeout=WAIT_MS)
    was_shown = page.no_match.isVisible()

    page.course_filter_input.setText('xyz')

    shot(window_with_courses, 'courses-no-match')
    assert not was_shown
    assert page.no_match.isVisible()
    assert not page.select_all_btn.isEnabled()


@pytest.mark.parametrize(
    ('answer', 'text'),
    [
        (Response('Forbidden', 403), 'Dieses Moodle lässt keine Apps zu'),
        (Response('<html>Hello</html>'), 'Dieses Moodle lässt keine Apps zu'),
        (Response('Error', 500), 'Moodle hat gerade ein Problem.'),
        (Response('Later', 503), 'Moodle hat gerade ein Problem.'),
        (Response('Slow down', 429), 'Moodle hat gerade ein Problem.'),
    ],
)
def test_a_server_that_answers_the_login_with_an_error_is_not_called_unreachable(
    german, window, qtbot, fake_moodle, answer, text
):
    fake_moodle._handle_login = lambda _request: answer
    page = window().login_page
    open_ways(page, qtbot, fake_moodle.base_url)

    enter_password(page, 'student', 'secret')
    wait_for_the_login(page, qtbot)

    assert page.ways_step.password_message.text().startswith(text)
    shot(page.window(), f'login-answer-{answer.status_code}')


def test_no_way_back_after_the_answer_of_the_browser(window, qtbot, fake_moodle, monkeypatch):
    page = window().login_page
    browser = open_the_browser(page, qtbot, fake_moodle, monkeypatch)
    could_go_back = page.built_in_browser.back_btn.isEnabled()

    browser.answer_received.emit('moodlemobile://token=made-up')
    can_go_back = page.built_in_browser.back_btn.isEnabled()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    assert could_go_back
    assert not can_go_back
    assert page.built_in_browser.back_btn.isEnabled()
    message = page.ways_step.message_of(page.ways_step.button_of(LoginWay.LOGIN_PAGE))
    assert message.text().startswith('The login did not work: ')


def test_shortcuts_follow_the_order_of_the_navigation(window):
    main_window = window()

    entries = [action for action in main_window.navigation._entries if not action.shortcut().isEmpty()]
    assert [action.text() for action in entries] == ['Download', 'Courses', 'Settings', 'Notifications']
    assert [action.shortcut().toString() for action in entries] == ['Alt+1', 'Alt+2', 'Alt+3', 'Alt+4']


def test_channel_names_the_empty_fields_and_goes_to_the_first(window_with_courses):
    window_with_courses.act_notifications.trigger()
    page = window_with_courses.notifications_page
    page.tabs.setCurrentIndex(2)
    page.mail.sender_input.setText('a@example.org')

    page.mail.save_btn.click()

    assert page.mail.status.text() == 'Fill in first: Recipient, Mail server (SMTP)'
    assert window_with_courses.focusWidget() is page.mail.target_input


def test_everything_waits_for_a_running_login(window, qtbot, fake_moodle):
    may_answer = threading.Event()
    refuse = fake_moodle._handle_login

    def refuse_late(request):
        may_answer.wait(WAIT_MS / 1000)
        return refuse(request)

    fake_moodle._handle_login = refuse_late
    page = window().login_page
    open_ways(page, qtbot, fake_moodle.base_url)
    step = page.ways_step
    controls = [step.other_address_btn, step.others_btn, *step.way_buttons]
    enter_password(page, 'student', 'wrong')
    while_running = [control.isEnabled() for control in controls], step.login_btn.text()

    qtbot.keyClick(step.password_input, Qt.Key.Key_Return)
    may_answer.set()
    wait_for_the_login(page, qtbot)

    assert while_running == ([False] * len(controls), 'Logging in...')
    assert fake_moodle.requests.count('POST /login/token.php') == 1
    assert all(control.isEnabled() for control in controls)
    assert step.login_btn.text() == 'Log in'


def test_closed_dialogs_do_not_stay_in_memory(window_with_courses, qtbot, monkeypatch):
    monkeypatch.setattr(QDialog, 'exec', lambda _dialog: 0)
    window_with_courses.act_old_files.trigger()
    window_with_courses.act_logout.trigger()

    qtbot.waitUntil(lambda: window_with_courses.findChildren(QDialog) == [], timeout=WAIT_MS)


def test_odd_courses_of_moodle_are_listed_once(window_with_courses, monkeypatch):
    page = window_with_courses.config_page
    opened = []
    monkeypatch.setattr(page, 'open_options_of_course', lambda *course: opened.append(course))

    page._on_courses_fetched(
        [{'id': 2**70, 'fullname': 7}, {'id': 3, 'fullname': 'A'}, {'id': 3, 'fullname': 'A'}], ChosenPublicCourses()
    )
    page._course_rows[2**70].options_btn.click()

    assert len(page._course_rows) == 2
    assert opened == [(2**70, '7')]
