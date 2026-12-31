"""Make the pictures of chosen pages of the GUI, in all their states, themes, languages, sizes and both font sizes.

    uv run python scripts/make_page_pictures.py download settings    # into ui-shots/pages, which git ignores
    uv run python scripts/make_page_pictures.py no-new-files --out /tmp/pictures
    uv run python scripts/make_page_pictures.py                      # lists all pages and states

The pictures come from the real window, on its way through a first use of an invented Moodle site on this computer. They
are named <language>/<state>/<size>-<theme>.png and replace those of an earlier run. At the end the script names the
states that look different from then. Needs the font Noto Sans, but no network and no display. The settings of the user
are neither read nor changed.
"""

import argparse
import faulthandler
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gui_pictures import LANGUAGES, LARGE_FONT, THEMES
from gui_pictures.states import pages_with_states, states_of
from make_gui_pictures import ROOT, leave_the_profile_of_the_user

PICTURE_FOLDER = ROOT / 'ui-shots' / 'pages'
SECONDS_FOR_ONE_WAY = 900


def take_pictures(states: Collection[str], folder: Path, any_font: bool) -> None:
    "As <language>/<state>/<size>-<theme>.png."

    def go_through_the_program(language: str, look: str) -> None:
        "In a process of its own, because language, theme and font count for a whole process."
        command = [sys.executable, __file__, *sorted(states), '--way', language, look, '--out', str(folder / language)]
        command += ['--draft'] * any_font
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise SystemExit(
                f'The way through the program in "{language}" with the look "{look}" failed:\n{result.stderr[-4000:]}'
            )

    with ThreadPoolExecutor(os.cpu_count()) as pool:
        ways = [
            pool.submit(go_through_the_program, language, look)
            for language in LANGUAGES
            for look in (*THEMES, LARGE_FONT)
        ]
        for way in ways:
            way.result()


def _go_one_way(arguments: argparse.Namespace) -> None:
    faulthandler.dump_traceback_later(SECONDS_FOR_ONE_WAY, exit=True)
    with tempfile.TemporaryDirectory(prefix='moodle-dl-pages-', ignore_cleanup_errors=True) as home:
        leave_the_profile_of_the_user(Path(home))
        from gui_pictures.first_use import make_design_pictures

        make_design_pictures(
            arguments.out,
            Path(home),
            *arguments.way,
            any_font=arguments.draft,
            states=states_of(arguments.names),
        )


def replace_pictures(made: Path, out: Path) -> list[str]:
    "@return: The states that had other pictures before or none, as <language>/<state>."
    changed = set()
    for picture in sorted(made.rglob('*.png')):
        name = picture.relative_to(made)
        if not (out / name).is_file() or (out / name).read_bytes() != picture.read_bytes():
            changed.add(name.parent.as_posix())
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(picture, out / name)
    return sorted(changed)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('names', nargs='*', metavar='NAME', help='a page or a single state')
    parser.add_argument('--out', type=Path, default=PICTURE_FOLDER, help='the folder for the pictures')
    parser.add_argument('--draft', action='store_true', help='any font')
    parser.add_argument('--way', nargs=2, help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    if not arguments.names:
        for page, states in pages_with_states().items():
            print(page, *(f'    {name}: {title}' for name, title in states.items()), sep='\n')
        return
    try:
        states = states_of(arguments.names)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    arguments.out = arguments.out.resolve()
    sys.path.insert(0, str(ROOT))
    if arguments.way:
        _go_one_way(arguments)
        return
    with tempfile.TemporaryDirectory(prefix='moodle-dl-pages-', ignore_cleanup_errors=True) as folder:
        take_pictures(states, Path(folder), arguments.draft)
        changed = replace_pictures(Path(folder), arguments.out)
    print(f'The pictures of {len(states)} states are in {arguments.out}')
    print('New or different: ' + (', '.join(changed) or 'none'))


if __name__ == '__main__':
    main()
