"""Public courses on the page Courses, and the window that finds and adds them."""

import json
import threading

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402
from werkzeug import Response  # noqa: E402

from moodle_dl.gui.dialogs import add_public_course_dialog as dialog_module  # noqa: E402
from moodle_dl.gui.dialogs.add_public_course_dialog import AddPublicCourseDialog  # noqa: E402
from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.pages import config_page as config_page_module  # noqa: E402
from moodle_dl.gui.theme import SPACE  # noqa: E402
from moodle_dl.left_out_courses import LeftOutCourse, Reason, whole_list_is_refused  # noqa: E402
from tests.fake_moodle import moodle_error  # noqa: E402
from tests.fake_public_courses import OWN_ID, add_catalogue  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, is_in_sight, pages_that_scroll_sideways  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def site(fake_moodle):
    return add_catalogue(fake_moodle)


@pytest.fixture
def open_page(window_with_courses, site, qtbot):
    "Opens the page Courses with these public courses. The own ones are 303 and 304."
    window = window_with_courses

    def open_with(*public_ids):
        for course_id in public_ids:
            window.config.add_public_course(course_id, {4711: 'Gone'}.get(course_id, ''))
        with qtbot.waitActive(window, timeout=WAIT_MS):
            window.activateWindow()
        window._navigate(window.PAGE_CONFIG)
        page = window.config_page
        qtbot.waitUntil(lambda: page._courses_loaded and not page._workers.is_running, timeout=WAIT_MS)
        return page

    return open_with


@pytest.fixture
def dialog(open_page, qtbot, monkeypatch):
    page = open_page()
    window = AddPublicCourseDialog(page.config, page.opts, page)
    window.show()
    with qtbot.waitActive(window, timeout=WAIT_MS):
        window.activateWindow()
    yield window
    window.close()


def search(qtbot, dialog, text):
    dialog.course_input.setFocus()
    dialog.course_input.setText(text)
    qtbot.keyClick(dialog.course_input, Qt.Key.Key_Return)
    wait_for_the_answer(qtbot, dialog)


def wait_for_the_answer(qtbot, dialog):
    qtbot.waitUntil(lambda: not dialog._search.is_running and not dialog._checks, timeout=WAIT_MS)


def states(dialog):
    return {id_: (row.state_label.text(), row.action_btn.text()) for id_, row in dialog._rows.items()}


def saved(config):
    with open(config.config_path, encoding='utf-8') as file:
        return json.load(file)


def hold_back(site, function):
    "@return: Set when Moodle was asked, and what lets it answer"
    answer, was_asked, may_answer = site.ws[function], threading.Event(), threading.Event()

    def answer_later(form):
        was_asked.set()
        may_answer.wait(WAIT_MS / 1000)
        return answer(form)

    site.ws[function] = answer_later
    return was_asked, may_answer


def assert_name_gets_the_room_of_the_row(row):
    name, buttons = row.texts.itemAt(0).widget(), row._buttons
    room = row.width() - (0 if row._are_buttons_below else buttons.width_of_one_line())
    assert name.width() >= room - 5 * SPACE
    if not row._are_buttons_below:
        assert buttons.mapTo(row, QPoint(buttons.width(), 0)).x() >= row.width() - SPACE


def assert_fits(window):
    assert cut_off_texts(window) == []
    assert pages_that_scroll_sideways(window) == []


def test_each_found_course_has_a_state_and_one_button(dialog, qtbot):
    dialog.config.add_public_course(118)

    search(qtbot, dialog, 'introduction')

    assert states(dialog) == {
        103: ('You can see its content', 'Add'),
        118: ('Already added', 'Remove'),
        120: ('No access without enrolling', 'Open in Moodle'),
        OWN_ID: ('You are enrolled in it', 'Show in my list'),
    }
    assert dialog.number_of_results.text() == 'Moodle has found 4 courses.'
    assert dialog.course_input.hasFocus() and dialog.isVisible()
    button = dialog._rows[103].action_btn
    assert button.accessibleName() == 'Add: Introduction to Python'
    hint = 'The arrow keys lead to the other courses.'
    assert button.accessibleDescription() == f'ID 103, Computer Science. You can see its content. {hint}'
    dialog._show_state_of(103)
    assert button.accessibleDescription() == f'ID 103, Computer Science. You can see its content. {hint}'


