"""The script, the list of uploaded pictures and the docs belong together. Nothing here asks for the uploads."""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip('PySide6')

from PySide6.QtGui import QImage  # noqa: E402

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'scripts'
UPLOADS = json.loads((SCRIPTS / 'gui_pictures' / 'uploads.json').read_text(encoding='utf-8'))
PICTURE_TYPES = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}


def test_script_makes_exactly_the_uploaded_pictures(tmp_path):
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / 'make_gui_pictures.py'), '--draft', '--out', str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert {path.name for path in tmp_path.iterdir()} == set(UPLOADS)
    assert not [path.name for path in tmp_path.iterdir() if QImage(str(path)).isNull()]


def test_script_names_the_pictures_that_differ_from_the_uploaded_ones(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from make_gui_pictures import compare_with_uploads

    pictures = [tmp_path / f'{name}.png' for name in ('same', 'changed', 'new')]
    for path in pictures:
        path.write_bytes(path.name.encode())
    uploads = {
        'same.png': {'sha256': hashlib.sha256(b'same.png').hexdigest()},
        'changed.png': {'sha256': hashlib.sha256(b'before').hexdigest()},
        'gone.png': {'sha256': ''},
    }

    lines = compare_with_uploads(pictures, uploads)

    assert [line.partition(',')[0] for line in lines] == [
        'changed.png: changed',
        'new.png: new',
        'gone.png: not made any more',
    ]


def test_docs_use_exactly_the_uploaded_addresses_with_an_alternative_text():
    texts = [(ROOT / name).read_text(encoding='utf-8') for name in ('README.md', 'docs/user/gui.md')]
    docs = '\n'.join(texts)
    images = re.findall(r'<img [^>]*>', docs)

    addresses = re.findall(r'https://github\.com/user-attachments/[^"\s)]+', docs)

    assert set(addresses) == {upload['url'] for upload in UPLOADS.values()}
    assert [image for image in images if not re.search(r' alt="[^"]{40,}"', image)] == []


def test_no_picture_lies_in_the_docs_folder():
    assert [path.name for path in (ROOT / 'docs').rglob('*') if path.suffix.lower() in PICTURE_TYPES] == []
