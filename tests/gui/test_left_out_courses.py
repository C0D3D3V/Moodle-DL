"""The hint on the page Download about courses that Moodle did not give to the scan."""

import sqlite3
import threading
from contextlib import closing
from dataclasses import replace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from werkzeug import Response  # noqa: E402

from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.pages import download_page as download_page_module  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.gui.widgets import message as message_module  # noqa: E402
from moodle_dl.gui.widgets.page_scroll import page_scroll_around  # noqa: E402
from moodle_dl.left_out_courses import LeftOutCourse, Reason, whole_list_is_refused  # noqa: E402
from moodle_dl.moodle.moodle_service import ScannedCourses  # noqa: E402
from tests.conftest import make_opts, run_cli  # noqa: E402
from tests.fake_moodle import moodle_error  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot, wait_for_the_end_of_the_download  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402

pytestmark = pytest.mark.gui

BROKEN = moodle_error('codingerror', 'Invalid availability text')
OWN = LeftOutCourse(304, Reason.NO_CONTENT, True, 'Algebra')
GONE = LeftOutCourse(118, Reason.NOT_SHOWN, name='History')
FAULTY = LeftOutCourse(304, Reason.SERVER_FAILS, True, 'Algebra')
FAULTY_PUBLIC = LeftOutCourse(118, Reason.SERVER_FAILS, name='History')
PUBLIC_COURSES = [LeftOutCourse(number, Reason.NO_ACCESS, name=f'P{number}') for number in range(1, 6)]
LIST = whole_list_is_refused('')
STAYS = 'Your files stay, and each scan tries it again.'


@pytest.fixture
def announced(monkeypatch):
    texts = []
    for module in (download_page_module, message_module):
        monkeypatch.setattr(module, 'announce', lambda _widget, text: texts.append(text))
    return texts


@pytest.fixture
def window(window_with_courses, qtbot, fake_moodle):
    "The scan before found one file in each of the courses 303 and 304. The set has the ids of refused ones."
    refused = set()
    fake_moodle.ws['core_course_get_contents'] = lambda form: (
        BROKEN if int(form['courseid']) in refused else fake_moodle.course_contents.get(int(form['courseid']), [])
    )
    fake_moodle.ws['core_course_get_courses_by_field'] = {'courses': []}
    fake_moodle.refused = refused
    with qtbot.waitActive(window_with_courses, timeout=WAIT_MS):
        window_with_courses.activateWindow()
    return window_with_courses


def wait_for_the_scan(qtbot, page):
    qtbot.waitUntil(lambda: page._phase is Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)


def scan(qtbot, page):
    page.scan_btn.click()
    wait_for_the_scan(qtbot, page)
    return page.left_out_courses_message


def download(qtbot, page):
    page.start_btn.click()
    wait_for_the_end_of_the_download(qtbot, page)
    qtbot.waitUntil(lambda: page._phase is Phase.DONE and not page._workers.is_running, timeout=WAIT_MS)


