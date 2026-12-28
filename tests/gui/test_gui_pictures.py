"""The script that makes the pictures of the docs works, and the docs show what it makes."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip('PySide6')

from PySide6.QtGui import QImage  # noqa: E402

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[2]
PICTURES = ROOT / 'docs' / 'user' / 'pictures'
MAX_BYTES_OF_ALL_PICTURES = 1_500_000


def names_in(folder: Path) -> set[str]:
    return {path.name for path in folder.glob('*.png')}


def test_script_makes_every_picture_of_the_docs(tmp_path):
    script = ROOT / 'scripts' / 'make_gui_pictures.py'

    result = subprocess.run(
        [sys.executable, str(script), '--draft', '--out', str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert names_in(tmp_path) == names_in(PICTURES)
    assert not [path.name for path in tmp_path.iterdir() if QImage(str(path)).isNull()]


def test_docs_use_every_picture_with_an_alternative_text():
    readme = (ROOT / 'README.md').read_text(encoding='utf-8')
    guide = (ROOT / 'docs' / 'user' / 'gui.md').read_text(encoding='utf-8')

    images = re.findall(r'<img [^>]*src="[^"]*pictures/([^"/]+)"[^>]*>', readme + guide)
    images_with_text = re.findall(r'<img [^>]*src="[^"]*pictures/([^"/]+)"[^>]* alt="[^"]{40,}"', readme + guide)

    assert set(images) == names_in(PICTURES)
    assert images == images_with_text


def test_pictures_stay_small():
    assert sum(path.stat().st_size for path in PICTURES.glob('*.png')) < MAX_BYTES_OF_ALL_PICTURES
