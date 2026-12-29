"""The dialog for missing files says only what is true for the files that it leaves out, and shows its list."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QLabel  # noqa: E402

from moodle_dl.file_naming import FileNaming
from moodle_dl.gui.dialogs.missing_files_dialog import MissingFilesDialog  # noqa: E402
from moodle_dl.types import Course, File  # noqa: E402
from tests.conftest import load_configured, sync  # noqa: E402
from tests.gui.helpers import WAIT_MS, add_course, let_qt_finish, shot  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def open_dialog(qtbot):
    def open_it(config, opts):
        dialog = MissingFilesDialog(config, opts)
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitUntil(dialog.refresh_btn.isEnabled, timeout=WAIT_MS)
        return dialog

    return open_it


def explanation_of(dialog) -> QLabel:
    [explanation] = [
        label for label in dialog.findChildren(QLabel) if label.text().startswith(('These files', 'Diese Dateien'))
    ]
    return explanation


def test_a_missing_file_of_an_unticked_course_is_not_called_present(open_dialog, workdir, fake_moodle):
    add_course(fake_moodle)
    config, opts = load_configured(workdir, fake_moodle)
    sync(config, opts)
    [downloaded_file] = workdir.rglob('intro.pdf')
    downloaded_file.unlink()
    config.set_property('dont_download_course_ids', [303])

    dialog = open_dialog(config, opts)
    shot(dialog, 'missing-files-of-an-unticked-course')

    assert dialog.tree.topLevelItemCount() == 0
    assert dialog.status_label.text() == 'There is nothing to download again.'
    assert dialog.status_label.level == 'info'
    assert 'of your ticked courses and options' in explanation_of(dialog).text()


def test_the_explanation_leaves_room_for_a_course_and_a_file(german, large_font, open_dialog, workdir, fake_moodle):
    dialog = open_dialog(*load_configured(workdir, fake_moodle))
    course = Course(1, 'Lineare Algebra', naming=FileNaming(restricted=False))
    for number in range(20):
        file = File(1, 'Woche 1', 1, 'M', '/', f'Blatt {number}.pdf', '', 10, 1, 'resource', 'file', False)
        file.saved_to = f'/studium/Lineare Algebra/Woche 1/Blatt {number}.pdf'
        course.files.append(file)
    dialog._on_files_fetched([course])

    dialog.resize(800, 600)
    let_qt_finish()
    shot(dialog, 'missing-files_german_large')

    explanation = explanation_of(dialog)
    assert explanation.height() >= explanation.heightForWidth(explanation.width())
    tree = dialog.tree
    assert dialog.size().toTuple() == (800, 600)
    assert tree.viewport().rect().contains(tree.visualItemRect(tree.topLevelItem(0)))
    assert tree.viewport().rect().intersects(tree.visualItemRect(tree.topLevelItem(0).child(0)))