@pytest.mark.parametrize(
    ('courses', 'text', 'has_way_to_the_course'),
    [
        (
            [OWN],
            f'Moodle does not give the content of your course "Algebra". {STAYS} If it stays like that, open the course'
            ' in your browser and tell the support of your university.',
            True,
        ),
        (
            [OWN, LIST],
            f'Moodle does not give the content of your course "Algebra". {STAYS} If it stays like that, open the course'
            ' in your browser and tell the support of your university.\n\nMoodle does not answer the question about'
            f' public courses, so they are left out. {STAYS}',
            True,
        ),
        (
            [OWN, OWN],
            f'Moodle does not give the content of 2 of your courses: Algebra, Algebra. {STAYS} If it stays like that,'
            ' open the courses in your browser and tell the support of your university.',
            False,
        ),
        (
            [OWN, GONE],
            '2 courses are left out: Algebra, History (public). Moodle does not show them, or does not give their'
            f' content. {STAYS} If it stays like that, open the courses in your browser.',
            False,
        ),
        (
            [GONE],
            'Moodle does not show the public course "History". It is gone, or you may not see it. Your files stay, and'
            ' each scan looks for it again.',
            False,
        ),
        (
            [LeftOutCourse(118, Reason.NOT_SHOWN)],
            'Moodle does not show a public course with the number 118. It is gone, or you may not see it. Your files'
            ' stay, and each scan looks for it again.',
            False,
        ),
        (
            [LeftOutCourse(118, Reason.NO_ACCESS, name='History')],
            f'Moodle does not let you see the content of the public course "History". {STAYS}',
            False,
        ),
        (
            [LeftOutCourse(118, Reason.NO_CONTENT, name='History')],
            f'Moodle does not give the content of the public course "History". {STAYS}',
            False,
        ),
        (
            PUBLIC_COURSES[:4],
            '4 public courses are left out: P1, P2, P3, P4. Moodle does not show them to you, or not their content.'
            f' {STAYS}',
            False,
        ),
        (
            PUBLIC_COURSES,
            '5 public courses are left out: P1, P2, P3 and 2 more. Moodle does not show them to you, or not their'
            f' content. {STAYS}',
            False,
        ),
        (
            [FAULTY],
            f'Moodle has had a problem with your course "Algebra" for more than a day. {STAYS} Open the course in your'
            ' browser and tell the support of your university.',
            True,
        ),
        (
            [FAULTY_PUBLIC],
            f'Moodle has had a problem with the public course "History" for more than a day. {STAYS} Open the course in'
            ' your browser and tell the support of your university.',
            True,
        ),
        (
            [FAULTY, FAULTY_PUBLIC],
            f'Moodle has had a problem with 2 courses for more than a day: Algebra, History. {STAYS} Open the courses'
            ' in your browser and tell the support of your university.',
            False,
        ),
        (
            [OWN, FAULTY],
            f'Moodle does not give the content of 2 of your courses: Algebra, Algebra. {STAYS} If it stays like that,'
            ' open the courses in your browser and tell the support of your university.',
            False,
        ),
        ([LIST], f'Moodle does not answer the question about public courses, so they are left out. {STAYS}', False),
    ],
)
def test_the_words_for_each_reason(window, courses, text, has_way_to_the_course):
    message = window.download_page.left_out_courses_message

    message.show_courses(courses, is_announced=False)

    assert message.isVisible()
    assert (message.text(), message.accessibleName(), message.level) == (text, text, 'warning')
    assert message.open_btn.isVisible() is has_way_to_the_course
    assert message.hide_btn.isVisible()


def test_the_hint_comes_with_the_result_and_is_read_out_once(window, qtbot, fake_moodle, announced):
    page = window.download_page
    fake_moodle.refused.add(304)

    message = scan(qtbot, page)
    text = message.text()

    assert text.startswith('Moodle does not give the content of your course "Algebra".')
    assert page.panel.headline.text() == '1 file to download'
    assert page.start_btn.property('kind') == 'primary'
    assert announced[-2].startswith('1 file to download')
    assert announced[-1] == text

    # Skipping a file shows the preview once more.
    page._skip_entries({0})
    assert message.isVisible()
    assert announced.count(text) == 1


def test_the_hint_goes_away_with_a_download_and_the_focus_moves_on(window, qtbot, fake_moodle):
    page = window.download_page
    fake_moodle.refused.add(304)
    message = scan(qtbot, page)
    message.hide_btn.setFocus()

    page.start_btn.click()
    is_hidden_at_once, focused = message.isHidden(), window.focusWidget()
    wait_for_the_end_of_the_download(qtbot, page)
    qtbot.waitUntil(lambda: page._phase is Phase.DONE and not page._workers.is_running, timeout=WAIT_MS)

    assert is_hidden_at_once
    assert focused is page.cancel_btn
    assert message.isHidden()


