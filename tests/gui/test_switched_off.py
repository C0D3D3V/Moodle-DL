"""After a damaged config.json was replaced, each page names what is off, until the user hides it."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QPoint, Qt  # noqa: E402

from moodle_dl import config_file, switched_off  # noqa: E402
from moodle_dl.config_file import DamagedConfigError  # noqa: E402
from moodle_dl.config_kinds import Fields, Risk  # noqa: E402
from moodle_dl.config_schema import CONFIG, COURSE_OPTIONS, keys_of_permissions  # noqa: E402
from moodle_dl.core.errors import LoggedOutError  # noqa: E402
from moodle_dl.failures import ExpiredLoginError  # noqa: E402
from moodle_dl.gui import main_window as main_window_module  # noqa: E402
from moodle_dl.gui.dialogs.add_public_course_dialog import AddPublicCourseDialog  # noqa: E402
from moodle_dl.gui.widgets.switched_off_message import SwitchedOffMessage  # noqa: E402
from moodle_dl.gui.workers import ReportWorker  # noqa: E402
from moodle_dl.switched_off import (  # noqa: E402
    COMMAND,
    KEY_OF_THE_NOTE,
    OPEN_ATTEMPTS,
    SERVERS,
    SwitchedOff,
)
from tests.config_on_disk import edit, saved_in  # noqa: E402
from tests.conftest import write_config  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402

pytestmark = pytest.mark.gui

DAMAGED = b'{"token": "a-token",,}'
NOTE = {
    'options': ['download_submissions', 'download_lessons', 'download_all_lesson_pages', 'skip_cert_verify'],
    'courses': {OPEN_ATTEMPTS: [303, 999]},
    'servers': ['files.example'],
    'copy': 'config.json.broken',
}
ALL_LINES = [
    'Some options are off now, because the file with your settings (config.json) was damaged and had to be written'
    ' anew. Your files stay, and you can switch the options on again.',
    'Not downloaded any more, because teachers see it: Submissions, Lessons (also pages not reached yet).',
    'Not saved any more, because Moodle could hand it in: open quiz attempts in My databases, course 999.',
    'Not downloaded any more, because others could read the key to your account: files from files.example.',
    'The connection is checked strictly again. If no scan works now, this can be the reason. Switched off: "Do not'
    ' check certificates".',
    'The damaged file is still in the folder as config.json.broken. The key to your account can still be in it, so do'
    ' not give the file to anyone.',
]
SHORT_TEXT = ['The file with your settings (config.json) was damaged and had to be written anew.', ALL_LINES[-1]]


@pytest.fixture
def path(workdir, monkeypatch):
    monkeypatch.setattr(config_file, '_SECONDS_BETWEEN_READS', 0)
    return workdir / 'config.json'


@pytest.fixture
def said(monkeypatch):
    texts = []
    for module in ('message', 'switched_off_message'):
        monkeypatch.setattr(f'moodle_dl.gui.widgets.{module}.announce', lambda _widget, text: texts.append(text))
    return texts


@pytest.fixture
def start(window, fake_moodle, workdir, path, qtbot):
    "Opens the window as after a restart."
    path.with_name('config.json.broken').write_bytes(DAMAGED)

    def open_window(note, **settings):
        write_config(
            workdir,
            fake_moodle,
            **{KEY_OF_THE_NOTE: note},
            options_of_courses={'303': {'overwrite_name_with': 'My  databases'}},
            **settings,
        )
        main_window = window()
        main_window.resize(800, 600)
        page = main_window.download_page
        qtbot.waitUntil(lambda: page.scan_btn.isVisible() and not page._workers.is_running, timeout=WAIT_MS)
        return main_window

    return open_window


def messages_of(main_window) -> list:
    pages = (main_window.download_page, main_window.config_page, main_window.settings_page)
    return [page.switched_off_message for page in (*pages, main_window.notifications_page)]


def test_every_page_shows_the_same_also_after_a_restart_and_reads_nothing_out(start, said):
    main_window = start(NOTE)

    assert [message.text().split('\n') for message in messages_of(main_window)] == [ALL_LINES] * 4
    assert {message.level for message in messages_of(main_window)} == {'warning'}
    for action in (main_window.act_config, main_window.act_settings, main_window.act_notifications):
        action.trigger()
        let_qt_finish()
        shot(main_window, f'switched-off-{action.objectName()}')
    assert not [text for text in said if 'config.json' in text]


@pytest.mark.parametrize('note', [5, [], {'options': [[]], 'servers': {}}, {'servers': ['x' * 250] * 300}])
def test_a_broken_note_does_not_break_the_start(start, note):
    main_window = start(note)

    assert main_window.download_page.switched_off_message.isVisible() is isinstance(note, dict)


def test_every_option_has_its_name_in_the_text(start):
    main_window = start({'options': keys_of_permissions(CONFIG, Risk.SEEN_BY_TEACHERS)})

    assert main_window.download_page.switched_off_message.text().split('\n')[1] == (
        'Not downloaded any more, because teachers see it: Submissions, Lessons (also pages not reached yet), Videos of'
        ' external tools, Kaltura videos, Helix Media videos.'
    )


@pytest.mark.parametrize('name', ['download', 'config'])
def test_the_way_to_a_new_login_stands_above_what_is_off(german, large_font, start, name):
    main_window = start({**NOTE, 'options': keys_of_permissions(CONFIG)})
    getattr(main_window, f'act_{name}').trigger()
    page = getattr(main_window, f'{name}_page')
    login, switched_off = page.login_needed_message, page.switched_off_message

    login.show_before_a_scan(ExpiredLoginError())
    let_qt_finish()
    shot(main_window, 'login-expired-and-switched-off')

    assert switched_off.isVisible()
    assert login.mapTo(main_window, login.rect().bottomLeft()).y() < switched_off.mapTo(main_window, QPoint()).y()
    widget = login.new_login_btn
    while widget not in (switched_off.options_btn, page):
        widget = widget.nextInFocusChain()
    assert widget is switched_off.options_btn


def test_hundreds_of_servers_leave_the_buttons_on_the_page(start):
    main_window = start({'servers': [f'files{number}.example' for number in range(300)]})

    assert 'files2.example and 297 more' in main_window.download_page.switched_off_message.text()


@pytest.mark.parametrize(
    ('options', 'courses', 'servers', 'buttons'),
    [
        (['download_submissions'], [], [], {'options'}),
        ([], [303], [], {'options'}),
        ([], [], ['files.example'], {'settings'}),
        (['use_all_ciphers'], [], [], {'settings'}),
        ([], [], [], set()),
    ],
)
def test_only_buttons_that_lead_to_something_are_there(start, options, courses, servers, buttons):
    message = start(
        {'options': options, 'courses': {OPEN_ATTEMPTS: courses}, 'servers': servers}
    ).download_page.switched_off_message

    assert {name for name in ('options', 'settings') if getattr(message, f'{name}_btn').isVisible()} == buttons
    assert message.hide_btn.isVisible()


def test_the_buttons_lead_to_the_option(start):
    main_window = start(NOTE)
    message = main_window.download_page.switched_off_message

    message.options_btn.click()
    let_qt_finish()
    at_the_options = main_window.stack.currentIndex(), main_window.focusWidget()
    message.settings_btn.click()

    page = main_window.config_page
    assert at_the_options == (main_window.PAGE_CONFIG, page.opt_submissions)
    assert page.tabs.currentWidget() is page.options_tab
    assert main_window.stack.currentIndex() == main_window.PAGE_SETTINGS
    assert main_window.focusWidget() is main_window.settings_page.cb_allow_insecure


def test_options_of_courses_lead_to_the_list_of_courses(start):
    main_window = start({'courses': {OPEN_ATTEMPTS: [303]}})
    main_window.config_page.tabs.setCurrentIndex(1)

    main_window.download_page.switched_off_message.options_btn.click()

    assert main_window.stack.currentIndex() == main_window.PAGE_CONFIG
    assert main_window.config_page.tabs.currentIndex() == 0


def test_hiding_it_is_for_good_keeps_the_focus_on_the_page_and_starts_no_scan(start, path, qtbot, monkeypatch):
    main_window = start(NOTE)
    page = main_window.download_page
    scans = []
    monkeypatch.setattr(page, '_scan', scans.append)
    page.switched_off_message.hide_btn.setFocus()

    qtbot.keyClick(page.switched_off_message.hide_btn, Qt.Key.Key_Space)
    let_qt_finish()

    assert [message.isHidden() for message in messages_of(main_window)] == [True] * 4
    assert KEY_OF_THE_NOTE not in saved_in(path)
    assert main_window.focusWidget() is page.panel
    main_window.act_settings.trigger()
    main_window.act_download.trigger()
    assert scans == []


@pytest.mark.parametrize('name', ['config', 'settings', 'notifications'])
def test_on_the_other_pages_the_focus_goes_to_the_next_control(start, name):
    main_window = start(NOTE)
    getattr(main_window, f'act_{name}').trigger()
    page = getattr(main_window, f'{name}_page')
    page.switched_off_message.hide_btn.setFocus()

    page.switched_off_message.hide_btn.click()

    focused = main_window.focusWidget()
    assert focused is not None and focused.isVisible()
    assert page.isAncestorOf(focused)


def test_a_note_that_can_not_be_removed_is_hidden_for_this_session(start, path):
    main_window = start(NOTE)
    before = path.read_bytes()
    path.write_bytes(DAMAGED)

    main_window.download_page.switched_off_message.hide_btn.click()
    path.write_bytes(before)
    let_qt_finish()
    main_window.config.set_property('language', 'en')
    let_qt_finish()

    assert main_window.download_page.switched_off_message.isHidden()
    assert KEY_OF_THE_NOTE in saved_in(path)


def test_hiding_it_replaces_no_damaged_file_also_after_a_page_has_named_it(window_with_courses, path):
    window_with_courses.config.set_property('download_submissions', True)
    page = window_with_courses.download_page
    path.write_bytes(DAMAGED)
    page._always_skip_entries({0})
    page._always_skip_entries({0})
    let_qt_finish()
    path.write_bytes(DAMAGED + b' ')
    page._always_skip_entries({1})

    page.switched_off_message.hide_btn.click()
    let_qt_finish()

    assert path.read_bytes() == DAMAGED + b' '
    assert page.switched_off_message.isHidden()
    assert page.skip_message.isVisible()


def test_what_is_lost_again_after_it_was_hidden_for_this_session_is_shown(start, path):
    main_window = start({'options': ['download_submissions'], 'copy': 'config.json.broken'})
    config, message = main_window.config, main_window.download_page.switched_off_message
    before = path.read_bytes()
    path.write_bytes(DAMAGED)
    message.hide_btn.click()
    path.write_bytes(before)
    config.set_property('download_submissions', True)
    let_qt_finish()
    assert message.isHidden()

    path.write_bytes(DAMAGED)
    with pytest.raises(DamagedConfigError) as error:
        config.set_property('language', 'en')
    error.value.is_known_to_the_user = True
    config.set_property('language', 'en')
    let_qt_finish()

    assert 'Submissions' in message.text()


def test_it_stays_hidden_for_this_session_if_the_copy_is_deleted(start, path):
    main_window = start({'options': ['download_submissions', 'download_lessons'], 'copy': 'config.json.broken'})
    before = path.read_bytes()
    path.write_bytes(DAMAGED)
    main_window.download_page.switched_off_message.hide_btn.click()
    path.write_bytes(before)
    path.with_name('config.json.broken').unlink()

    main_window.config.set_property('download_submissions', True)
    let_qt_finish()

    assert main_window.download_page.switched_off_message.isHidden()


def test_an_option_that_is_on_again_is_not_named_any_more(start):
    main_window = start(NOTE)
    main_window.act_config.trigger()
    page = main_window.config_page
    page.tabs.setCurrentWidget(page.options_tab)
    page.opt_submissions.click()
    page.opt_lessons.click()
    page.opt_all_lesson_pages.click()

    assert page.save()
    let_qt_finish()

    text = page.switched_off_message.text()
    assert 'teachers see it' not in text
    assert 'files.example' in text


def test_it_shrinks_to_the_short_text(start):
    main_window = start({'options': ['download_submissions'], 'copy': 'config.json.broken'})

    main_window.config.set_property('download_submissions', True)
    let_qt_finish()

    message = main_window.download_page.switched_off_message
    assert message.text().split('\n') == SHORT_TEXT


def test_a_replacement_is_read_out_once_on_the_open_page(window_with_courses, path, said):
    window_with_courses.config.set_property('download_submissions', True)
    path.write_bytes(DAMAGED)
    page = window_with_courses.download_page
    page._always_skip_entries({0})

    page._always_skip_entries({0})
    let_qt_finish()
    window_with_courses.act_settings.trigger()
    let_qt_finish()

    about_it = [text for text in said if text.startswith('Some options are off now')]
    assert about_it == [page.switched_off_message.text()]


def log_out_in(main_window, monkeypatch) -> None:
    monkeypatch.setattr(main_window_module, 'confirm', lambda *_args, **_kwargs: True)
    main_window.act_logout.trigger()
    let_qt_finish()


@pytest.mark.parametrize('had_permissions', [True, False])
def test_after_a_logout_the_login_page_says_it_without_the_list(
    window_with_courses, path, monkeypatch, said, had_permissions
):
    if had_permissions:
        window_with_courses.config.set_property('download_submissions', True)
    path.write_bytes(DAMAGED)

    log_out_in(window_with_courses, monkeypatch)

    step = window_with_courses.login_page.address_step
    lines = list(SHORT_TEXT)
    if had_permissions:
        lines.append('Some options are off now. After the next login you see which ones.')
    assert step.logged_out_message.text() == 'You are logged out.'
    assert step.switched_off_message.text().split('\n') == lines
    assert step.switched_off_message.isVisible()
    assert said.count(step.switched_off_message.text()) == 1
    shot(window_with_courses, f'logged-out-with-copy-{had_permissions}')


def test_a_start_without_a_login_shows_it_too(window, fake_moodle, workdir, path):
    write_config(workdir, fake_moodle, **{KEY_OF_THE_NOTE: NOTE})
    edit(path, token=None)

    step = window().login_page.address_step

    assert step.switched_off_message.text().startswith(SHORT_TEXT[0])
    assert step.logged_out_message.isHidden()


# --- Logged out by another program ---


@pytest.fixture
def reports(monkeypatch):
    started = []
    monkeypatch.setattr(ReportWorker, 'start', lambda worker: started.append(worker))
    return started


@pytest.fixture
def logged_out_elsewhere(window_with_courses, path):
    edit(path, token=None, privatetoken=None, userid=None, version=None)
    return window_with_courses


def test_a_scan_after_a_logout_elsewhere_offers_the_login_and_sends_nothing(logged_out_elsewhere, qtbot, reports):
    page = logged_out_elsewhere.download_page

    page.scan_btn.click()
    qtbot.waitUntil(page.login_needed_message.isVisible, timeout=WAIT_MS)
    shot(logged_out_elsewhere, 'logged-out-elsewhere')
    text = page.login_needed_message.text()
    page.login_needed_message.new_login_btn.click()

    assert text == 'Moodle-DL was logged out somewhere else. Log in again, then the scan continues.'
    assert reports == []
    step = logged_out_elsewhere.login_page.saved_moodle_step
    assert step is not None
    assert 'Moodle-DL was logged out somewhere else. Your files and settings stay.' in [
        label.text() for label in step.findChildren(type(step.message._label))
    ]


def test_the_courses_offer_the_login_too(logged_out_elsewhere, qtbot, reports):
    logged_out_elsewhere.config.load()
    logged_out_elsewhere.act_config.trigger()

    page = logged_out_elsewhere.config_page
    qtbot.waitUntil(page.login_needed_message.isVisible, timeout=WAIT_MS)

    assert page.login_needed_message.text().startswith('Moodle-DL was logged out somewhere else.')
    assert reports == []


def test_the_window_for_public_courses_offers_the_login_too(logged_out_elsewhere, qtbot):
    logged_out_elsewhere.config.load()
    dialog = AddPublicCourseDialog(logged_out_elsewhere.config, logged_out_elsewhere.opts, logged_out_elsewhere)
    qtbot.addWidget(dialog)
    dialog.show()

    dialog._show_error(LoggedOutError())

    assert dialog.message.text() == ('Moodle-DL was logged out somewhere else. Log in again, then add the course.')
    assert dialog.login_btn.isVisible()


def test_a_logout_of_another_program_during_a_download_is_named_with_the_result(window_with_courses):
    page = window_with_courses.download_page

    page.login_needed_message.show_after_a_download(LoggedOutError())

    assert page.login_needed_message.text() == (
        'Moodle-DL was logged out somewhere else. Log in again, then a new scan finds the files that failed.'
    )


def test_every_permission_has_a_name(qtbot):
    message = SwitchedOffMessage()
    qtbot.addWidget(message)
    lost = [(key, SwitchedOff(options=(key,))) for key in keys_of_permissions(CONFIG) if key != SERVERS]
    lost += [(key, SwitchedOff(courses={key: (5,)})) for key in keys_of_permissions(COURSE_OPTIONS)]

    for key, what_is_off in [*lost, (SERVERS, SwitchedOff(servers=('files.example',)))]:
        message.show_what_is_off(what_is_off, str, is_announced=False)

        assert len(message.text().split('\n')) == 2
        assert key not in message.text(), 'Give it a name in switched_off_message.py.'
        # The window has no field for the command.
        has_button = what_is_off.options != (COMMAND,)
        assert [message.options_btn.isHidden(), message.settings_btn.isHidden()].count(False) == has_button


def test_the_button_of_the_options_never_leads_to_the_command(qtbot):
    message = SwitchedOffMessage()
    qtbot.addWidget(message)
    wanted = []
    message.options_wanted.connect(wanted.append)

    message.show_what_is_off(SwitchedOff(options=(COMMAND,), courses={OPEN_ATTEMPTS: (5,)}), str, is_announced=False)
    message.options_btn.click()

    assert wanted == ['']


def test_a_new_permission_of_a_course_is_named_with_the_courses(start, monkeypatch):
    options = Fields((*COURSE_OPTIONS.options, CONFIG['download_submissions']))
    monkeypatch.setattr(switched_off, 'COURSE_OPTIONS', options)

    main_window = start({'options': ['download_lessons'], 'courses': {'download_submissions': [303, 999]}})

    shot(main_window, 'option-of-courses-switched-off')
    message = main_window.download_page.switched_off_message
    assert 'teachers see it: Lessons, Submissions (My databases, course 999).' in message.text()
    assert message.options_btn.isVisible()