def test_enter_presses_the_button_with_the_focus_and_searches_from_the_field(dialog, qtbot, site):
    search(qtbot, dialog, 'introduction')
    row = dialog._rows[103]
    row.action_btn.setFocus()
    searches = len(site.calls_of('core_course_search_courses'))

    qtbot.keyClick(row.action_btn, Qt.Key.Key_Return)
    wait_for_the_answer(qtbot, dialog)

    assert saved(dialog.config)['download_public_course_ids'] == [103]
    assert dialog._rows[103] is row and row.action_btn.hasFocus()
    assert len(site.calls_of('core_course_search_courses')) == searches
    search(qtbot, dialog, 'introduction')
    assert len(site.calls_of('core_course_search_courses')) == searches + 1


@pytest.mark.parametrize('error', [moodle_error('codingerror', 'Broken'), Response('', status=403)])
def test_a_failed_check_names_the_course_and_promises_nothing(dialog, qtbot, site, error):
    search(qtbot, dialog, 'introduction')
    site.ws['core_course_get_contents'] = error

    dialog._rows[103].action_btn.click()
    wait_for_the_answer(qtbot, dialog)

    assert dialog.message.text().startswith(
        '"Introduction to Python" was not added. Your Moodle has a problem at the moment. Try again later.\n'
    )
    assert states(dialog)[103] == ('', 'Add')


def test_a_lost_connection_during_a_check_is_told_with_the_course(dialog, qtbot):
    search(qtbot, dialog, '103')

    dialog._show_error(ConnectionError('refused'), 'Introduction to Python')

    assert dialog.message.text() == (
        '"Introduction to Python" was not added. Moodle-DL could not reach your Moodle. Check your internet connection'
        ' and try again.'
    )


def test_add_and_remove_keep_the_focus_and_are_read_out(dialog, qtbot, monkeypatch):
    announced = []
    monkeypatch.setattr(dialog_module, 'announce', lambda _widget, text: announced.append(text))
    search(qtbot, dialog, '103')
    button = dialog._rows[103].action_btn
    button.setFocus()

    button.click()
    assert states(dialog)[103] == ('Moodle is being asked...', 'Add')
    wait_for_the_answer(qtbot, dialog)
    assert states(dialog)[103] == ('Added, the next scan finds its files', 'Remove')
    assert saved(dialog.config)['download_public_course_ids'] == [103]

    button.click()
    assert saved(dialog.config)['download_public_course_ids'] == []
    assert button.hasFocus()
    assert announced[-2:] == ['Introduction to Python is added.', 'Introduction to Python is removed.']


def test_a_course_whose_content_is_refused_is_not_saved(dialog, qtbot, site):
    search(qtbot, dialog, '103')
    site.openable_ids.discard(103)

    dialog._rows[103].action_btn.click()
    wait_for_the_answer(qtbot, dialog)

    assert states(dialog)[103] == ('No access without enrolling', 'Open in Moodle')
    assert 'download_public_course_ids' not in saved(dialog.config)


def test_a_check_that_ends_after_the_window_was_closed_saves_nothing(dialog, qtbot):
    search(qtbot, dialog, '103')

    dialog._rows[103].action_btn.click()
    slot = dialog._checks[103]
    dialog.reject()
    qtbot.waitUntil(lambda: not slot.is_running, timeout=WAIT_MS)

    assert 'download_public_course_ids' not in saved(dialog.config)