def test_without_new_files_the_panel_speaks_only_of_the_other_courses(window, qtbot, fake_moodle):
    page = window.download_page
    download(qtbot, page)
    fake_moodle.refused.add(304)

    message = scan(qtbot, page)

    assert page.stats_label.text() == 'You have all files of the other courses and options that you ticked.'
    message.hide_btn.click()
    scan(qtbot, page)
    assert page.stats_label.text() == 'You have all files of the courses and options that you ticked.'


@pytest.mark.parametrize('has_files', [True, False])
def test_do_not_show_again_counts_until_the_course_has_worked(window, qtbot, fake_moodle, workdir, has_files):
    page = window.download_page
    if not has_files:
        download(qtbot, page)
    fake_moodle.refused.add(304)
    is_shown_after_each_scan = [scan(qtbot, page).isVisible() for _ in range(2)]
    message = page.left_out_courses_message
    message.hide_btn.setFocus()

    message.hide_btn.click()

    assert is_shown_after_each_scan == [True, True]
    assert message.isHidden()
    assert window.focusWidget() is (page.start_btn if has_files else page.scan_btn)
    page._show_preview()
    assert message.isHidden()
    assert scan(qtbot, page).isHidden()

    restarted = MainWindow(make_opts(workdir))
    qtbot.addWidget(restarted)
    restarted.show()
    wait_for_the_scan(qtbot, restarted.download_page)
    assert restarted.download_page.left_out_courses_message.isHidden()

    fake_moodle.refused.clear()
    scan(qtbot, page)
    fake_moodle.refused.add(304)
    assert scan(qtbot, page).isVisible()


def test_a_course_that_fails_later_brings_back_only_itself(window, qtbot, fake_moodle):
    page = window.download_page
    fake_moodle.refused.add(304)
    scan(qtbot, page).hide_btn.click()
    window.config.set_property('download_public_course_ids', [118])

    message = scan(qtbot, page)

    assert message.text().startswith('Moodle does not show a public course with the number 118.')


def test_a_hint_that_can_not_be_noted_comes_back(window, qtbot, fake_moodle, workdir):
    page = window.download_page
    fake_moodle.refused.add(304)
    message = scan(qtbot, page)
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        connection.execute('DROP TABLE left_out_courses')

    message.hide_btn.click()

    assert message.isHidden()
    assert scan(qtbot, page).isVisible()


def test_each_way_tells_it_once_together_with_the_command_line(window, qtbot, fake_moodle, workdir, messenger):
    page = window.download_page
    download(qtbot, page)
    window.config.set_property('discord', {'webhook_urls': [f'{messenger.url}/hook'], 'send_error_msg': True})
    fake_moodle.refused.add(304)

    message = scan(qtbot, page)
    qtbot.waitUntil(lambda: len(messenger.received) == 1, timeout=WAIT_MS)
    scan(qtbot, page)
    result = run_cli('--path', str(workdir))
    is_still_shown = message.isVisible()

    assert result.returncode == 0, result.stderr
    assert 'Courses that are still left out: 304 (no content).' in result.stderr
    assert len(messenger.received) == 1
    assert 'Course left out: Algebra' in str(messenger.received[0])
    assert is_still_shown


@pytest.mark.parametrize('button', ['start_btn', 'scan_btn'])
def test_no_button_waits_for_a_channel_that_hangs(window, qtbot, fake_moodle, monkeypatch, button):
    page = window.download_page
    told, is_asked, may_answer = [], threading.Event(), threading.Event()

    class Channel:
        CHANNEL = 'ntfy'

        def sends_error_reports(self):
            return True

        def notify_about_changes_in_moodle(self, _changes):
            pass

        def notify_about_failed_downloads(self, _failed):
            pass

        def notify_about_left_out_courses(self, courses):
            told.append([course.course_id for course in courses])
            is_asked.set()
            may_answer.wait(WAIT_MS / 1000)

    monkeypatch.setattr('moodle_dl.notifications.get_all_notify_services', lambda _config: [Channel()])
    fake_moodle.refused.add(304)
    try:
        scan(qtbot, page)
        qtbot.waitUntil(is_asked.is_set, timeout=WAIT_MS)

        getattr(page, button).click()
        phase = page._phase
        if button == 'start_btn':
            wait_for_the_end_of_the_download(qtbot, page)
        else:
            wait_for_the_scan(qtbot, page)
        is_still_hanging = page._reports_of_left_out_courses.is_running
    finally:
        may_answer.set()
    qtbot.waitUntil(
        lambda: not page._reports_of_left_out_courses.is_running and not page._workers.is_running, timeout=WAIT_MS
    )
    scan(qtbot, page)
    qtbot.waitUntil(lambda: not page._reports_of_left_out_courses.is_running, timeout=WAIT_MS)

    assert phase is (Phase.DOWNLOADING if button == 'start_btn' else Phase.SCANNING)
    assert is_still_hanging
    assert told == [[304]]


