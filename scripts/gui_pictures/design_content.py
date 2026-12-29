"""What the design page shows of the program: pictures, colours, sizes, icons, words and mails."""

import json
import logging
import re
import shutil
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

from make_gui_pictures import PIXELS_PER_POINT, ROOT
from PySide6.QtCore import qVersion
from PySide6.QtGui import QImage, QPainter

from gui_pictures import LANGUAGES, THEMES, demo_site
from gui_pictures.camera import described_states
from gui_pictures.first_use import FONT, FONT_SIZE, high_contrast_system
from moodle_dl.config import ConfigHelper
from moodle_dl.file_naming import FileNaming
from moodle_dl.gui import app_icon, i18n, theme
from moodle_dl.moodle.error_answers import MoodleErrorAnswer
from moodle_dl.notifications import get_service_class
from moodle_dl.notifications.mail import mail_formatter
from moodle_dl.types import Course, File, TaskStatus
from tests.conftest import make_opts
from tests.contrast import contrast

PRINCIPLES = ROOT / 'docs' / 'gui-design.md'


def write_page(source: Path, pictures: Path, out: Path, home: Path) -> None:
    """
    Everything that the page needs, ready to publish.
    @param pictures: Has the pictures of the ways through the program
    @param out: Must not exist yet
    """
    texts = {path.stem: json.loads(path.read_text(encoding='utf-8')) for path in source.glob('*.json')}
    _check_that_every_state_has_a_text(pictures)
    out.mkdir(parents=True)
    for path in source.iterdir():
        if path.suffix in ('.html', '.css', '.js'):
            shutil.copyfile(path, out / path.name)
    (out / 'theme.css').write_text(_theme_css(), encoding='utf-8')
    design = {
        'made': _made(),
        'texts': texts,
        'principles': _principles(PRINCIPLES.read_text(encoding='utf-8')),
        'pictures': _write_sheets(pictures, out / 'pictures'),
        'colors': _colors(),
        'type': {'font': FONT, 'points': FONT_SIZE, 'factors': theme.FONT_FACTORS},
        'spaces': {name: value for name, value in vars(theme).items() if name.startswith(('SPACE', 'WIDEST'))},
        'iconFactors': {'ICON_BESIDE_A_TEXT': 1}
        | {name: value for name, value in vars(theme).items() if name.startswith('ICON_') and isinstance(value, float)},
        'icons': {path.stem: _svg_without_size(path) for path in sorted(theme.ICON_FOLDER.glob('*.svg'))},
        'words': _words(texts['words']),
        'mails': _write_mails(out / 'mails', home),
        'appIcons': _copy_app_icons(out / 'icons'),
    }
    data = json.dumps(design, ensure_ascii=False, indent=1)
    (out / 'design.js').write_text(f'window.DESIGN = {data};\n', encoding='utf-8')


