"""What a page looks like after an action: a message appears, often with a long error, and the user has to see it."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QAccessible, QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QLabel  # noqa: E402

from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.widgets.adaptive import TextLabel  # noqa: E402
from moodle_dl.gui.widgets.page_scroll import page_scroll_around  # noqa: E402
from tests.gui.helpers import WAIT_MS, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, is_in_sight, pages_that_scroll_sideways  # noqa: E402

pytestmark = pytest.mark.gui

NO_INTERNET = (
    "HTTPSConnectionPool(host='moodle.a-university-with-a-long-name.example', port=443): Max retries exceeded with url:"
    ' /webservice/rest/server.php (Caused by NewConnectionError("HTTPSConnection(host='
    "'moodle.a-university-with-a-long-name.example', port=443): Failed to establish a new connection: [Errno 111]"
    ' Connection refused"))'
)


@pytest.fixture(params=['normal-font', 'large-font'])
def small_german_window(request, german, qtbot):
    if request.param == 'large-font':
        request.getfixturevalue('large_font')
    main_window = request.getfixturevalue('window_with_courses')
    main_window.resize(800, 600)
    main_window.name_of_the_font = request.param
    with qtbot.waitActive(main_window, timeout=2000):
        main_window.activateWindow()
    return main_window


def problems_after(main_window, qtbot, name: str) -> list[str]:
    qtbot.wait(100)
    shot(main_window, f'after-{name}-{main_window.name_of_the_font}')
    return cut_off_texts(main_window) + pages_that_scroll_sideways(main_window)


@pytest.fixture
def failing_write(monkeypatch):
    "The file with the settings can not be written from the call on."

    def start_to_fail():
        def fail(*_args):
            raise PermissionError(13, 'Permission denied', f'/home/robin/{"a-long-folder-" * 6}/config.json')

        monkeypatch.setattr('moodle_dl.config.ConfigHelper._write', fail)

    return start_to_fail


def problems_of_the_bar(bar) -> list[str]:
    problems = [] if is_in_sight(bar.message) else [f'out of sight: {bar.message.text()}']
    is_beside_the_button = bar.message.geometry().bottom() >= bar.save_btn.y()
    letters = bar.message.width() // bar.fontMetrics().averageCharWidth()
    if is_beside_the_button and letters < 40 and bar.message.width() < bar.message.maximumWidth():
        problems.append(f'only {letters} letters fit beside the button')
    return problems


def test_errors_fit_into_every_page(small_german_window, qtbot, failing_write):
    window = small_german_window
    problems = {}

    window.download_page._on_fetch_error(NO_INTERNET)
    problems['failed-scan'] = problems_after(window, qtbot, 'failed-scan')
    window.download_page._on_download_error(NO_INTERNET)
    problems['failed-download'] = problems_after(window, qtbot, 'failed-download')
    page = window.config_page
    window.act_config.trigger()
    qtbot.waitUntil(lambda: bool(page._course_checkboxes) and not page._workers.is_running, timeout=WAIT_MS)
    page._on_fetch_error(NO_INTERNET)
    problems['courses-not-loaded-again'] = problems_after(window, qtbot, 'courses-not-loaded-again')
    page.forget_courses()
    page._on_fetch_error(NO_INTERNET)
    problems['courses-not-loaded'] = problems_after(window, qtbot, 'courses-not-loaded')
    page.save_btn.click()
    problems['choice-saved'] = problems_after(window, qtbot, 'choice-saved') + problems_of_the_bar(page.save_bar)
    failing_write()
    page.save_btn.click()
    problems['choice-not-saved'] = problems_after(window, qtbot, 'choice-not-saved') + problems_of_the_bar(
        page.save_bar
    )
    window.act_settings.trigger()
    window.settings_page.save_btn.click()
    problems['settings-not-saved'] = problems_after(window, qtbot, 'settings-not-saved')
    problems['settings-not-saved'] += problems_of_the_bar(window.settings_page.save_bar)
    window._set_logged_in(False)
    window._navigate(window.PAGE_LOGIN)
    window.login_page._on_worker_login_failed(NO_INTERNET)
    problems['login-failed'] = problems_after(window, qtbot, 'login-failed')

    assert {name: found for name, found in problems.items() if found} == {}


def test_saving_fits_into_the_page(small_german_window, qtbot):
    window = small_german_window

    window.act_settings.trigger()
    window.settings_page.save_btn.click()
    after_saving = problems_after(window, qtbot, 'settings-saved')
    bar = window.settings_page.save_bar
    is_above_the_button = bar.message.geometry().bottom() < bar.save_btn.y()
    window.settings_page.lang_combo.setCurrentIndex(1)
    window.settings_page.save_btn.click()
    after_a_new_language = problems_after(window, qtbot, 'language-saved')

    assert after_saving == []
    assert is_above_the_button == (window.name_of_the_font == 'large-font')
    assert after_a_new_language == []


@pytest.fixture
def failing_test_message(monkeypatch):
    def fail(*_args):
        raise ConnectionError(NO_INTERNET)

    monkeypatch.setattr('moodle_dl.notifications.send_test_message', fail)


def is_whole(widget) -> bool:
    return widget.visibleRegion().boundingRect().size() == widget.size()


def name_of(field) -> QLabel:
    return next(label for label in field.parentWidget().findChildren(QLabel) if label.buddy() is field)


def is_as_near_as_possible(message) -> bool:
    "In sight, or the page has moved down until the name of the field is at its upper edge."
    scroll = page_scroll_around(message)
    return (
        is_in_sight(message) or name_of(message.window().focusWidget()).mapTo(scroll.viewport(), QPoint(0, 0)).y() <= 1
    )


def test_every_action_of_a_channel_brings_its_message_into_sight(
    small_german_window, qtbot, failing_test_message, failing_write
):
    window = small_german_window
    window.act_notifications.trigger()
    page = window.notifications_page
    problems = {}

    def press(name: str, panel, button, field_to_correct=None):
        page.tabs.currentWidget().ensureWidgetVisible(button)
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(button.isEnabled, timeout=WAIT_MS)
        found = problems_after(window, qtbot, name)
        if not panel.status.text():
            found.append('no message')
        elif field_to_correct is None and not is_in_sight(panel.status):
            found.append(f'out of sight: {panel.status.text()}')
        if field_to_correct is not None and not (
            field_to_correct.hasFocus()
            and is_whole(field_to_correct)
            and is_whole(name_of(field_to_correct))
            and is_as_near_as_possible(panel.status)
        ):
            found.append(f'the field with the focus or its message is out of sight: {field_to_correct.objectName()}')
        problems[name] = found

    telegram = page.telegram
    press('empty-test', telegram, telegram.test_btn, telegram.token_input)
    press('empty-save', telegram, telegram.save_btn, telegram.token_input)
    telegram.token_input.setText('123456:demo')
    telegram.chat_id_input.setText('7')
    press('save', telegram, telegram.save_btn)
    press('test', telegram, telegram.test_btn)
    press('pause', telegram, telegram.pause_btn)
    press('save-paused', telegram, telegram.save_btn)
    press('test-paused', telegram, telegram.test_btn)
    press('turn-on', telegram, telegram.pause_btn)
    page.tabs.setCurrentIndex(2)
    press('empty-mail', page.mail, page.mail.test_btn, page.mail.sender_input)
    page.tabs.setCurrentIndex(5)
    press('length', page.length, page.length.save_btn)
    failing_write()
    press('length-not-saved', page.length, page.length.save_btn)
    page.tabs.setCurrentIndex(0)
    press('not-paused', telegram, telegram.pause_btn)

    assert {name: found for name, found in problems.items() if found} == {}


def test_the_result_of_a_test_does_not_take_a_field_away_from_who_types(large_font, window_with_courses, qtbot):
    window_with_courses.act_notifications.trigger()
    panel = window_with_courses.notifications_page.telegram
    panel.token_input.setFocus()
    qtbot.wait(50)

    panel._on_test_failed(NO_INTERNET)
    qtbot.wait(50)

    assert not panel.token_input.visibleRegion().isEmpty()


def test_a_dialog_says_that_its_options_were_not_saved(window_with_courses, qtbot, failing_write):
    dialog = CourseOptionsDialog(window_with_courses.config, window_with_courses.opts, 303, 'Databases')
    qtbot.addWidget(dialog)
    dialog.show()
    failing_write()

    dialog.save_btn.click()
    qtbot.wait(50)

    assert dialog.isVisible()
    assert dialog.sections_status.text().startswith('This could not be saved.')
    assert is_in_sight(dialog.sections_status)


ADDRESS = 'https://moodle.example/' + 'a' * 150


@pytest.fixture
def narrow_label(qtbot):
    label = TextLabel(f'Not found: {ADDRESS}\nTry \N{GRINNING FACE} again')
    label.make_selectable()
    qtbot.addWidget(label)
    label.resize(200, label.height())
    label.show()
    return label


def test_a_long_word_is_broken_and_nobody_reads_or_copies_the_breaks(narrow_label, qtbot):
    label = narrow_label
    line = label.fontMetrics().lineSpacing()
    shown = QLabel.text(label)

    label.setSelection(0, len(shown.encode('utf-16-le')) // 2)
    label.setFocus()
    qtbot.keyClick(label, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)

    assert '\u200b' in shown
    assert label.minimumSizeHint().width() < 300
    assert label.height() > 5 * line
    assert label.text() == f'Not found: {ADDRESS}\nTry \N{GRINNING FACE} again'
    assert QAccessible.queryAccessibleInterface(label).text(QAccessible.Text.Name) == label.text()
    assert QGuiApplication.clipboard().text() == label.text()


def test_a_copy_of_another_program_stays_as_it_is(narrow_label):
    narrow_label.setSelection(0, 40)

    QGuiApplication.clipboard().setText('from\u200belsewhere')

    assert QGuiApplication.clipboard().text() == 'from\u200belsewhere'


def test_a_word_is_whole_again_when_there_is_room(narrow_label):
    narrow_label.resize(3000, 50)

    # Without a break Qt itself reads the text, and no name of our own hides later changes.
    assert narrow_label.accessibleName() == ''
    assert narrow_label.minimumHeight() == 2 * narrow_label.fontMetrics().height()


def test_a_normal_word_is_never_broken(qtbot):
    label = TextLabel('Benachrichtigungen')
    qtbot.addWidget(label)
    whole = label.fontMetrics().horizontalAdvance(label.text())

    assert label.minimumSizeHint().width() >= whole
