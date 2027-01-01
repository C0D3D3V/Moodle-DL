"""The options of one course: what the dialog does not show stays in config.json."""

import json

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.types import OPEN_ATTEMPTS_WARNING  # noqa: E402
from tests.conftest import load_configured  # noqa: E402
from tests.fake_moodle import section  # noqa: E402
from tests.gui.helpers import WAIT_MS, shot  # noqa: E402

pytestmark = pytest.mark.gui

STORED_OPTIONS = {
    'original_name': 'Linear Algebra',
    'overwrite_name_with': 'Algebra',
    'create_directory_structure': True,
    'excluded_sections': [12, 99],
    'option_of_a_newer_version': 'keep me',
}
OPTIONS_OF_ANOTHER_COURSE = {'overwrite_name_with': 'Calculus'}
OPEN_ATTEMPTS = 'download_open_quiz_attempts'


@pytest.fixture
def dialog(qtbot, fake_moodle, workdir):
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', []), section(12, 'Week 2', [])])
    config, opts = load_configured(
        workdir, fake_moodle, options_of_courses={'101': STORED_OPTIONS, '102': OPTIONS_OF_ANOTHER_COURSE}
    )
    options_dialog = CourseOptionsDialog(config, opts, 101, 'Linear Algebra')
    qtbot.addWidget(options_dialog)
    options_dialog.show()
    return options_dialog


def saved_options(workdir) -> dict:
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['options_of_courses']


def test_saving_without_loading_the_sections_keeps_all_options(dialog, workdir):
    dialog._on_save()

    assert saved_options(workdir) == {'101': STORED_OPTIONS, '102': OPTIONS_OF_ANOTHER_COURSE}


def test_section_that_is_ticked_again_is_no_longer_excluded(dialog, qtbot, workdir):
    dialog.load_sections_btn.click()
    qtbot.waitUntil(lambda: 12 in dialog._section_checkboxes, timeout=WAIT_MS)
    was_ticked = {section_id: checkbox.isChecked() for section_id, checkbox in dialog._section_checkboxes.items()}

    dialog._section_checkboxes[11].setChecked(False)
    dialog._section_checkboxes[12].setChecked(True)
    dialog._on_save()

    assert was_ticked == {11: True, 12: False}
    assert saved_options(workdir)['101'] == {**STORED_OPTIONS, 'excluded_sections': [99, 11]}


def test_subsection_is_listed_without_the_tag_of_moodle(dialog, fake_moodle, qtbot):
    name = '<span class="course-mod_subsection">Exercises</span>'
    fake_moodle.course_contents[101].append({**section(13, name, []), 'component': 'mod_subsection', 'itemid': 1})

    dialog.load_sections_btn.click()
    qtbot.waitUntil(lambda: 13 in dialog._section_checkboxes, timeout=WAIT_MS)
    shot(dialog, 'course-options-subsection')

    assert dialog._section_checkboxes[13].text() == 'Exercises'


def test_empty_name_gives_the_course_its_own_name_back(dialog, workdir):
    dialog.custom_name_input.clear()
    dialog._on_save()

    assert saved_options(workdir)['101'] == {**STORED_OPTIONS, 'overwrite_name_with': None}


def test_a_name_that_no_folder_can_have_changes_nothing(dialog, workdir):
    dialog.custom_name_input.setText(' ... ')
    dialog._on_save()

    assert saved_options(workdir)['101'] == STORED_OPTIONS


def open_dialog(qtbot, workdir, site, options_of_the_course, **options):
    config, opts = load_configured(workdir, site, options_of_courses={'101': options_of_the_course}, **options)
    opened = CourseOptionsDialog(config, opts, 101, 'Linear Algebra')
    qtbot.addWidget(opened)
    opened.show()
    return opened


@pytest.mark.parametrize('own_choice', [None, True, False])
@pytest.mark.parametrize(('index', 'saved'), [(0, None), (1, True), (2, False)])
def test_open_attempts_are_chosen_for_one_course(qtbot, fake_moodle, workdir, own_choice, index, saved):
    def with_choice(choice):
        return {**STORED_OPTIONS, **({} if choice is None else {OPEN_ATTEMPTS: choice})}

    dialog = open_dialog(qtbot, workdir, fake_moodle, with_choice(own_choice))
    shown = dialog.open_attempts_choice.currentData()
    dialog.open_attempts_choice.setCurrentIndex(index)
    dialog._on_save()

    assert shown is own_choice
    assert saved_options(workdir)['101'] == with_choice(saved)