def test_a_failed_save_is_told_and_the_course_can_be_tried_again(dialog, qtbot, monkeypatch):
    def fail(*_args):
        raise OSError(28, 'No space left on device')

    search(qtbot, dialog, '103')
    monkeypatch.setattr(dialog.config._file, 'replace', fail)

    dialog._rows[103].action_btn.click()
    wait_for_the_answer(qtbot, dialog)

    assert dialog.message.text().startswith('This could not be saved.')
    assert states(dialog)[103] == ('You can see its content', 'Add')


@pytest.mark.parametrize(
    ('typed', 'text'),
    [
        (' ', 'Type a name, an address or a number.'),
        ('https://other.example/course/view.php?id=1&token=abc', 'This address leads to other.example, but you are'),
        ('{site}mod/quiz/view.php?id=1', 'This is not the address of a course.'),
    ],
)
def test_an_unusable_text_asks_moodle_nothing(dialog, qtbot, site, typed, text):
    site.calls.clear()

    search(qtbot, dialog, typed.format(site=site.base_url))

    assert dialog.message.text().startswith(text)
    assert 'abc' not in dialog.message.text()
    assert dialog.course_input.hasFocus()
    assert site.calls == []


@pytest.mark.parametrize(
    ('typed', 'title'), [('4711', 'Moodle shows no course with the number 4711'), ('xyz', 'No course found')]
)
def test_nothing_found_says_what_to_do(dialog, qtbot, typed, title):
    search(qtbot, dialog, typed)

    assert dialog.no_results.text().startswith(title)
    assert dialog.no_results.isVisible() and not dialog.results.isVisible()


def test_a_refused_search_and_an_expired_login_are_explained(dialog, qtbot, site):
    site.ws['core_course_search_courses'] = moodle_error('codingerror', 'Broken')
    search(qtbot, dialog, 'python')
    assert dialog.message.text().startswith('Your Moodle does not let Moodle-DL search.')
    assert not dialog.login_btn.isVisible()

    site.expire_login()
    search(qtbot, dialog, 'python')
    assert dialog.message.text() == 'Your login has expired. Log in again, then add the course.'
    assert not dialog.search_btn.property('kind') and dialog.search_btn.isDefault()
    search(qtbot, dialog, ' ')
    assert dialog.search_btn.property('kind') == 'primary'
    search(qtbot, dialog, 'python')
    dialog.login_btn.click()
    assert dialog.needed_login is not None and not dialog.isVisible()


def test_more_courses_follow_and_the_first_new_one_gets_the_focus(dialog, qtbot, site):
    for number in range(500, 530):
        site.add_to_catalogue(number, f'Seminar {number}', 'Law')
    search(qtbot, dialog, 'seminar')
    assert dialog.number_of_results.text().startswith('Moodle has found 30 courses. Here are the first 20.')

    dialog.more_btn.setFocus()
    dialog.more_btn.click()
    dialog.more_btn.click()
    wait_for_the_answer(qtbot, dialog)

    assert len(site.calls_of('core_course_search_courses')) == 2
    assert len(dialog._rows) == 30
    assert dialog._rows[520].action_btn.hasFocus()
    assert not dialog.more_btn.isVisible()


def test_the_button_for_more_courses_says_that_it_works_only_while_it_does(dialog, qtbot, site, monkeypatch):
    announced = []
    for number in range(500, 530):
        site.add_to_catalogue(number, f'Seminar {number}', 'Law')
    search(qtbot, dialog, 'seminar')
    button = dialog.more_btn
    button.setFocus()
    site.ws['core_course_search_courses'] = moodle_error('codingerror', 'Broken')
    monkeypatch.setattr(dialog_module, 'announce', lambda _widget, text: announced.append(text))

    button.click()
    assert (button.text(), announced) == ('Moodle is searching...', ['Moodle is searching...'])
    wait_for_the_answer(qtbot, dialog)
    assert (button.text(), button.accessibleDescription()) == ('Show 20 more', '')
    assert button.hasFocus() and len(dialog._rows) == 20

    button.click()
    search(qtbot, dialog, 'xyz')
    assert button.text() == 'Show 20 more'


