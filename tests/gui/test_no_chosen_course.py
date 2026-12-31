"""A choice without any course can be saved. The pages Courses and Download say what it means."""

import json

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.gui.helpers import WAIT_MS, let_qt_finish, shot, wait_for_the_end_of_the_download  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402

pytestmark = pytest.mark.gui

NOT_LISTED = 999
WARNING = 'No course is ticked, so none of these courses is downloaded. Files that you already have stay.'
ONE_NOT_LISTED = 'Moodle does not list 1 ticked course at the moment. It is downloaded as soon as it is back.'
TWO_NOT_LISTED = 'Moodle does not list 2 ticked courses at the moment. They are downloaded as soon as they are back.'
OPTIONS_SAVED = 'Your options are saved, but not a choice of courses. Tick your courses again.'
ALL_LEFT_OUT = {'course_filter_mode': 'blacklist', 'dont_download_course_ids': [303, 304]}


def whitelist(*course_ids: int) -> dict:
    return {'course_filter_mode': 'whitelist', 'download_course_ids': list(course_ids)}


@pytest.fixture
def window(window_with_courses, qtbot):
    with qtbot.waitActive(window_with_courses, timeout=WAIT_MS):
        window_with_courses.activateWindow()
    return window_with_courses


@pytest.fixture
def announced(monkeypatch):
    texts = []
    monkeypatch.setattr('moodle_dl.gui.widgets.message.announce', lambda _widget, text: texts.append(text))
    return texts


def configure(window, options: dict) -> None:
    for key, value in options.items():
        window.config.set_property(key, value)


def open_courses(window, qtbot):
    window.act_config.trigger()
    page = window.config_page
    qtbot.waitUntil(lambda: bool(page._course_checkboxes) and not page._workers.is_running, timeout=WAIT_MS)
    return page


def scan(window, qtbot, headline: str):
    page = window.download_page
    page.scan_btn.setFocus()
    page.scan_btn.click()
    qtbot.waitUntil(lambda: page.panel.headline.text() == headline and not page._workers.is_running, timeout=WAIT_MS)
    return page


def saved(workdir) -> dict:
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8'))


def ticks(page) -> list[bool]:
    return [checkbox.isChecked() for checkbox in page._course_checkboxes.values()]


def test_an_empty_list_shows_no_tick_and_stays_empty(window, qtbot, workdir, announced):
    configure(window, whitelist())

    page = open_courses(window, qtbot)
    ticks_before, warning = ticks(page), page.no_course_message.text()
    page.opt_books.click()
    page.save_btn.click()

    assert ticks_before == ticks(page) == [False, False]
    assert warning == WARNING
    assert page.no_course_message.isVisible()
    assert (saved(workdir)['download_course_ids'], saved(workdir)['download_books']) == ([], True)
    assert WARNING not in announced


@pytest.mark.parametrize(
    ('answer', 'expected'),
    [
        ('radio_whitelist', ('whitelist', 'download_course_ids', [])),
        ('radio_blacklist', ('blacklist', 'dont_download_course_ids', [303, 304])),
    ],
)
def test_a_choice_without_a_course_is_saved_and_explained(window, qtbot, workdir, announced, answer, expected):
    page = open_courses(window, qtbot)
    getattr(page, answer).click()
    is_explained_with_ticks = page.no_course_message.isVisible()

    page.deselect_all_btn.click()
    is_explained_before = page.no_course_message.isVisible()
    page.save_btn.click()

    mode, key, course_ids = expected
    assert (saved(workdir)['course_filter_mode'], saved(workdir)[key]) == (mode, course_ids)
    assert (is_explained_with_ticks, is_explained_before) == (False, True)
    assert page.no_course_message.isVisible()
    assert page.save_bar.message.text() == 'Your choice is saved.'
    assert page.tabs.tabText(0) == 'Which courses (0 of 2)'
    assert announced.count(WARNING) == 1

    page._course_checkboxes[304].click()

    assert page.no_course_message.isHidden()


def test_a_search_does_not_hide_that_another_course_is_ticked(window, qtbot):
    page = open_courses(window, qtbot)
    page.course_filter_input.setText('Alg')

    page.deselect_all_btn.click()

    assert ticks(page) == [True, False]
    assert page.no_course_message.isHidden()


def test_what_is_not_saved_leaves_no_warning(window, qtbot):
    page = open_courses(window, qtbot)
    page.deselect_all_btn.click()

    page.discard_changes()

    assert ticks(page) == [True, True]
    assert page.no_course_message.isHidden()


@pytest.mark.parametrize(
    ('course_ids', 'sentence'), [([NOT_LISTED], ONE_NOT_LISTED), ([NOT_LISTED, 998], TWO_NOT_LISTED)]
)
def test_ticked_courses_that_moodle_does_not_list_are_counted_and_kept(window, qtbot, workdir, course_ids, sentence):
    configure(window, whitelist(*course_ids))
    details = scan(window, qtbot, 'No course is ticked').stats_label.text()

    page = open_courses(window, qtbot)
    text = page.no_course_message.text()
    page.save_btn.click()
    kept = saved(workdir)['download_course_ids']
    page.radio_blacklist.click()

    assert details == f'Tick the courses that you want to download. {sentence}'
    assert text == f'{WARNING}\n{sentence}'
    assert kept == course_ids
    assert page.no_course_message.text() == WARNING


