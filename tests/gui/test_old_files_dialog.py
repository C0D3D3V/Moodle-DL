"""The dialog for old versions deletes only what no current file needs."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl.database import StateRecorder  # noqa: E402
from moodle_dl.gui.dialogs.old_files_dialog import OldFilesDialog  # noqa: E402
from tests.conftest import load_configured, sync  # noqa: E402
from tests.fake_moodle import resource_module, section  # noqa: E402
from tests.gui.helpers import WAIT_MS, shot  # noqa: E402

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
    dialog.delete_btn.click()

    assert old_file.exists()

    qtbot.waitUntil(lambda: dialog.refresh_btn.isEnabled(), timeout=WAIT_MS)
    assert 'Not deleted: 1.' in dialog.status_label.text()
    shot(dialog, 'old-files-not-deleted')

    entry.saved_to = str(current_file)
    database.store_new_path(entry)
    dialog.refresh_btn.click()
    qtbot.waitUntil(lambda: dialog.tree.topLevelItemCount() == 1, timeout=WAIT_MS)
    dialog.tree.topLevelItem(0).child(0).setCheckState(0, Qt.CheckState.Checked)
    dialog.delete_btn.click()
    qtbot.waitUntil(lambda: dialog.refresh_btn.isEnabled(), timeout=WAIT_MS)

    assert not old_file.exists()
    assert current_file.read_bytes() == b'second version'