ONE_MISSED = 'Your Moodle had a problem with the course "{}", so this scan left it out. The next scan tries it again.'


@pytest.fixture
def failing(fake_moodle, window):
    "The ids of courses at which the server fails"
    ids = set()
    answer = fake_moodle.ws['core_course_get_contents']
    fake_moodle.ws['core_course_get_contents'] = lambda form: (
        Response('Error', 500) if int(form['courseid']) in ids else answer(form)
    )
    return ids


def test_the_result_of_the_scan_names_the_courses_at_which_the_server_failed(
    window, qtbot, fake_moodle, failing, announced
):
    page = window.download_page
    for course_id, name in ((305, 'Physics'), (306, 'Logic')):
        fake_moodle.add_course(course_id, name, [])
    failing.add(304)

    message = scan(qtbot, page)
    with_new_files = page.stats_label.text()

    assert message.isHidden()
    assert with_new_files.endswith(f'in 1 course. {ONE_MISSED.format("Algebra")}')
    assert sum(ONE_MISSED.format('Algebra') in text for text in announced) == 1
    page._skip_entries({0})
    assert ONE_MISSED.format('Algebra') in page.stats_label.text()

    failing.clear()
    scan(qtbot, page)
    assert 'had a problem' not in page.stats_label.text()
    download(qtbot, page)
    failing.update({304, 305})
    fake_moodle.refused.add(306)
    message = scan(qtbot, page)

    assert page.stats_label.text() == (
        'You have all files of the other courses and options that you ticked. Your Moodle had a problem with these'
        ' courses: Algebra, Physics. This scan left them out, the next one tries them again.'
    )
    assert page.panel.headline.text() == 'No new files'
    assert message.text().startswith('Moodle does not give the content of your course "Logic".')


def test_a_course_whose_server_fails_for_days_moves_from_the_result_to_the_hint(window, qtbot, failing, monkeypatch):
    page = window.download_page
    hours = [0]
    monkeypatch.setattr('moodle_dl.left_out_courses.time', lambda: 1_800_000_000 + hours[0] * 3600)
    download(qtbot, page)
    failing.add(304)
    for hours[0] in (0, 30):
        assert scan(qtbot, page).isHidden()
        assert ONE_MISSED.format('Algebra') in page.stats_label.text()

    message = scan(qtbot, page)

    assert message.text().startswith('Moodle has had a problem with your course "Algebra" for more than a day.')
    assert page.stats_label.text() == 'You have all files of the other courses and options that you ticked.'
    message.hide_btn.click()
    assert scan(qtbot, page).isHidden()
    assert 'had a problem' not in page.stats_label.text()


@pytest.mark.parametrize('ending', ['log_out', 'stop_work'])
def test_no_other_channel_is_asked_after_a_log_out_or_the_end(window, qtbot, fake_moodle, monkeypatch, ending):
    page = window.download_page
    told, is_asked, may_answer = [], threading.Event(), threading.Event()

    class Channel:
        CHANNEL = 'ntfy'

        def __init__(self, number):
            self.number = number

        def sends_error_reports(self):
            return True

        def notify_about_left_out_courses(self, _courses):
            told.append(self.number)
            is_asked.set()
            may_answer.wait(WAIT_MS / 1000)

    monkeypatch.setattr('moodle_dl.notifications.get_all_notify_services', lambda _config: [Channel(1), Channel(2)])
    fake_moodle.refused.add(304)
    try:
        scan(qtbot, page)
        qtbot.waitUntil(is_asked.is_set, timeout=WAIT_MS)
        getattr(page, ending)()
    finally:
        may_answer.set()
    qtbot.waitUntil(lambda: not page._reports_of_left_out_courses.is_running, timeout=WAIT_MS)

    assert told == [1]


