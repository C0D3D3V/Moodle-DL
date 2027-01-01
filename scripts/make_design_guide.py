"""Make a page of the design guide with pictures of the real program, for a private artifact.

    uv run python scripts/make_design_guide.py                  # into ui-shots/design-guide, which git ignores
    uv run python scripts/make_design_guide.py --out /tmp/guide

The text is docs/gui-design.md and the colours are those of gui/theme.py. The pictures show each page in its usual state
and the components, in light and dark. The script has no texts of its own about the design. The folder opens in a
browser from the disk. Needs the font Noto Sans, but no display. The settings of the user are neither read nor changed.
It publishes nothing, but names the files that differ from the last time (docs/development.md section 8).
"""

import argparse
import html
import re
import subprocess
import sys
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from gui_pictures.own_files import read_own_files, replace_own_files
from gui_pictures.states import pages_with_states
from make_gui_pictures import PIXELS_PER_POINT, ROOT
from make_page_pictures import HELP_FOR_THE_FOLDER, clean_up_when_stopped, folder_for_pictures, take_pictures
from markdown_it import MarkdownIt
from markdown_it.token import Token

GUIDE = ROOT / 'docs' / 'gui-design.md'
PAGE_FOLDER = ROOT / 'ui-shots' / 'design-guide'
TEMPLATE = ROOT / 'scripts' / 'gui_pictures' / 'design_guide.html'
LIST_OF_THE_FILES = 'files.json'
ADDRESS_OF_THE_DOCS = 'https://github.com/C0D3D3V/Moodle-DL/blob/main/docs/'
THEMES = ('light', 'dark')
# For each page of states.json that gets a picture, the state that a user sees most
USUAL_STATES = {
    'login': 'login',
    'folder': 'folder-first-start',
    'download': 'found-files',
    'courses': 'courses',
    'settings': 'settings',
    'notifications': 'notifications',
    'dialogs': 'course-options',
}
COMPONENTS = 'components'


def write_page(guide: str, pictures: Path, out: Path) -> None:
    "@param pictures: Has the pictures as <state>/<size>-<theme>.png"
    sizes = _write_pictures(pictures, out)
    title, body = _split_title(guide)
    page = TEMPLATE.read_text(encoding='utf-8')
    for name, content in {
        'colors': _colors(),
        'title': html.escape(title),
        'sections': ''.join(
            f'<a href="#{_id(heading)}">{html.escape(heading)}</a>'
            for heading in re.findall(r'^## \d+\. (.+)$', body, re.MULTILINE)
        ),
        'made': _made(),
        # The last one, so that nothing in the guide is taken for a place of the template.
        'guide': _guide_as_html(body, sizes),
    }.items():
        page = page.replace(f'{{{{{name}}}}}', content)
    (out / 'index.html').write_text(page, encoding='utf-8')


def _split_title(guide: str) -> tuple[str, str]:
    first_line, _, body = guide.partition('\n')
    return first_line.removeprefix('# '), body


