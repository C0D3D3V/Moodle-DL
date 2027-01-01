"""The GUI without a mouse, with a screen reader, with a large font, and in German."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QAccessible, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,  # noqa: E402
    QCheckBox,
    QComboBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTabBar,
    QTextEdit,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.core.login_ways import LoginWay  # noqa: E402
from moodle_dl.core.site_check import SiteCheckError, SiteCheckKind  # noqa: E402
from moodle_dl.gui.accessibility import show_full_text  # noqa: E402
from moodle_dl.gui.dialogs.confirm import tell  # noqa: E402
from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.dialogs.missing_files_dialog import MissingFilesDialog  # noqa: E402
from moodle_dl.gui.dialogs.old_files_dialog import OldFilesDialog  # noqa: E402
from moodle_dl.gui.pages.download_models import TaskTableModel  # noqa: E402
from moodle_dl.gui.theme import SPACE_SMALL, icon_size, scaled_font  # noqa: E402
from moodle_dl.gui.widgets.file_table import _MARGIN  # noqa: E402
from moodle_dl.gui.widgets.row_keys import RowKeys  # noqa: E402
from tests.gui.helpers import (  # noqa: E402
    WAIT_MS,
    choose_way,
    enter_password,
    let_qt_finish,
    open_every_page,
    open_ways,
    shot,
    wait_for_the_login,
)
from tests.gui.layout_checks import cut_off_texts, description, pages_that_scroll_sideways  # noqa: E402

pytestmark = pytest.mark.gui

CONTROLS = (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QComboBox, QLineEdit, QTabBar, QTextEdit)
MIN_TARGET_SIZE = 24


def shown_controls(top: QWidget) -> list[QWidget]:
    "Without the parts that Qt puts into a control, like the text field of a number field."
    return [
        widget
        for widget in top.findChildren(QWidget)
        if isinstance(widget, CONTROLS)
        and widget.isVisibleTo(top)
        and not isinstance(widget, QHeaderView)
        and not isinstance(widget.parentWidget(), (QAbstractSpinBox, QComboBox, QLineEdit, QTabBar, QAbstractItemView))
    ]


def controls_without_a_name(top: QWidget) -> list[str]:
    return [
        description(widget)
        for widget in shown_controls(top)
        if not isinstance(widget, QTabBar)
        and not QAccessible.queryAccessibleInterface(widget).text(QAccessible.Text.Name).strip()
    ]


def tab_order(top: QWidget, first: QWidget, qtbot) -> list[str]:
    "The object names in the order of the Tab key, from `first` until it comes back."
    first.setFocus()
    names = []
    focused = first
    while not names or focused is not first:
        assert len(names) < 100, 'The Tab key does not come back to the start'
        names.append(focused.objectName())
        qtbot.keyClick(focused, Qt.Key.Key_Tab)
        focused = top.focusWidget()
    return names


def backwards(top: QWidget, first: QWidget, qtbot) -> list[str]:
    first.setFocus()
    names = []
    focused = first
    while not names or focused is not first:
        assert len(names) < 100, 'Shift+Tab does not come back to the start'
        names.append(focused.objectName())
        qtbot.keyClick(focused, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
        focused = top.focusWidget()
    return [names[0], *reversed(names[1:])]


def too_small_targets(top: QWidget) -> list[str]:
    return [
        description(widget) for widget in shown_controls(top) if min(widget.width(), widget.height()) < MIN_TARGET_SIZE
    ]


NAVIGATION = [
    'go_to_download',
    'go_to_courses',
    'go_to_settings',
    'go_to_notifications',
    'go_to_missing_files',
    'go_to_outdated_copies',
    'go_to_log_out',
]
TAB_ORDER_OF_PAGES = {
    'download': ['full_scan', 'scan', 'start_download', 'files'],
    'courses': [
        'load_courses',
        'courses_or_options',
        'course_filter',
        'select_all_courses',
        'select_no_course',
        # The arrow keys lead to the other courses.
        'course_303',
        'course_options_303',
        'add_public_course',
        'download_new_courses',
        'save_courses_and_options',
    ],
    'courses-options': [
        'load_courses',
        'courses_or_options',
        'download_descriptions',
        'download_links_in_descriptions',
        'download_books',
        'download_ims_packages',
        'download_linked_files',
        'download_also_with_cookie',
        'download_calendars',
        'download_forums',
        'download_quizzes',
        # Works although its option can not be ticked yet.
        'info_download_open_quiz_attempts',
        'download_databases',
        'download_workshops',
        'download_submissions',
        'download_lessons',
        # Works although its option can not be ticked yet.
        'info_download_all_lesson_pages',
        'info_view_logging_videos',
        'download_lti_and_log_view',
        'download_kalvidres_and_log_view',
        'download_helixmedia_and_log_view',
        'save_courses_and_options',
    ],
    'settings': [
        'language',
        'download_path',
        'browse_download_path',
        'misc_files_path',
        'browse_misc_files_path',
        'restricted_filenames',
        'exclude_file_extensions',
        'max_file_size',
        'download_domains_whitelist',
        'download_domains_blacklist',
        'look_for_updates',
        'weekly_look',
        'max_parallel_downloads',
        'max_parallel_api_calls',
        'max_parallel_yt_dlp',
        'info_download_chunk_size',
        'download_chunk_size',
        'allow_insecure_ssl',
        'use_all_ciphers',
        'skip_cert_verify',
        'send_token_unencrypted_to',
        'verbose',
        'save_settings',
    ],
    'notifications-0': ['channels', 'telegram_token', 'telegram_chat_id', 'telegram_send_error_msg'],
    'notifications-1': ['channels', 'discord_webhook_urls', 'discord_send_error_msg'],
    'notifications-2': [
        'channels',
        'mail_sender',
        'mail_target',
        'mail_server_host',
        'mail_server_port',
        'mail_username',
        'mail_password',
        'mail_send_error_msg',
    ],
    'notifications-3': ['channels', 'ntfy_topic', 'ntfy_server', 'ntfy_send_error_msg'],
    'notifications-4': ['channels', 'xmpp_sender', 'xmpp_password', 'xmpp_target', 'xmpp_send_error_msg'],
}
TAB_ORDER_OF_PAGES['notifications-5'] = [
    'channels',
    'complete_lists_in_notifications',
    'info_complete_lists_in_notifications',
    'complete_texts_in_notifications',
    'info_complete_texts_in_notifications',
    'length_save',
]
for number, channel in enumerate(('telegram', 'discord', 'mail', 'ntfy', 'xmpp')):
    TAB_ORDER_OF_PAGES[f'notifications-{number}'] += [f'{channel}_test', f'{channel}_save']


def problems_of(top: QWidget) -> list[str]:
    without_object_name = [description(widget) for widget in shown_controls(top) if not widget.objectName()]
    return controls_without_a_name(top) + too_small_targets(top) + without_object_name


def ask_about_http(page, _qtbot, _site):
    page.address_step.show_failure(SiteCheckError(SiteCheckKind.ONLY_HTTP))
    return page.address_step.url_input


def show_all_ways(page, qtbot, site):
    open_ways(page, qtbot, site.base_url)
    page.ways_step.others_btn.click()
    return page.ways_step.other_address_btn


def open_token_login(page, qtbot, site):
    open_ways(page, qtbot, site.base_url)
    choose_way(page, LoginWay.TOKEN)
    return page.token_login.back_btn


@pytest.mark.parametrize(
    ('open_step', 'expected'),
    [
        (ask_about_http, ['moodle_address', 'continue', 'continue_without_encryption', 'info_moodle_address']),
        (
            show_all_ways,
            [
                'other_address',
                'username',
                'password',
                'log_in',
                'other_ways',
                'other_way_login_page',
                'other_way_normal_browser',
                'other_way_token',
            ],
        ),
        (open_token_login, ['back', 'token', 'private_token', 'log_in_with_token']),
    ],
    ids=['address', 'ways', 'token'],
)
def test_login_works_with_keyboard_and_screen_reader(window, qtbot, fake_moodle, open_step, expected):
    main_window = window()

    first = open_step(main_window.login_page, qtbot, fake_moodle)

    assert problems_of(main_window.login_page) == []
    assert tab_order(main_window, first, qtbot) == expected
    assert backwards(main_window, first, qtbot) == expected


@pytest.mark.parametrize(
    ('type_of_login', 'first_step', 'without_a_link'),
    [
        (
            1,
            ['open_moodle', 'copy_address_of_moodle'],
            ['open_logout_page_without_a_link', 'use_password', 'copy_text_for_support'],
        ),
        (2, [], []),
    ],
)
def test_the_steps_of_the_normal_browser_work_with_keyboard_and_screen_reader(
    window, qtbot, fake_moodle, type_of_login, first_step, without_a_link
):
    fake_moodle.web_login.type_of_login = type_of_login
    main_window = window()
    page = main_window.login_page
    open_ways(page, qtbot, fake_moodle.base_url)
    choose_way(page, LoginWay.NORMAL_BROWSER)
    steps = page.normal_browser

    assert problems_of(steps) == []
    expected = [
        'back',
        *first_step,
        'open_login_page_outside',
        'copy_address_of_login_page',
        *(['open_logout_page'] if type_of_login == 1 else []),
        'info_copied_link_help',
        'copied_link',
        'paste_link',
        'log_in_with_link',
        *without_a_link,
    ]
    assert tab_order(main_window, steps.back_btn, qtbot) == expected
    assert backwards(main_window, steps.back_btn, qtbot) == expected


def test_every_page_works_with_keyboard_and_screen_reader(window_with_courses, qtbot):
    first = window_with_courses.findChild(QToolButton, 'go_to_download')
    problems, orders = {}, {}
    for name in open_every_page(window_with_courses, qtbot):
        let_qt_finish()
        problems[name] = problems_of(window_with_courses)
        orders[name] = tab_order(window_with_courses, first, qtbot)
        assert backwards(window_with_courses, first, qtbot) == orders[name]

    assert {name: found for name, found in problems.items() if found} == {}
    assert orders == {name: NAVIGATION + order for name, order in TAB_ORDER_OF_PAGES.items()}


@pytest.fixture(params=['course options', 'missing files', 'old files'])
def dialog(request, qtbot, window_with_courses):
    config, opts = window_with_courses.config, window_with_courses.opts
    if request.param == 'course options':
        opened = CourseOptionsDialog(config, opts, 303, 'Databases')
        opened.show()
        opened.load_sections_btn.click()
        qtbot.waitUntil(lambda: bool(opened._section_checkboxes), timeout=WAIT_MS)
        opened.first, opened.expected_order = (
            opened.custom_name_input,
            [
                'overwrite_name_with',
                'create_directory_structure',
                'info_download_open_quiz_attempts',
                'download_open_quiz_attempts',
                'section_31',
                'load_sections',
                'cancel',
                'save_course_options',
            ],
        )
    else:
        opened = (MissingFilesDialog if request.param == 'missing files' else OldFilesDialog)(config, opts)
        opened.show()
        qtbot.waitUntil(opened.refresh_btn.isEnabled, timeout=WAIT_MS)
        opened.first, opened.expected_order = opened.tree, ['stored_files', 'refresh', 'close']
    qtbot.addWidget(opened)
    return opened


def test_every_dialog_works_with_keyboard_and_screen_reader(dialog, qtbot):
    assert problems_of(dialog) == []
    assert tab_order(dialog, dialog.first, qtbot) == dialog.expected_order
    assert backwards(dialog, dialog.first, qtbot) == dialog.expected_order


def test_arrow_keys_lead_through_the_courses_and_tab_leads_on(window_with_courses, qtbot):
    page = window_with_courses.config_page
    window_with_courses.act_config.trigger()
    qtbot.waitUntil(lambda: bool(page._course_checkboxes), timeout=WAIT_MS)
    first, second = page._course_rows.values()
    first.checkbox.setFocus()

    qtbot.keyClick(first.checkbox, Qt.Key.Key_Down)
    after_down = window_with_courses.focusWidget()
    qtbot.keyClick(second.checkbox, Qt.Key.Key_Tab)
    after_tab = window_with_courses.focusWidget()
    qtbot.keyClick(second.options_btn, Qt.Key.Key_Up)
    after_up = window_with_courses.focusWidget()

    assert after_down is second.checkbox
    assert after_tab is second.options_btn
    assert after_up is first.options_btn


@pytest.fixture
def long_list(qtbot):
    "A list of 25 rows with one check box each, in the hands of `RowKeys`, and a line before it."
    page = QWidget()
    layout = QVBoxLayout(page)
    before = QLineEdit()
    boxes = [QCheckBox(str(number)) for number in range(25)]
    for widget in (before, *boxes):
        row = QWidget()
        QVBoxLayout(row).addWidget(widget)
        layout.addWidget(row)
    keys = RowKeys(page, 'The arrow keys lead to the other rows.')
    keys.set_rows([[box] for box in boxes], after=before)
    qtbot.addWidget(page)
    page.show()
    # A return would let Python delete the page.
    yield before, boxes
    page.close()


@pytest.mark.parametrize(
    ('start', 'key', 'end'),
    [
        (3, Qt.Key.Key_Down, 4),
        (3, Qt.Key.Key_Up, 2),
        (3, Qt.Key.Key_Home, 0),
        (3, Qt.Key.Key_End, 24),
        (3, Qt.Key.Key_PageDown, 13),
        (13, Qt.Key.Key_PageUp, 3),
        (20, Qt.Key.Key_PageDown, 24),
        (0, Qt.Key.Key_Up, 0),
    ],
    ids=str,
)
def test_keys_of_a_list_lead_to_other_rows(long_list, qtbot, start, key, end):
    _before, boxes = long_list
    boxes[start].setFocus()

    qtbot.keyClick(boxes[start], key)

    assert boxes[start].window().focusWidget() is boxes[end]


def test_list_says_that_the_arrow_keys_work(long_list, qtbot):
    before, boxes = long_list
    with qtbot.waitActive(before.window(), timeout=WAIT_MS):
        before.window().activateWindow()
    before.setFocus()

    qtbot.keyClick(before, Qt.Key.Key_Tab)

    qtbot.waitUntil(QToolTip.isVisible, timeout=WAIT_MS)
    assert QToolTip.text() == 'The arrow keys lead to the other rows.'
    assert boxes[0].accessibleDescription() == 'The arrow keys lead to the other rows.'
    QToolTip.hideText()


def test_full_text_stands_above_its_row(qtbot):
    label = QLabel('Sample')
    qtbot.addWidget(label)
    label.move(100, 300)
    label.show()

    show_full_text(label, label.rect(), 'The whole text')

    (tooltip,) = (top for top in QApplication.topLevelWidgets() if top.inherits('QTipLabel') and top.isVisible())
    assert tooltip.geometry().bottom() < label.mapToGlobal(label.rect().topLeft()).y()
    QToolTip.hideText()


def test_screen_reader_hears_pages_as_buttons_and_each_file_as_a_sentence(window_with_courses, qtbot):
    page = window_with_courses.download_page
    entry = QAccessible.queryAccessibleInterface(window_with_courses.findChild(QToolButton, 'go_to_download'))
    qtbot.keyClick(page.table_view, Qt.Key.Key_Space)
    table = QAccessible.queryAccessibleInterface(page.table_view)
    cells = [table.child(number) for number in range(table.childCount())]
    cells = [cell for cell in cells if cell is not None and cell.role() == QAccessible.Role.Cell]

    assert entry.role() == QAccessible.Role.Button
    assert not entry.state().checkable
    assert entry.text(QAccessible.Text.Description) == 'This page is open'
    assert cells[0].text(QAccessible.Text.Name) == 'Skip intro.pdf'
    assert bool(cells[0].state().checkable)
    assert cells[1].text(QAccessible.Text.Name).startswith('intro.pdf, Databases, 18 ')
    assert cells[1].text(QAccessible.Text.Name).endswith(', New')


def test_announcement_reaches_qt(window, monkeypatch):
    main_window = window()
    events = []
    monkeypatch.setattr(QAccessible, 'isActive', lambda: True)
    monkeypatch.setattr(QAccessible, 'updateAccessibility', events.append)

    main_window.login_page.address_step.continue_btn.click()

    (event,) = events
    if event.type() == QAccessible.Event.Alert:
        # Before Qt 6.8 the reader reads the name of the widget.
        assert event.object().accessibleName() == 'Enter the address of your Moodle.'
    else:
        assert event.message() == 'Enter the address of your Moodle.'


@pytest.mark.parametrize('size', [(640, 460), (800, 600)], ids=str)
def test_after_a_failed_login_the_field_the_button_and_the_reason_are_in_sight(
    german, window, qtbot, fake_moodle, size
):
    main_window = window()
    main_window.resize(*size)
    page = main_window.login_page
    open_ways(page, qtbot, fake_moodle.base_url)
    step = page.ways_step

    enter_password(page, 'student', 'wrong')
    wait_for_the_login(page, qtbot)

    def is_whole(widget):
        return widget.visibleRegion().boundingRect().size() == widget.size()

    qtbot.waitUntil(lambda: is_whole(step.password_input), timeout=WAIT_MS)
    qtbot.waitUntil(lambda: is_whole(step.login_btn), timeout=WAIT_MS)
    qtbot.waitUntil(lambda: is_whole(step.password_message), timeout=WAIT_MS)
    shot(main_window, 'login-error-german')


@pytest.mark.parametrize('font', ['normal font', 'large font'])
@pytest.mark.parametrize(('language', 'name_of_the_courses'), [('german', 'Kurse'), ('english', 'Courses')])
def test_texts_are_not_cut_off_at_800_x_600(request, language, name_of_the_courses, font, qtbot):
    if language == 'german':
        request.getfixturevalue('german')
    if font == 'large font':
        request.getfixturevalue('large_font')
    main_window = request.getfixturevalue('window_with_courses')
    problems = {}
    for name in open_every_page(main_window, qtbot):
        let_qt_finish()
        shot(main_window, name)
        found = cut_off_texts(main_window) + pages_that_scroll_sideways(main_window)
        if found:
            problems[name] = found

    assert main_window.act_config.text() == name_of_the_courses
    assert problems == {}


@pytest.mark.parametrize('font', ['normal font', 'large font'])
@pytest.mark.parametrize('width', [640, 800, 1080])
def test_list_of_files_fits_into_the_page(request, german, font, width, qtbot):
    if font == 'large font':
        request.getfixturevalue('large_font')
    main_window = request.getfixturevalue('window_with_courses')
    main_window.resize(width, 700)
    page = main_window.download_page
    let_qt_finish()
    tasks = TaskTableModel()

    for model in (page._preview_model, tasks):
        page.table_view.show_model(model)
        let_qt_finish()
        columns = [column for column in range(model.columnCount()) if not page.table_view.isColumnHidden(column)]
        assert page.table_view.horizontalScrollBar().maximum() == 0
        assert sum(page.table_view.columnWidth(column) for column in columns) <= page.table_view.viewport().width()
        state_and_name = page.table_view.columnWidth(
            model.COL_STATUS if model.COL_STATUS in columns else model.COL_FILENAME
        )
        metrics = QFontMetrics(scaled_font(1, bold=True))
        # With the margins of the cell, the painter shortens no word of the state.
        room = state_and_name - icon_size() - SPACE_SMALL - 2 * _MARGIN
        assert all(metrics.horizontalAdvance(state) < room for state in model.possible_states())


@pytest.mark.parametrize('font', ['normal font', 'large font'])
def test_dialog_with_many_failed_files_fits_on_a_small_screen(request, german, font, qtbot, window):
    if font == 'large font':
        request.getfixturevalue('large_font')
    sizes = []

    def look(dialog):
        dialog.show()
        let_qt_finish()
        shot(dialog, 'dialog-failed')
        sizes.append(dialog.size())
        assert cut_off_texts(dialog) == []
        assert dialog.details.toPlainText().count('\n') == 199
        # The reason stands at the end of a line.
        assert dialog.details.horizontalScrollBar().maximum() == 0

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('moodle_dl.gui.dialogs.confirm._MessageDialog.exec', look)
        tell(
            window(), 'Einige Dateien fehlen', 'Scanne erneut.', '\n'.join(f'{"lang " * 40}{n}.pdf' for n in range(200))
        )

    assert sizes[0].width() <= 960
    assert sizes[0].height() <= 540


def test_the_focus_never_leaves_the_visible_part_of_a_page(window_with_courses, qtbot):
    window_with_courses.act_settings.trigger()
    page = window_with_courses.settings_page
    page.save_btn.setFocus()

    qtbot.keyClick(page.save_btn, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)

    assert page.cb_verbose.hasFocus() or window_with_courses.focusWidget() is page.cb_verbose
    qtbot.waitUntil(lambda: not page.cb_verbose.visibleRegion().isEmpty(), timeout=WAIT_MS)


def test_new_state_is_in_sight_in_a_small_window(large_font, window_with_courses, qtbot):
    window_with_courses.resize(640, 460)
    page = window_with_courses.download_page
    page.table_view.setFocus()
    scroll = window_with_courses.stack.currentWidget()
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
    was_whole = page.panel.headline.visibleRegion().boundingRect().size() == page.panel.headline.size()

    page._on_download_error('No space left')
    let_qt_finish()

    assert not was_whole
    assert page.panel.headline.visibleRegion().boundingRect().size() == page.panel.headline.size()