def test_tab_leads_from_an_error_to_the_list_below_it(dialog, qtbot, site):
    search(qtbot, dialog, 'introduction')
    site.expire_login()
    dialog._rows[103].action_btn.click()
    wait_for_the_answer(qtbot, dialog)
    dialog.login_btn.setFocus()

    qtbot.keyClick(dialog.login_btn, Qt.Key.Key_Tab)

    assert dialog.focusWidget() in [row.action_btn for row in dialog._rows.values()]


def test_the_page_lists_the_public_courses_with_their_problems(open_page):
    page = open_page(103, 120, 4711, OWN_ID)

    texts = {row.course_id: (row.name, row.state_label.text()) for row in page.public_courses.rows}
    assert texts[103] == ('Introduction to Python', '')
    assert texts[120][1] == 'Moodle does not let you see its content at the moment.'
    assert texts[4711] == ('Gone', 'Moodle does not show it at the moment. It is gone, or you may not see it.')
    assert texts[OWN_ID][1].startswith('You are enrolled in it by now.')
    assert page.tabs.tabText(0) == 'Which courses (2 of 2)'
    remove = page.public_courses.row_of(120).remove_btn
    assert remove.accessibleName() == 'Remove: Introduction to Law'
    assert remove.accessibleDescription().startswith('ID 120, public course. Moodle does not let you see')


@pytest.mark.parametrize('width', [800, 1400])
def test_the_name_of_a_course_gets_the_room_of_its_row(open_page, qtbot, width):
    page = open_page(103, 4711)
    page.window().resize(width, 800)
    let_qt_finish()

    without_state, with_state = page.public_courses.rows
    assert not without_state.state_label.isVisible() and with_state.state_label.isVisible()
    assert_name_gets_the_room_of_the_row(without_state)
    assert_name_gets_the_room_of_the_row(with_state)
    assert without_state.remove_btn.mapTo(page, QPoint()).x() == with_state.remove_btn.mapTo(page, QPoint()).x()


@pytest.mark.parametrize('width', [420, 780])
def test_the_name_of_a_found_course_gets_the_room_of_its_row(dialog, qtbot, width):
    dialog.resize(width, 560)
    search(qtbot, dialog, 'introduction')
    dialog._set_state(dialog._rows[118].course, dialog_module.CourseState.UNKNOWN)
    let_qt_finish()

    assert not dialog._rows[118].state_label.isVisible()
    for row in dialog._rows.values():
        assert_name_gets_the_room_of_the_row(row)


def test_a_change_while_the_list_loads_stays(open_page, qtbot, site):
    page = open_page(103, 118)
    was_asked, may_answer = hold_back(site, 'core_course_get_courses_by_field')
    page.fetch_btn.click()
    qtbot.waitUntil(was_asked.is_set, timeout=WAIT_MS)

    page.public_courses.row_of(118).remove_btn.click()
    page.config.add_public_course(120, 'Introduction to Law')
    assert page.courses_status.text() == 'Your courses are loading...'
    may_answer.set()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    assert [row.name for row in page.public_courses.rows] == ['Introduction to Python', 'Introduction to Law']
    assert page.removed_message.isVisible()
    page.undo_btn.click()
    assert saved(page.config)['download_public_course_ids'] == [103, 118, 120]
    assert [row.course_id for row in page.public_courses.rows] == [103, 118, 120]


def test_removing_and_undo_keep_the_order_and_unsaved_ticks(open_page, qtbot):
    page = open_page(103, 118, 120)
    page._course_checkboxes[304].click()

    page.public_courses.row_of(118).remove_btn.click()
    assert saved(page.config)['download_public_course_ids'] == [103, 120]
    assert page.removed_message.text() == (
        '"Introduction to Mathematics" is removed and not downloaded any more. Your files stay.'
    )
    assert page.public_courses.row_of(120).remove_btn.hasFocus()
    qtbot.keyClick(page.public_courses.row_of(120).remove_btn, Qt.Key.Key_Tab)
    assert page.undo_btn.hasFocus()

    page.undo_btn.click()
    assert saved(page.config)['download_public_course_ids'] == [103, 118, 120]
    assert page.public_courses.row_of(118).remove_btn.hasFocus()
    assert page.removed_message.isHidden()
    assert page._unsaved_ticks() == {304: False}
    assert saved(page.config)['dont_download_course_ids'] == []


