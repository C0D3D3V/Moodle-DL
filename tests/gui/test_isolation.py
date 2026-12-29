import gc
import weakref

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QWidget  # noqa: E402

pytestmark = pytest.mark.gui


def test_a_window_stays_until_the_end_of_its_test(qtbot):
    window = QWidget()
    # Like a window with a lambda in one of its slots.
    window.holds_itself = window
    qtbot.addWidget(window)
    opened = weakref.ref(window)
    del window

    gc.collect()

    assert opened() is not None
