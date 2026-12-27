"""Where the GUI remembers the language and the window size, and that tests do not change it."""

from pathlib import Path

import pytest

pytest.importorskip('PySide6')

from moodle_dl.gui import gui_settings  # noqa: E402

pytestmark = pytest.mark.gui


def test_the_settings_keep_their_place(monkeypatch):
    monkeypatch.setattr(gui_settings, 'QSettings', lambda *names: names)

    assert gui_settings.open_gui_settings() == ('Moodle-DL', 'Moodle-DL')


def test_tests_do_not_use_the_settings_of_the_user(tmp_path):
    assert Path(gui_settings.open_gui_settings().fileName()).parent == tmp_path
