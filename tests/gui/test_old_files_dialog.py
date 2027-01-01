"""The dialog for old versions deletes only what no current file needs."""

from pathlib import Path

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl.database import StateRecorder  # noqa: E402
from moodle_dl.file_naming import FileNaming
from moodle_dl.gui.dialogs.old_files_dialog import OldFilesDialog  # noqa: E402
from moodle_dl.types import Course, File  # noqa: E402
from tests.conftest import load_configured, sync  # noqa: E402
from tests.fake_moodle import resource_module, section  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402

pytestmark = pytest.mark.gui


def test_file_that_became_current_while_the_dialog_was_open_stays(qtbot, fake_moodle, workdir, monkeypatch):
    path = '42/mod_resource/content/1/notes.pdf'
    for number, content in enumerate((b'first', b'second version')):
        module = resource_module(501, 'Notes', fake_moodle.add_file(path, content), 'notes.pdf', len(content), number)
        fake_moodle.ws['core_enrol_get_users_courses'] = []
        fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [module])])
        config, opts = load_configured(workdir, fake_moodle)
        sync(config, opts)
    (old_file,) = workdir.rglob('notes_old.pdf')
    (current_file,) = workdir.rglob('notes.pdf')
    dialog = OldFilesDialog(config, opts)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.tree.topLevelItemCount() == 1, timeout=WAIT_MS)
    dialog.tree.topLevelItem(0).child(0).setCheckState(0, Qt.CheckState.Checked)
    monkeypatch.setattr('moodle_dl.gui.dialogs.old_files_dialog.confirm', lambda *_, **__: True)
    database = StateRecorder(config, opts)
    (entry,) = (file for course in database.get_stored_files() for file in course.files)

    entry.saved_to = str(old_file)
    database.store_new_path(entry)
    qtbot.waitUntil(dialog.action_btn.isEnabled, timeout=WAIT_MS)
    dialog.action_btn.click()

    assert old_file.exists()

    qtbot.waitUntil(lambda: dialog.refresh_btn.isEnabled(), timeout=WAIT_MS)
    assert 'Not deleted: 1.' in dialog.status_label.text()
    shot(dialog, 'old-files-not-deleted')

    entry.saved_to = str(current_file)
    database.store_new_path(entry)
    dialog.refresh_btn.click()
    qtbot.waitUntil(lambda: dialog.tree.topLevelItemCount() == 1, timeout=WAIT_MS)
    dialog.tree.topLevelItem(0).child(0).setCheckState(0, Qt.CheckState.Checked)
    qtbot.waitUntil(dialog.action_btn.isEnabled, timeout=WAIT_MS)
    dialog.action_btn.click()
    qtbot.waitUntil(lambda: dialog.refresh_btn.isEnabled(), timeout=WAIT_MS)

    assert not old_file.exists()
    assert current_file.read_bytes() == b'second version'


@pytest.fixture
def dialog_with_many_files(qtbot, fake_moodle, workdir):
    config, opts = load_configured(workdir, fake_moodle)
    dialog = OldFilesDialog(config, opts)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.refresh_btn.isEnabled, timeout=WAIT_MS)
    course = Course(1, 'Recordings', naming=FileNaming(restricted=False))
    for number in range(500):
        file = File(1, 'S', 1, 'M', '/', f'{number}.mp4', '', 10, 1, 'resource', 'file', False)
        file.saved_to = f'/studies/Recordings/Week 1/{number}.mp4'
        course.files.append(file)
    dialog._on_files_fetched([course])
    return dialog