@pytest.mark.parametrize(('for_all', 'text'), [(True, 'yes'), (False, 'no')])
def test_the_first_choice_says_what_holds_for_all_courses(qtbot, fake_moodle, workdir, for_all, text):
    dialog = open_dialog(qtbot, workdir, fake_moodle, {}, **{OPEN_ATTEMPTS: for_all})

    assert dialog.open_attempts_choice.currentText() == f'As for all courses (now: {text})'


@pytest.mark.parametrize('has_quizzes', [True, False])
def test_the_choice_says_why_it_has_no_effect_without_quizzes(qtbot, fake_moodle, workdir, has_quizzes):
    dialog = open_dialog(qtbot, workdir, fake_moodle, {}, download_quizzes=has_quizzes)
    choice, message = dialog.open_attempts_choice, dialog.no_quizzes_message
    shot(dialog, f'course-options-open-attempts-{"with" if has_quizzes else "without"}-quizzes')

    assert choice.isEnabled()
    assert message.isVisible() is not has_quizzes
    # Nothing is read out loud when the window opens.
    assert choice.accessibleDescription() == f'{OPEN_ATTEMPTS_WARNING} {message.text()}'.strip()


def test_an_own_name_like_the_one_in_moodle_stays_until_the_user_changes_it(qtbot, fake_moodle, workdir):
    pinned = {**STORED_OPTIONS, 'overwrite_name_with': 'Linear Algebra'}
    config, opts = load_configured(workdir, fake_moodle, options_of_courses={'101': pinned})
    options_dialog = CourseOptionsDialog(config, opts, 101, 'Linear Algebra')
    qtbot.addWidget(options_dialog)

    options_dialog.cb_create_dir.setChecked(False)
    options_dialog._on_save()

    assert saved_options(workdir)['101'] == {**pinned, 'create_directory_structure': False}


def test_an_own_name_of_a_wrong_type_does_not_keep_the_dialog_closed(qtbot, fake_moodle, workdir):
    config, opts = load_configured(workdir, fake_moodle, options_of_courses={'101': {'overwrite_name_with': 7}})

    options_dialog = CourseOptionsDialog(config, opts, 101, 'Linear Algebra')
    qtbot.addWidget(options_dialog)

    assert options_dialog.custom_name_input.text() == ''


def test_the_typed_name_in_moodle_is_no_own_name(dialog, workdir):
    dialog.custom_name_input.setText(' Linear Algebra ')
    dialog._on_save()

    assert saved_options(workdir)['101'] == {**STORED_OPTIONS, 'overwrite_name_with': None}


@pytest.mark.parametrize('wrong_type', [7, 'all', {'12': True}], ids=str)
def test_excluded_sections_of_a_wrong_type_do_not_keep_the_dialog_closed(
    qtbot, fake_moodle, workdir, caplog, wrong_type
):
    config, opts = load_configured(workdir, fake_moodle, options_of_courses={'101': {'excluded_sections': wrong_type}})

    options_dialog = CourseOptionsDialog(config, opts, 101, 'Linear Algebra')
    qtbot.addWidget(options_dialog)

    assert options_dialog.sections_hint.text().startswith('All sections are downloaded.')
    assert 'excluded_sections of course 101' in caplog.text


def test_odd_sections_of_moodle_are_listed_once(dialog):
    dialog._on_sections_fetched([{'id': 11, 'name': 7}, {'id': 11, 'name': 7}, {'id': 12, 'name': None}])

    assert [box.text() for box in dialog._section_checkboxes.values()] == ['7', 'Section 12']


def test_page_down_keeps_the_choice_for_open_attempts(dialog, qtbot):
    dialog.open_attempts_choice.setFocus()

    qtbot.keyClick(dialog.open_attempts_choice, Qt.Key.Key_PageDown)

    assert dialog.open_attempts_choice.currentIndex() == 0
