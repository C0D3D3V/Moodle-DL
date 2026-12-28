"""Drive the PySide6 GUI headless against the fake Moodle site.

Runs on the `offscreen` Qt platform. Set MOODLE_DL_UI_SHOTS=<dir> to write a PNG of every checked state.
"""

import base64
import json

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QCheckBox  # noqa: E402

from moodle_dl.censoring import register_secret  # noqa: E402
from moodle_dl.config import view_logging_option  # noqa: E402
from moodle_dl.database import StateRecorder  # noqa: E402
from moodle_dl.gui.dialogs.database_dialog import DatabaseManagementDialog  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.workers import AsyncWorker  # noqa: E402
from moodle_dl.types import VIEW_LOGGING_MODS, VIEW_LOGGING_WARNING, File  # noqa: E402
from tests.conftest import changed_files, load_configured, make_opts, write_config  # noqa: E402
from tests.fake_moodle import TOKEN, section  # noqa: E402
from tests.gui.helpers import PDF, WAIT_MS, add_course, shot, wait_for_the_end_of_the_download  # noqa: E402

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

    page.login_methods['normal'].radio.click()
    page.url_input.setText(fake_moodle.base_url)
    page.username_input.setText(fake_moodle.username)
    page.password_input.setText(fake_moodle.password)
    qtbot.mouseClick(page.login_btn, Qt.MouseButton.LeftButton)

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
    assert '1 succeeded, 0 failed. 1 missing on Moodle' in page.stats_label.text()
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

    assert messages == ['Failed: https://moodle.invalid/?token=[censored]']


def test_window_with_a_run_that_downloads_no_files_saves_the_state_and_closes(qtbot, fake_moodle, workdir):
    add_course(fake_moodle)
    config, _ = load_configured(workdir, fake_moodle)
    opts = make_opts(workdir, '--without-downloading-files')
    main_window = MainWindow(opts)
    qtbot.addWidget(main_window)
    page = main_window.download_page
    qtbot.waitUntil(page.start_btn.isEnabled, timeout=WAIT_MS)

    qtbot.mouseClick(page.start_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: 'Download complete' in page.stats_label.text(), timeout=WAIT_MS)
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


def test_activity_whose_download_failed_is_listed_under_missing_files(qtbot, fake_moodle, workdir):
    config, opts = load_configured(workdir, fake_moodle)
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
    dialog = DatabaseManagementDialog(config, opts)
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
    qtbot.waitUntil(lambda: 'It broke' in page.courses_status.text(), timeout=WAIT_MS)
    shot(main_window, 'courses-error')

    page.opt_forums.setChecked(True)
    page.save_btn.click()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['download_forums'] is True
    assert saved['download_course_ids'] == [303]
    assert saved['course_filter_mode'] == 'whitelist'
    assert page.save_bar.message.text() == 'Your choice is saved.'


def test_failed_login_is_explained_on_the_page(window, qtbot, fake_moodle):
    main_window = window()
    page = main_window.login_page
    page.login_methods['normal'].radio.click()
    page.url_input.setText(fake_moodle.base_url)
    page.username_input.setText(fake_moodle.username)
    page.password_input.setText('wrong')

    page.login_btn.click()
    qtbot.waitUntil(lambda: page.normal_status.level == 'error', timeout=WAIT_MS)

    shot(main_window, 'login-error')
    assert page.normal_status.text().startswith('The login did not work: Moodle does not know this combination')
    assert 'If you normally see a page of your university' in page.normal_status.text()
    assert main_window.focusWidget() is page.password_input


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


def test_sso_login_goes_on_to_the_courses_after_the_answer_of_the_browser(window, qtbot, fake_moodle, workdir):
    add_course(fake_moodle)
    main_window = window()
    page = main_window.login_page
    answer = base64.b64encode(f'signature:::{TOKEN}:::private'.encode()).decode()
    page._sso_moodle_url = page._parse_moodle_url(fake_moodle.base_url)
    page._views.setCurrentIndex(1)

    page._on_sso_token_received(f'moodledl://token={answer}')

    qtbot.waitUntil(lambda: main_window.stack.currentIndex() == MainWindow.PAGE_CONFIG, timeout=WAIT_MS)
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['token'] == TOKEN
    assert page._views.currentIndex() == 0
    qtbot.waitUntil(lambda: 303 in main_window.config_page._course_checkboxes, timeout=WAIT_MS)