def test_undo_shows_a_course_that_the_filter_hides(open_page):
    page = open_page(103, 118)
    page.public_courses.row_of(118).remove_btn.click()
    page.course_filter_input.setText('python')

    page.undo_btn.click()

    assert page.public_courses.row_of(118).remove_btn.hasFocus()
    assert page.public_courses.row_of(118).isVisible()


@pytest.mark.parametrize('control', ['course_304', 'course_options_304', 'remove_public_course_118'])
def test_a_control_of_a_row_keeps_the_focus_when_the_list_is_replaced(open_page, qtbot, site, control):
    page = open_page(103, 118)
    was_asked, may_answer = hold_back(site, 'core_course_get_courses_by_field')
    page.fetch_btn.click()
    qtbot.waitUntil(was_asked.is_set, timeout=WAIT_MS)
    before = page.findChild(QWidget, control)
    before.setFocus()

    may_answer.set()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    assert page.focusWidget().objectName() == control
    assert page.focusWidget() is not before


def test_after_an_expired_login_no_button_adds_a_course(open_page, qtbot, site):
    site.ws['core_enrol_get_users_courses'] = []
    page = open_page(103)
    site.expire_login()
    page.fetch_btn.click()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    page.public_courses.row_of(103).remove_btn.click()

    assert not page.add_public_course_btn.isVisible() and not page.add_first_public_course_btn.isVisible()
    assert page.login_needed_message.isVisible()
    assert page.undo_btn.hasFocus()
    shot(page.window(), 'last-public-course-removed-after-an-expired-login')


def remove_the_only_course_and_load(page, qtbot, site, outcome):
    "@return: Lets Moodle answer, and waits for the page"
    was_asked, may_answer = hold_back(site, 'core_webservice_get_site_info')
    if outcome == 'fails':
        site.ws['core_enrol_get_users_courses'] = moodle_error('codingerror', 'Broken')
    page.public_courses.row_of(103).remove_btn.click()
    page.fetch_btn.click()
    qtbot.waitUntil(was_asked.is_set, timeout=WAIT_MS)
    if outcome == 'login expired':
        site.expire_login()

    def answer():
        may_answer.set()
        qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    return answer


def assert_course_is_back(page, explanation):
    let_qt_finish()
    remove_btn = page.public_courses.row_of(103).remove_btn
    assert remove_btn.hasFocus() and is_in_sight(remove_btn)
    assert explanation.isVisible() and explanation.visibleRegion().boundingRect() == explanation.rect()
    assert saved(page.config)['download_public_course_ids'] == [103]


@pytest.mark.parametrize('outcome', ['fails', 'login expired'])
def test_undo_after_a_failed_load_shows_the_course_and_the_reason(open_page, qtbot, site, outcome):
    site.ws['core_enrol_get_users_courses'] = []
    page = open_page(103)
    remove_the_only_course_and_load(page, qtbot, site, outcome)()
    assert page.no_courses.isVisible()

    page.undo_btn.click()

    explanation = page.courses_status if outcome == 'fails' else page.login_needed_message
    assert_course_is_back(page, explanation)
    assert page.courses_status.isVisible() is (outcome == 'fails')
    if outcome == 'fails':
        assert page.courses_status.text().startswith('Your courses could not be loaded.')
    assert not page.add_public_course_btn.isVisible()
    shot(page.window(), 'undo-after-loading')


