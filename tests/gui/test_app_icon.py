"""The icon of the program and the picture of the mails."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtGui import QColor, QImage  # noqa: E402

from moodle_dl.gui.app_icon import DESKTOP_FILE_NAME, install_app_icon  # noqa: E402
from scripts import make_app_icon  # noqa: E402

pytestmark = pytest.mark.gui


def test_the_window_has_an_icon_in_all_sizes(qapp, window):
    install_app_icon(qapp)
    icon = window().windowIcon()

    assert [size.width() for size in sorted(icon.availableSizes(), key=lambda size: size.width())] == list(
        make_app_icon.SIZES
    )
    assert qapp.desktopFileName() == DESKTOP_FILE_NAME


def test_the_pictures_are_made_from_the_drawings(qapp):
    for png_path, (svg_path, size) in make_app_icon.drawings().items():
        saved = QImage(str(png_path))
        drawn = make_app_icon.draw(svg_path, size)

        assert (saved.width(), saved.height()) == (size, size), png_path
        assert png_path.stat().st_size < 5000
        for x in range(0, size, max(1, size // 16)):
            for y in range(0, size, max(1, size // 16)):
                # Versions of Qt can round the colour of an edge in another way.
                assert _difference(saved.pixelColor(x, y), drawn.pixelColor(x, y)) <= 16, (png_path, x, y)


def _difference(one: QColor, other: QColor) -> int:
    if one.alpha() == other.alpha() == 0:
        return 0
    return max(abs(a - b) for a, b in zip(one.getRgb(), other.getRgb(), strict=True))
