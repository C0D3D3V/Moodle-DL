"""Make the PNG files of the program icon and of the mail header from their SVG drawings.

    uv run python scripts/make_app_icon.py

The small sizes have drawings of their own, so that the arrow stays clear. Uses optipng if it is installed.
"""

import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
ICON_FOLDER = ROOT / 'moodle_dl' / 'gui' / 'app_icon'
MAIL_FOLDER = ROOT / 'moodle_dl' / 'notifications' / 'mail'
SIZES_WITH_OWN_DRAWING = (16, 24, 32)
SIZES = (*SIZES_WITH_OWN_DRAWING, 48, 64, 128, 256, 512)
# Shown with 72 x 72, so it stays sharp on screens with a scale of 200 %.
MAIL_PICTURE_PIXELS = 144


def drawings() -> dict[Path, tuple[Path, int]]:
    "@return: For each PNG file its drawing and its size in pixels"
    pictures = {
        ICON_FOLDER / f'moodle-dl-{size}.png': (
            ICON_FOLDER / (f'moodle-dl-{size}.svg' if size in SIZES_WITH_OWN_DRAWING else 'moodle-dl.svg'),
            size,
        )
        for size in SIZES
    }
    pictures[MAIL_FOLDER / 'ribbon.png'] = (MAIL_FOLDER / 'ribbon.svg', MAIL_PICTURE_PIXELS)
    return pictures


def draw(svg_path: Path, size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    QSvgRenderer(str(svg_path)).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def main() -> None:
    pictures = drawings()
    for png_path, (svg_path, size) in pictures.items():
        draw(svg_path, size).save(str(png_path))
    if optipng := shutil.which('optipng'):
        subprocess.run([optipng, '-quiet', '-o5', '-strip', 'all', *map(str, pictures)], check=True)
    for png_path in pictures:
        print(f'{png_path.relative_to(ROOT)}: {png_path.stat().st_size} bytes')


if __name__ == '__main__':
    main()