def test_undo_during_a_load_that_fails_shows_the_course_and_the_error(open_page, qtbot, site):
    site.ws['core_enrol_get_users_courses'] = []
    page = open_page(103)
    answer = remove_the_only_course_and_load(page, qtbot, site, 'fails')

    page.undo_btn.click()
    assert_course_is_back(page, page.courses_status)
    assert page.courses_status.text() == 'Your courses are loading...'
    answer()

    assert_course_is_back(page, page.courses_status)
    assert page.courses_status.text().startswith('Your courses could not be loaded.')


@pytest.mark.parametrize('fails', [True, False])
def test_the_last_course_removed_during_a_load_can_be_put_back(open_page, qtbot, site, fails):
    site.ws['core_enrol_get_users_courses'] = []
    page = open_page(103)
    if fails:
        site.ws['core_enrol_get_users_courses'] = moodle_error('codingerror', 'Broken')
    was_asked, may_answer = hold_back(site, 'core_webservice_get_site_info')
    page.fetch_btn.click()
    qtbot.waitUntil(was_asked.is_set, timeout=WAIT_MS)
    page.public_courses.row_of(103).remove_btn.click()

    may_answer.set()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    assert page.no_courses.isVisible()
    assert page.undo_btn.hasFocus()

    page.undo_btn.click()
    assert_course_is_back(page, page.courses_status)
    if fails:
        assert page.courses_status.text().startswith('Your courses could not be loaded.')


def test_the_last_public_course_leads_the_focus_to_the_button_for_adding(open_page):
    page = open_page(103)

    page.public_courses.row_of(103).remove_btn.click()

    assert page.add_public_course_btn.hasFocus()
    assert page.public_courses.isHidden()


def test_without_own_courses_the_last_public_one_can_be_put_back(open_page, site):
    site.ws['core_enrol_get_users_courses'] = []
    page = open_page(103)

    page.public_courses.row_of(103).remove_btn.click()
    assert page.no_courses.isVisible() and page.removed_message.isVisible()
    assert page.add_first_public_course_btn.hasFocus()
    shot(page.window(), 'last-public-course-removed')

    page.undo_btn.click()
    assert page.public_courses.row_of(103).remove_btn.hasFocus()


def test_the_message_about_a_removed_course_comes_into_sight(large_font, german, open_page):
    page = open_page(118, 4711, 103)
    page.public_courses.row_of(103).remove_btn.setFocus()
    let_qt_finish()

    page.public_courses.row_of(103).remove_btn.click()
    let_qt_finish()

    assert is_in_sight(page.removed_message)
    focused = page.public_courses.row_of(4711).remove_btn
    assert focused.hasFocus() and focused.visibleRegion().boundingRect() == focused.rect()


def test_the_arrow_keys_lead_from_the_own_to_the_public_courses(open_page, qtbot):
    page = open_page(103, 118)
    page._course_rows[304].options_btn.setFocus()

    qtbot.keyClick(page._course_rows[304].options_btn, Qt.Key.Key_Down)
    assert page.public_courses.row_of(103).remove_btn.hasFocus()

    page.course_filter_input.setText('mathematics')
    assert page.public_courses.row_of(118).isVisible() and not page.public_courses.row_of(103).isVisible()
    assert page.no_match.isHidden()
    page.course_filter_input.setText('algebra')
    assert page.public_courses.isHidden()


def test_only_public_courses_are_shown_without_own_ones(open_page, site):
    site.ws['core_enrol_get_users_courses'] = []
    page = open_page(103)

    assert page.courses_status.text() == 'Moodle lists no course in which you are enrolled.'
    assert page.public_courses.isVisible()
    assert not page.radio_blacklist.isEnabled()


def test_without_any_course_the_first_public_one_can_be_added(open_page, site):
    site.ws['core_enrol_get_users_courses'] = []
    page = open_page()

    assert page.add_first_public_course_btn.isVisible()