@pytest.mark.parametrize('options', [whitelist(), ALL_LEFT_OUT], ids=['whitelist', 'blacklist'])
def test_a_scan_without_a_course_leads_to_the_courses(window, qtbot, options):
    configure(window, options)

    page = scan(window, qtbot, 'No course is ticked')
    focused = QApplication.focusWidget()
    kinds = page.choose_courses_btn.property('kind'), page.scan_btn.property('kind')
    details, reason = page.stats_label.text(), page.empty_state._text.text()
    window.config_page.tabs.setCurrentWidget(window.config_page.options_tab)
    page.choose_courses_btn.click()

    assert details == 'Tick the courses that you want to download.'
    assert reason == 'Moodle-DL downloads only ticked courses.'
    assert focused is page.choose_courses_btn
    assert kinds == ('primary', '')
    assert window.stack.currentIndex() == window.PAGE_CONFIG
    assert window.config_page.tabs.currentIndex() == 0
    assert QApplication.focusWidget() is window.config_page.tabs.tabBar()


@pytest.mark.parametrize(
    'public_courses', [[{'id': 103, 'fullname': 'Public', 'visible': 1}], []], ids=['given', 'not given']
)
def test_a_chosen_public_course_is_a_chosen_course(window, qtbot, fake_moodle, public_courses):
    fake_moodle.course_contents[103] = []
    fake_moodle.ws['core_course_get_courses_by_field'] = {'courses': public_courses}
    configure(window, {**whitelist(), 'download_public_course_ids': [103]})

    page = scan(window, qtbot, 'No new files')

    assert page.choose_courses_btn.isHidden()


def test_a_moodle_that_lists_no_course_is_no_choice_without_a_course(window, qtbot, fake_moodle):
    configure(window, whitelist())
    fake_moodle.ws['core_enrol_get_users_courses'] = []

    page = scan(window, qtbot, 'No new files')

    assert page.choose_courses_btn.isHidden()


def test_files_stay_if_no_course_is_ticked_any_more(window, qtbot, workdir):
    window.download_page.start_btn.click()
    wait_for_the_end_of_the_download(qtbot, window.download_page)
    files = sorted(workdir.rglob('*.pdf'))

    configure(window, whitelist())
    scan(window, qtbot, 'No course is ticked')

    assert len(files) == 2
    assert sorted(workdir.rglob('*.pdf')) == files


@pytest.mark.parametrize(
    'options',
    [{'course_filter_mode': 'whitelist', 'download_course_ids': 303}, {'course_filter_mode': 'Whitelist'}],
    ids=['list', 'mode'],
)
def test_a_scan_with_an_unreadable_choice_leads_to_the_courses(window, qtbot, fake_moodle, options):
    configure(window, options)
    fake_moodle.calls.clear()

    page = scan(window, qtbot, 'The scan did not work')

    assert page.stats_label.text() == 'Tick the courses that you want to download.'
    assert f'{list(options)[-1]} in config.json must be' in page.empty_state._text.text()
    assert QApplication.focusWidget() is page.choose_courses_btn
    assert page.scan_btn.property('kind') == ''
    assert fake_moodle.calls == []


def test_a_save_without_loaded_courses_does_not_call_an_unreadable_choice_saved(window, qtbot, workdir, fake_moodle):
    configure(window, {'course_filter_mode': 'whitelist', 'download_course_ids': 303})
    fake_moodle.ws['core_enrol_get_users_courses'] = []
    window.act_config.trigger()
    page = window.config_page
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    page.opt_books.click()
    page.save_btn.click()

    assert (saved(workdir)['download_course_ids'], saved(workdir)['download_books']) == (303, True)
    assert page.save_bar.message.text() == OPTIONS_SAVED


def test_the_question_does_not_promise_a_scan_of_all_courses_if_the_choice_is_unreadable(window, qtbot):
    configure(window, {'dont_download_course_ids': 303})
    page = open_courses(window, qtbot)
    page._course_checkboxes[303].click()

    assert page.describe_unsaved_changes(is_closing=False) == (
        'Not saved yet: Courses. Without saving, your changes are lost.'
    )


@pytest.mark.parametrize('font', ['normal', 'large'])
@pytest.mark.parametrize(
    ('options', 'headline', 'name'),
    [
        (whitelist(), 'Kein Kurs ist angekreuzt', 'none'),
        (whitelist(NOT_LISTED), 'Kein Kurs ist angekreuzt', 'not-listed'),
        ({'course_filter_mode': 'whitelist', 'download_course_ids': 303}, 'Der Scan hat nicht geklappt', 'unreadable'),
    ],
    ids=['none', 'not listed', 'unreadable'],
)
def test_both_pages_fit_into_a_small_window(request, german, qtbot, options, headline, name, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    window = request.getfixturevalue('window_with_courses')
    configure(window, options)

    scan(window, qtbot, headline)
    let_qt_finish()
    shot(window, f'no-course-{name}-download-de-{font}')
    problems = [cut_off_texts(window), pages_that_scroll_sideways(window)]
    page = open_courses(window, qtbot)
    let_qt_finish()
    shot(window, f'no-course-{name}-courses-de-{font}')
    problems += [cut_off_texts(window), pages_that_scroll_sideways(window)]
    page.save_btn.click()
    let_qt_finish()
    shot(window, f'no-course-{name}-saved-de-{font}')
    problems += [cut_off_texts(window), pages_that_scroll_sideways(window)]

    assert problems == [[]] * 6