def test_file_of_a_subsection_shows_both_sections(qtbot, fake_moodle, workdir):
    dialog = OldFilesDialog(*load_configured(workdir, fake_moodle))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.refresh_btn.isEnabled, timeout=WAIT_MS)
    names = [('Week 1', 'Exercises'), ('', '<span class="course-mod_subsection">Exercises</span>'), ('', 'Week 1')]
    course = Course(1, 'Analysis', naming=FileNaming(restricted=False))
    for parent, name in names:
        file = File(1, name, 1, 'M', '/', 'a.pdf', '', 10, 1, 'resource', 'file', False, parent_section_name=parent)
        file.saved_to = '/studies/Analysis/a_old.pdf'
        course.files.append(file)

    dialog._on_files_fetched([course])
    shot(dialog, 'old-files-subsection')

    item = dialog.tree.topLevelItem(0)
    assert [item.child(number).text(1) for number in range(3)] == ['Week 1 / Exercises', 'Exercises', 'Week 1']


def test_tick_on_a_course_counts_its_files_once(dialog_with_many_files, qtbot, monkeypatch):
    dialog = dialog_with_many_files
    counts = []
    count = dialog._ticked_files
    monkeypatch.setattr(dialog, '_ticked_files', lambda: counts.append(1) or count())

    dialog.tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
    qtbot.waitUntil(dialog.action_btn.isEnabled, timeout=WAIT_MS)

    assert dialog.action_btn.text() == 'Delete (500)'
    assert len(counts) == 1


def test_all_files_are_ticked_and_unticked_with_the_buttons(dialog_with_many_files, qtbot):
    dialog = dialog_with_many_files
    dialog.tick_all_btn.click()
    qtbot.waitUntil(dialog.action_btn.isEnabled, timeout=WAIT_MS)
    ticked = dialog.action_btn.text()
    dialog.tick_none_btn.click()
    qtbot.waitUntil(lambda: not dialog.action_btn.isEnabled(), timeout=WAIT_MS)

    assert (ticked, dialog.action_btn.text()) == ('Delete (500)', 'Delete (0)')
    assert not dialog.tick_none_btn.isEnabled()


def test_no_tick_is_left_while_the_files_load_again(dialog_with_many_files, qtbot):
    dialog = dialog_with_many_files
    dialog.tick_all_btn.click()
    qtbot.waitUntil(dialog.action_btn.isEnabled, timeout=WAIT_MS)

    dialog.refresh_btn.click()

    assert not dialog.action_btn.isEnabled()
    assert dialog.action_btn.text() == 'Delete (0)'


def test_name_has_the_most_room_and_the_folder_names_no_file(dialog_with_many_files):
    tree = dialog_with_many_files.tree

    assert tree.columnWidth(0) > tree.columnWidth(2) > tree.columnWidth(1)
    assert tree.horizontalScrollBar().maximum() == 0
    assert Path(tree.topLevelItem(0).child(0).text(2)) == Path('/studies/Recordings/Week 1')
    assert tree.topLevelItem(0).child(0).toolTip(2).endswith('0.mp4')


def test_column_keeps_the_width_that_the_user_gave_it(dialog_with_many_files, qtbot):
    dialog = dialog_with_many_files
    before = dialog.tree.columnWidth(0)
    dialog.resize(dialog.width() + 100, dialog.height())
    qtbot.waitUntil(lambda: dialog.tree.columnWidth(0) > before, timeout=WAIT_MS)

    dialog.tree.header().resizeSection(0, 333)
    dialog.resize(dialog.width() + 100, dialog.height())
    let_qt_finish()

    assert dialog.tree.columnWidth(0) == 333


def test_name_is_the_one_on_the_disk(dialog_with_many_files):
    dialog = dialog_with_many_files
    course = Course(1, 'Algebra', naming=FileNaming(restricted=False))
    for saved_to in ('/studies/Algebra/Sheet_old.pdf', ''):
        file = File(1, 'S', 1, 'M', '/', 'Sheet.pdf', '', 10, 1, 'resource', 'file', False)
        file.saved_to = saved_to
        course.files.append(file)

    dialog._on_files_fetched([course])

    item = dialog.tree.topLevelItem(0)
    assert [item.child(number).text(0) for number in range(2)] == ['Sheet_old.pdf', 'Sheet.pdf']