def test_a_refused_list_keeps_the_rows(open_page, site):
    site.ws['core_course_get_courses_by_field'] = moodle_error('codingerror', 'Broken')
    page = open_page(4711)

    assert page.courses_status.text().startswith('Moodle does not answer the question about public courses')
    assert page.public_courses.rows[0].state_label.text() == ''

    page.config.add_public_course(118, 'Introduction to Mathematics')
    page._show_public_courses()
    page.public_courses.row_of(4711).remove_btn.click()
    assert page.courses_status.text().startswith('Moodle does not answer the question about public courses')
    page.public_courses.row_of(118).remove_btn.click()
    assert page.courses_status.isHidden()


def test_a_change_keeps_what_the_page_says_about_loading(open_page, qtbot, site):
    page = open_page(103)
    site.ws['core_enrol_get_users_courses'] = moodle_error('codingerror', 'Broken')
    page.fetch_btn.click()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    page.public_courses.row_of(103).remove_btn.click()

    assert page.courses_status.text().startswith('Your courses could not be loaded.')
    assert page.undo_btn.hasFocus()


def test_an_old_moodle_is_not_called_a_problem_of_the_moment(open_page, site):
    site.site_version = '2016052300'
    page = open_page(103)

    assert page.courses_status.text() == ('Your Moodle is too old for public courses. They need Moodle 3.2 or newer.')


def test_a_course_that_is_new_in_the_list_gets_the_focus(open_page, qtbot, site):
    page = open_page()
    site.ws['core_enrol_get_users_courses'].append({'id': 103, 'fullname': 'Introduction to Python'})

    page._show_own_course(103)
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    assert page._course_checkboxes[103].hasFocus()


def test_a_log_out_empties_the_list(open_page):
    page = open_page(103)
    row = page._course_rows[304]

    page.forget_courses()

    assert row.isHidden()
    assert page.public_courses.rows == [] and page.public_courses.isHidden()


def test_the_window_leads_back_to_the_page(open_page, monkeypatch):
    page = open_page()

    def add_and_show_own(dialog):
        dialog.config.add_public_course(103, 'Introduction to Python')
        dialog.added[103] = dialog_module.FoundCourse(
            103, 'Introduction to Python', '', dialog_module.CourseState.ADDED
        )
        dialog.has_changed_the_choice = True
        dialog.own_course_to_show = 304

    monkeypatch.setattr(config_page_module, 'run_dialog', add_and_show_own)
    page.course_filter_input.setText('xyz')
    page.add_public_course_btn.click()

    assert [row.course_id for row in page.public_courses.rows] == [103]
    assert page._course_checkboxes[304].hasFocus()
    assert page.course_filter_input.text() == ''


def test_the_hint_about_a_left_out_course_leads_to_it(window_with_courses, site, qtbot):
    window = window_with_courses
    window.config.add_public_course(103)
    window.config.add_public_course(4711)
    with qtbot.waitActive(window, timeout=WAIT_MS):
        window.activateWindow()
    message = window.download_page.left_out_courses_message
    message.show_courses([LeftOutCourse(4711, Reason.NOT_SHOWN)], is_announced=False)

    message.show_public_btn.click()
    page = window.config_page
    qtbot.waitUntil(lambda: page._courses_loaded and not page._workers.is_running, timeout=WAIT_MS)

    assert page.isVisible()
    assert page.public_courses.row_of(4711).remove_btn.hasFocus()


@pytest.mark.parametrize('course', [LeftOutCourse(304, Reason.NO_CONTENT, True), whole_list_is_refused('')])
def test_the_hint_has_no_way_to_what_can_not_be_removed(window_with_courses, course):
    message = window_with_courses.download_page.left_out_courses_message

    message.show_courses([course], is_announced=False)

    assert message.show_public_btn.isHidden()


