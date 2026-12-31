"""The options of one course: what the dialog does not show stays in config.json."""

import json

import pytest

pytest.importorskip('PySide6')

from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from tests.conftest import load_configured  # noqa: E402
from tests.fake_moodle import section  # noqa: E402
from tests.gui.helpers import WAIT_MS  # noqa: E402

pytestmark = pytest.mark.gui

STORED_OPTIONS = {
    'original_name': 'Linear Algebra',
    'overwrite_name_with': 'Algebra',
    'create_directory_structure': True,
    'excluded_sections': [12, 99],
    'option_of_a_newer_version': 'keep me',
}
OPTIONS_OF_ANOTHER_COURSE = {'overwrite_name_with': 'Calculus'}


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


def test_empty_name_gives_the_course_its_own_name_back(dialog, workdir):
    dialog.custom_name_input.clear()
    dialog._on_save()

    assert saved_options(workdir)['101'] == {**STORED_OPTIONS, 'overwrite_name_with': None}


def test_a_name_that_no_folder_can_have_changes_nothing(dialog, workdir):
    dialog.custom_name_input.setText(' ... ')
    dialog._on_save()

    assert saved_options(workdir)['101'] == STORED_OPTIONS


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