def _id(heading: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', heading.lower()).strip('-')


def _write_pictures(pictures: Path, out: Path) -> dict[str, tuple[int, int]]:
    "@return: The width and height of each state, in logical pixels"
    from PySide6.QtGui import QImage

    out.mkdir(parents=True)
    sizes = {}
    for state in (*USUAL_STATES.values(), COMPONENTS):
        for theme in THEMES:
            source = pictures / state / f'wide-{theme}.png'
            if not source.is_file():
                source = pictures / state / f'dialog-{theme}.png'
            image = QImage(str(source))
            # Without loss, otherwise letters and thin lines get blurred.
            if image.isNull() or not image.save(str(out / f'{state}-{theme}.webp'), 'webp', 100):
                raise SystemExit(f'The picture {source} could not be read or written')
            sizes[state] = image.width() // PIXELS_PER_POINT, image.height() // PIXELS_PER_POINT
    return sizes


def _guide_as_html(body: str, sizes: dict[str, tuple[int, int]]) -> str:
    markdown = MarkdownIt('commonmark', {'html': False}).enable('table')
    tokens = markdown.parse(body)
    shown: list[Token] = []
    state = ''
    for number, token in enumerate(tokens):
        if token.type == 'heading_open':
            heading = tokens[number + 1].content
            page = re.search(r' \(`(.+)`\)$', heading)
            token.attrSet('id', _id(re.sub(r'^\d+\. | \(`.+`\)$', '', heading)))
            state = COMPONENTS if heading.endswith('. Components') else USUAL_STATES.get(page[1], '') if page else ''
        for child in token.children or []:
            address = child.attrGet('href')
            if child.type == 'link_open' and address and not address.startswith(('http', '#')):
                child.attrSet('href', ADDRESS_OF_THE_DOCS + address)
        if token.type == 'table_open':
            shown.append(_html('<div class="scroll" tabindex="0">'))
        shown.append(token)
        if token.type == 'table_close':
            shown.append(_html('</div>'))
        if token.type == 'heading_close' and state:
            shown.append(_html(_picture(state, sizes[state])))
    return markdown.renderer.render(shown, markdown.options, {})


def _html(text: str) -> Token:
    return Token('html_block', '', 0, content=text)


def _picture(state: str, size: tuple[int, int]) -> str:
    width, height = size
    title = next(states[state] for states in pages_with_states().values() if state in states)
    images = ''.join(
        f'<img class="{theme}" src="{state}-{theme}.webp" width="{width}" height="{height}" loading="lazy"'
        f' alt="{html.escape(title)}, {theme}">'
        for theme in THEMES
    )
    return f'<figure>{images}</figure>'


def _colors() -> str:
    from moodle_dl.gui import theme

    return '\n'.join(
        f'  --{name.replace("_", "-")}: light-dark({light}, {getattr(theme.DARK, name)});'
        for name, light in asdict(theme.LIGHT).items()
        if name != 'pictures'
    )


def _made() -> str:
    commit = subprocess.run(
        ['git', 'log', '-1', '--format=%h'], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()
    return f'{datetime.now(UTC).date().isoformat()}, commit {html.escape(commit or "unknown")}'


def read_list_of_the_files(out: Path) -> dict[str, str]:
    return read_own_files(out, LIST_OF_THE_FILES, always_made=['index.html'])


def replace_page(made: Path, out: Path) -> None:
    "Names the changed files, because only those have to be published again."
    before = read_list_of_the_files(out)
    now, gone = replace_own_files(made, out, LIST_OF_THE_FILES, before, is_outdated=lambda _name: True)
    changed = [name for name, digest in now.items() if before.get(name) != digest]
    print(f'{len(now)} files, {sum((out / name).stat().st_size for name in now) // 1024} kB, in {out}')
    print('Changed: ' + (', '.join(changed) if before else 'all of them, this is the first time'))
    if gone:
        print('Not made any more, take them away: ' + ', '.join(gone))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=folder_for_pictures, default=str(PAGE_FOLDER), help=HELP_FOR_THE_FOLDER)
    parser.add_argument('--draft', action='store_true', help='any font')
    arguments = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    clean_up_when_stopped()
    # Before the long part, so that a wrong folder is found at once.
    read_list_of_the_files(arguments.out)
    with tempfile.TemporaryDirectory(prefix='moodle-dl-design-', ignore_cleanup_errors=True) as folder:
        pictures, page = Path(folder) / 'pictures', Path(folder) / 'page'
        states = {*USUAL_STATES.values(), COMPONENTS}
        take_pictures(states, pictures, arguments.draft, ways=[('en', theme) for theme in THEMES])
        write_page(GUIDE.read_text(encoding='utf-8'), pictures / 'en', page)
        replace_page(page, arguments.out)


if __name__ == '__main__':
    main()