@pytest.mark.parametrize('font', ['usual', 'large'])
def test_everything_fits_in_german(font, german, request, qtbot, site):
    if font == 'large':
        request.getfixturevalue('large_font')
    page = request.getfixturevalue('open_page')(103, 120, 4711)
    page.public_courses.row_of(4711).remove_btn.setFocus()
    shot(page.window(), 'public-courses')
    assert_fits(page.window())
    page.public_courses.row_of(103).remove_btn.click()
    shot(page.window(), 'public-course-removed')
    assert_fits(page.window())

    for number in range(500, 530):
        site.add_to_catalogue(number, f'Seminar {number} with a rather long name for the students of economics', 'Law')
    dialog = AddPublicCourseDialog(page.config, page.opts, page)
    qtbot.addWidget(dialog)
    dialog.show()
    for name, text in (('found', 'introduction'), ('many', 'seminar'), ('none', 'xyz'), ('other', 'https://a.example')):
        search(qtbot, dialog, text)
        shot(dialog, f'add-public-course-{name}')
        assert_fits(dialog)
        if name in ('none', 'many'):
            let_qt_finish()
            assert is_in_sight(dialog.no_results if name == 'none' else dialog._rows[500], dialog.course_input)
    site.ws['core_course_get_contents'] = moodle_error('codingerror', 'Broken')
    search(qtbot, dialog, 'python')
    dialog._rows[103].action_btn.click()
    wait_for_the_answer(qtbot, dialog)
    shot(dialog, 'add-public-course-failed')
    assert_fits(dialog)
    dialog.close()


def damage_the_file(page):
    with open(page.config.config_path, 'w', encoding='utf-8') as file:
        file.write('{"token": "a-token",,}')


def remove_a_public_course(page):
    "The first press only says that the file is damaged."
    page.public_courses.row_of(118).remove_btn.click()
    page.public_courses.row_of(118).remove_btn.click()


def save_the_options_of_a_course(page):
    options = CourseOptionsDialog(page.config, page.opts, 303, 'Databases', page)
    options.save_btn.click()
    options.save_btn.click()


@pytest.mark.parametrize('save', [remove_a_public_course, save_the_options_of_a_course])
def test_after_a_damaged_file_was_replaced_an_option_can_be_switched_on_again(open_page, save):
    page = open_page(118)
    page.config.set_property('download_submissions', True)
    page.config.set_property('download_lessons', True)
    page.discard_changes()
    page.opt_forums.click()
    page.opt_lessons.click()
    forums = page.opt_forums.isChecked()
    damage_the_file(page)

    save(page)
    let_qt_finish()

    assert not page.opt_submissions.isChecked()
    assert not page.opt_lessons.isChecked()
    assert page.opt_forums.isChecked() is forums
    assert page.has_unsaved_changes()
    page.opt_submissions.click()
    page.save_btn.click()
    assert saved(page.config)['download_submissions'] is True
    assert saved(page.config)['download_forums'] is forums
    assert not saved(page.config).get('download_lessons')


def test_a_lost_option_without_an_effect_is_shown_as_off_too(open_page):
    page = open_page(118, 120)
    page.config.set_property('download_submissions', True)
    damage_the_file(page)
    remove_a_public_course(page)
    let_qt_finish()
    page.config.set_property('download_open_quiz_attempts', True)
    page.discard_changes()
    note = page.config.get_switched_off()
    damage_the_file(page)

    page.public_courses.row_of(120).remove_btn.click()
    page.public_courses.row_of(120).remove_btn.click()
    let_qt_finish()

    assert page.config.get_switched_off() == note
    assert not page.opt_open_attempts.isChecked()


@pytest.mark.parametrize(
    ('above', 'below'), [('opt_lessons', 'opt_all_lesson_pages'), ('opt_quizzes', 'opt_open_attempts')]
)
def test_an_option_below_another_one_keeps_the_focus_when_the_file_was_replaced(open_page, above, below):
    page = open_page(118)
    page.config.set_property('download_submissions', True)
    page.discard_changes()
    page.tabs.setCurrentWidget(page.options_tab)
    option = getattr(page, below)
    getattr(page, above).click()
    option.click()
    damage_the_file(page)
    remove_a_public_course(page)
    option.setFocus()
    let_qt_finish()

    assert not page.opt_submissions.isChecked()
    assert option.isChecked()
    assert page.window().focusWidget() is option
