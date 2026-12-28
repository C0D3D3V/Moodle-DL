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

from moodle_dl.gui.theme import LIGHT  # noqa: E402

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


@pytest.fixture
def design_content(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from gui_pictures import design_content

    return design_content


@pytest.fixture
def pictures(tmp_path) -> Path:
    "Small pictures in place of those of the program, for every state that has a text."
    folder = tmp_path / 'pictures'
    pages = json.loads((SCRIPTS / 'gui_pictures' / 'design_page' / 'pages.json').read_text(encoding='utf-8'))
    for number, state in enumerate(state for page in pages for state in page['states']):
        for language in ('en', 'de'):
            (folder / language / state['id']).mkdir(parents=True)
            for theme in ('light', 'dark', 'contrast'):
                image = QImage(20, 10, QImage.Format.Format_RGB32)
                image.fill(number)
                assert image.save(str(folder / language / state['id'] / f'wide-{theme}.png'))
    return folder


def test_design_page_has_everything_it_shows(qapp, design_content, pictures, tmp_path):
    out, home = tmp_path / 'design', tmp_path / 'home'
    home.mkdir()

    design_content.write_page(SCRIPTS / 'gui_pictures' / 'design_page', pictures, out, home)

    design = json.loads((out / 'design.js').read_text(encoding='utf-8').removeprefix('window.DESIGN = ')[:-2])
    sheets = [size for of in design['pictures'].values() for sizes in of.values() for size in sizes.values()]
    assert all((out / sheet['file']).is_file() for sheet in sheets)
    assert sheets[0]['tops'] == {'light': 0, 'dark': 5, 'contrast': 10}
    assert design['colors']['light']['values']['accent'] == LIGHT.accent
    assert ['Pause', 'Pausieren'] in [word for group in design['words'] for word in group['words']]
    mails = {f'{mail["kind"]}-{mail["language"]}' for mail in design['mails']}
    assert mails == {f'{kind}-{language}' for kind in ('news', 'post', 'failed', 'error') for language in ('en', 'de')}
    dark, light = (
        (out / 'mails' / f'news-de-{scheme}.html').read_text(encoding='utf-8') for scheme in ('dark', 'light')
    )
    assert '@media all{' in dark.replace(' {', '{')
    assert '@media not all{' in light.replace(' {', '{')
    assert 'cid:' not in dark


def test_design_page_stops_if_a_state_has_no_text(design_content, pictures, tmp_path):
    (pictures / 'en' / 'new-state').mkdir()

    with pytest.raises(SystemExit, match=r"Without a text: \['new-state'\]"):
        design_content.write_page(SCRIPTS / 'gui_pictures' / 'design_page', pictures, tmp_path / 'out', tmp_path)


def test_every_state_of_the_way_through_the_program_has_a_text(design_content):
    "Read from the code, because the whole way takes minutes. The script itself compares the real pictures."
    code = (SCRIPTS / 'gui_pictures' / 'first_use.py').read_text(encoding='utf-8')
    pages = json.loads((SCRIPTS / 'gui_pictures' / 'design_page' / 'pages.json').read_text(encoding='utf-8'))

    states = [state['id'] for page in pages for state in page['states']]

    assert len(states) == len(set(states))
    built_from_parts = {name for name in states if name.startswith(('login-', 'notifications-'))}
    assert [name for name in states if f"'{name}'" not in code and name not in built_from_parts] == []
