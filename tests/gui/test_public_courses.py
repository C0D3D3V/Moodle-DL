"""Public courses on the page Courses, and the window that finds and adds them."""

import json

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl.gui.dialogs import add_public_course_dialog as dialog_module  # noqa: E402
from moodle_dl.gui.dialogs.add_public_course_dialog import AddPublicCourseDialog  # noqa: E402
from moodle_dl.gui.pages import config_page as config_page_module  # noqa: E402
from moodle_dl.left_out_courses import LeftOutCourse, Reason, whole_list_is_refused  # noqa: E402
from tests.fake_moodle import moodle_error  # noqa: E402
from tests.fake_public_courses import OWN_ID, add_catalogue  # noqa: E402
from tests.gui.helpers import WAIT_MS, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402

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
    assert button.accessibleDescription().startswith('ID 103, Computer Science. You can see its content.')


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
    monkeypatch.setattr(dialog.config, '_write', fail)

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
    dialog.login_btn.click()
    assert dialog.needed_login is not None and not dialog.isVisible()


def test_more_courses_follow_and_the_first_new_one_gets_the_focus(dialog, qtbot, site):
    for number in range(500, 530):
        site.add_to_catalogue(number, f'Seminar {number}', 'Law')
    search(qtbot, dialog, 'seminar')
    assert dialog.number_of_results.text().startswith('Moodle has found 30 courses. Here are the first 20.')

    dialog.more_btn.setFocus()
    dialog.more_btn.click()
    wait_for_the_answer(qtbot, dialog)

    assert len(dialog._rows) == 30
    assert dialog._rows[520].action_btn.hasFocus()
    assert not dialog.more_btn.isVisible()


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


def test_removing_and_undo_keep_the_order_and_unsaved_ticks(open_page, qtbot):
    page = open_page(103, 118, 120)
    page._course_checkboxes[304].click()

    page.public_courses.row_of(118).remove_btn.click()
    assert saved(page.config)['download_public_course_ids'] == [103, 120]
    assert page.removed_message.text() == (
        '"Introduction to Mathematics" is removed and not downloaded any more. Your files stay.'
    )
    assert page.public_courses.row_of(120).remove_btn.hasFocus()

    page.undo_btn.click()
    assert saved(page.config)['download_public_course_ids'] == [103, 118, 120]
    assert page.public_courses.row_of(118).remove_btn.hasFocus()
    assert page.removed_message.isHidden()
    assert page._unsaved_ticks() == {304: False}
    assert saved(page.config)['dont_download_course_ids'] == []


def test_the_last_public_course_leads_the_focus_to_the_button_for_adding(open_page):
    page = open_page(103)

    page.public_courses.row_of(103).remove_btn.click()

    assert page.add_public_course_btn.hasFocus()
    assert page.public_courses.isHidden()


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


def test_a_log_out_empties_the_list(open_page):
    page = open_page(103)

    page.forget_courses()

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
    dialog.close()