def test_a_course_told_on_the_command_line_is_still_shown_in_the_window(window, qtbot, fake_moodle, workdir):
    fake_moodle.refused.add(304)
    run_cli('--path', str(workdir))

    assert scan(qtbot, window.download_page).isVisible()


@pytest.mark.parametrize('opens', [True, False])
def test_the_way_to_the_course(window, qtbot, fake_moodle, monkeypatch, opens):
    page = window.download_page
    opened = []
    monkeypatch.setattr(download_page_module, 'open_link', lambda address: opened.append(address) or opens)
    fake_moodle.refused.add(304)
    message = scan(qtbot, page)

    message.open_btn.click()

    assert opened == [f'{fake_moodle.base_url}course/view.php?id=304']
    assert message.isVisible()
    assert page.browser_message.isHidden() is opens
    if not opens:
        assert page.browser_message.text().endswith(opened[0])


def test_the_hint_of_the_download_before_is_gone(window, qtbot, fake_moodle):
    page = window.download_page
    page.unencrypted_message.offer(['files.uni.example'], fake_moodle.base_url)
    fake_moodle.refused.add(304)

    message = scan(qtbot, page)

    assert page.unencrypted_message.isHidden()
    assert message.isVisible()


def test_a_log_out_takes_the_hint_away(window, qtbot, fake_moodle):
    page = window.download_page
    fake_moodle.refused.add(304)
    message = scan(qtbot, page)

    page.log_out()

    assert message.isHidden()


def test_the_keyboard_leads_through_the_hint_to_the_list(window, qtbot, fake_moodle):
    page = window.download_page
    fake_moodle.refused.add(304)
    message = scan(qtbot, page)
    page.start_btn.setFocus()
    order = []
    for _ in range(3):
        qtbot.keyClick(window.focusWidget(), Qt.Key.Key_Tab)
        order.append(window.focusWidget())

    assert order == [message.open_btn, message.hide_btn, page.table_view]


@pytest.mark.parametrize('font', ['normal', 'large'])
@pytest.mark.parametrize(
    'courses',
    [[GONE], [OWN], [OWN, *PUBLIC_COURSES], [OWN, LIST], [FAULTY]],
    ids=['public', 'own', 'both', 'list', 'server'],
)
def test_the_hint_fits_into_a_small_window_in_german(request, german, qtbot, courses, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    window = request.getfixturevalue('window')
    page = window.download_page
    page._left_out_courses = courses
    page.left_out_courses_message.clear()
    page._show_preview()
    let_qt_finish()
    shot(window, 'left-out-courses')
    page_scroll_around(page).ensureWidgetVisible(page.left_out_courses_message.hide_btn)
    let_qt_finish()

    assert cut_off_texts(window) == []
    assert pages_that_scroll_sideways(window) == []


@pytest.mark.parametrize('font', ['normal', 'large'])
def test_the_courses_at_which_the_server_failed_fit_into_a_small_window_in_german(request, german, qtbot, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    window = request.getfixturevalue('window')
    page = window.download_page
    page._plan = replace(page._plan, scanned_courses=ScannedCourses(missed=tuple(PUBLIC_COURSES)))
    page._show_preview()
    let_qt_finish()
    shot(window, 'courses-with-a-fault-of-the-server')

    assert 'P1, P2, P3 und 2 weitere' in page.stats_label.text()
    assert cut_off_texts(window) == []
    assert pages_that_scroll_sideways(window) == []