def _made() -> dict[str, str]:
    commit = subprocess.run(
        ['git', 'log', '-1', '--format=%h'], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()
    return {'on': datetime.now(UTC).date().isoformat(), 'commit': commit, 'qt': qVersion()}


def _principles(guide: str) -> list[dict[str, str]]:
    "The numbered list in the section about the principles."
    section = guide.partition('## 2. Principles')[2].partition('\n## ')[0]
    entries = re.findall(r'^\d+\. \*\*(.+?)\*\*(.*?)(?=^\d+\. |\Z)', section, re.MULTILINE | re.DOTALL)
    if not entries:
        raise SystemExit(f'{PRINCIPLES} has no list of principles any more')
    # The page has other sections, and shows no code. A text that goes on behind the title keeps its space.
    return [
        {'title': title.replace('`', ''), 'text': re.sub(r'\s+', ' ', re.sub(r' \(section 3\)|`', '', text)).rstrip()}
        for title, text in entries
    ]


def _check_that_every_state_has_a_text(pictures: Path) -> None:
    described = described_states()
    shown = {folder.name for folder in (pictures / 'en').iterdir()}
    if described != shown:
        raise SystemExit(
            f'pages.json and the program differ. Without a text: {sorted(shown - described)}.'
            f' Not shown by the program: {sorted(described - shown)}.'
        )


def _write_sheets(pictures: Path, out: Path) -> dict:
    """
    The pictures of a state in all themes stand below each other in one file. So the page changes the theme without
    loading, and there are few files to publish.

    @return: For each state, language and size the file, and the place of each theme in it, in logical pixels.
    """
    out.mkdir(parents=True)
    sheets: dict = {}
    with ThreadPoolExecutor() as pool:
        jobs = {}
        for language in LANGUAGES:
            for folder in sorted((pictures / language).iterdir()):
                # A dialog has only its own size and the one with the large font.
                for name, sizes in {'wide': ['wide'], 'small': ['small', 'dialog', 'large']}.items():
                    paths = {(size, of): folder / f'{size}-{of}.png' for size in sizes for of in THEMES}
                    paths = {tile: path for tile, path in paths.items() if path.is_file()}
                    if paths:
                        file = out / f'{folder.name}-{language}-{name}.webp'
                        jobs[folder.name, language, name] = pool.submit(_write_sheet, paths, file)
        for (state, language, _name), job in jobs.items():
            sheets.setdefault(state, {}).setdefault(language, {}).update(job.result())
    return sheets


def _write_sheet(paths: dict[tuple[str, str], Path], out: Path) -> dict:
    tiles = {tile: QImage(str(path)) for tile, path in paths.items()}
    width, height = max(tile.width() for tile in tiles.values()), sum(tile.height() for tile in tiles.values())
    sheet = QImage(width, height, QImage.Format.Format_RGB32)
    sheet.fill(0)
    painter = QPainter(sheet)
    places: dict = {}
    top = 0
    for (size, name), tile in tiles.items():
        tile.setDevicePixelRatio(1)
        painter.drawImage(0, top, tile)
        place = {'file': f'pictures/{out.name}', 'sheet': width / PIXELS_PER_POINT}
        place |= {'width': tile.width() / PIXELS_PER_POINT, 'height': tile.height() / PIXELS_PER_POINT, 'tops': {}}
        places.setdefault(size, place)['tops'][name] = top / PIXELS_PER_POINT
        top += tile.height()
    painter.end()
    # Without loss, otherwise letters and thin lines get blurred.
    if not sheet.save(str(out), 'webp', 100):
        raise OSError(f'{out} could not be written')
    return places


def _colors() -> dict:
    colors = {
        'light': theme.LIGHT,
        'dark': theme.DARK,
        'contrast': theme.high_contrast_colors(high_contrast_system()),
    }

    def lowest(pairs, of: theme.Colors) -> dict:
        values = {pair: contrast(getattr(of, pair[0]), getattr(of, pair[1])) for pair in pairs}
        pair = min(values, key=values.get)
        return {'pair': pair, 'value': round(values[pair], 2)}

    return {
        name: {
            'values': asdict(of),
            'text': lowest(theme.TEXT_PAIRS, of),
            'controls': lowest(theme.CONTROL_PAIRS, of),
        }
        for name, of in colors.items()
    }


def _theme_css() -> str:
    "The page has the colours of the program."
    lines = [
        f'  --{name.replace("_", "-")}: light-dark({light}, {getattr(theme.DARK, name)});'
        for name, light in asdict(theme.LIGHT).items()
        if name != 'pictures'
    ]
    return ':root {\n' + '\n'.join(lines) + '\n}\n'


def _svg_without_size(path: Path) -> str:
    return re.sub(r' (width|height)="24"', '', path.read_text(encoding='utf-8')).replace('\n', '')


def _words(groups: list[dict]) -> list[dict]:
    "The German words come from the catalog, so that the page never shows another one than the program."
    catalog: dict[str, str] = {}
    for message in ElementTree.parse(Path(i18n.__file__).parent / 'moodledl_de.ts').iter('message'):
        catalog[message.findtext('source')] = message.findtext('translation')
    missing = [word for group in groups for word in group['words'] if word not in catalog]
    if missing:
        raise SystemExit(f'words.json has words that the program does not use any more: {missing}')
    return [{**group, 'words': [[word, catalog[word]] for word in group['words']]} for group in groups]


def _copy_app_icons(out: Path) -> list[int]:
    out.mkdir(parents=True)
    folder = Path(app_icon.__file__).parent
    sizes = sorted(int(path.stem.rpartition('-')[2]) for path in folder.glob('moodle-dl-*.png'))
    for size in sizes:
        shutil.copyfile(folder / f'moodle-dl-{size}.png', out / f'moodle-dl-{size}.png')
    return sizes


def _write_mails(out: Path, home: Path) -> list[dict]:
    "Real mails of the program about invented news, in both languages and as they look in a light and a dark program."
    logging.getLogger().setLevel(logging.ERROR)
    out.mkdir(parents=True)
    shutil.copyfile(Path(mail_formatter.__file__).parent / 'ribbon.png', out / 'ribbon.png')
    mails = []
    for language in LANGUAGES:
        for kind, subject, html_text in _mails_in(language, home):
            html_text = html_text.replace(f'cid:{mail_formatter.PICTURE_ID}', 'ribbon.png')
            for scheme, query in (('light', 'not all'), ('dark', 'all')):
                shown = re.sub(r'@media\s*\(prefers-color-scheme:\s*dark\)', f'@media {query}', html_text)
                (out / f'{kind}-{language}-{scheme}.html').write_text(shown, encoding='utf-8')
            mails.append({'kind': kind, 'language': language, 'subject': subject})
    return mails


def _mails_in(language: str, home: Path) -> Iterator[tuple[str, str, str]]:
    "@return: The kind, the subject and the HTML of each mail."
    folder = home / f'mails-{language}'
    folder.mkdir()
    config = ConfigHelper(make_opts(folder))
    for key, value in {'language': language, 'moodle_domain': 'moodle.nordhaven.example', 'moodle_path': '/'}.items():
        config.set_property(key, value)
    settings = {'sender': 'a@example.org', 'server_host': 'localhost', 'server_port': 1, 'target': 'b@example.org'}
    service = get_service_class('mail')(config, {**settings, 'send_error_msg': True})
    delivered: list = []
    service.deliver = delivered.append

    def text(name: str) -> str:
        return name if language == 'en' else demo_site.GERMAN[name]

    def course_of(*files: File, course_id: int) -> Course:
        return Course(course_id, text(demo_site.COURSES[course_id]), list(files), naming=FileNaming(restricted=False))

    def file_of(material: demo_site.Material, **changes) -> File:
        shown = material.in_language(language)
        file = File(
            module_id=shown.number,
            section_name=shown.section,
            section_id=1,
            module_name=shown.filename.rpartition('.')[0],
            content_filepath='/',
            content_filename=shown.filename,
            content_fileurl='',
            content_filesize=shown.size_bytes,
            content_timemodified=shown.changed_at,
            module_modname='resource',
            content_type='file',
            content_isexternalfile=False,
        )
        for name, value in changes.items():
            setattr(file, name, value)
        return file

    post = folder / 'post.md'
    post.write_text(demo_site.POST[language], encoding='utf-8')
    news = file_of(demo_site.POST_FILE)
    news.content_type, news.module_modname, news.saved_to = 'description', 'forum', str(post)
    failed = [
        SimpleNamespace(file=file_of(material), course=course_of(course_id=material.course_id), status=TaskStatus())
        for material in (demo_site.ASSIGNMENT, demo_site.RECORDING)
    ]
    failed[0].status.error = MoodleErrorAnswer('You do not have the permission to see this file', 'nopermissions')
    failed[1].status.error = ConnectionResetError('Connection reset by peer')

    changes = [
        course_of(
            file_of(demo_site.LECTURE_12),
            file_of(demo_site.EXERCISES),
            file_of(demo_site.SOLUTIONS, modified=1),
            course_id=2184,
        ),
        course_of(file_of(demo_site.EXAMPLES), course_id=2201),
    ]
    for kind, send, subject in (
        ('news', service.notify_about_changes_in_moodle, changes),
        ('post', service.notify_about_changes_in_moodle, [course_of(news, course_id=2184)]),
        ('failed', service.notify_about_failed_downloads, failed),
        ('error', service.notify_about_error, ConnectionError('moodle.nordhaven.example does not answer')),
    ):
        send(subject)
        if len(delivered) != 1:
            raise RuntimeError(f'The mail about "{kind}" was not written once, but {len(delivered)} times')
        ((title, _plain_text, html_text),) = delivered.pop()
        yield kind, title, html_text
