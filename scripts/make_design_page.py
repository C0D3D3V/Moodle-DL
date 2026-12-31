"""Make the design page of the GUI: all pages, states and dialogs of the real program, with their rules and decisions.

    uv run python scripts/make_design_page.py                  # into ui-shots/new-design, which git ignores
    uv run python scripts/make_design_page.py --out /tmp/design

The folder opens in a browser from the disk. Needs the font Noto Sans, but no network and no display. The settings of
the user are neither read nor changed.

The texts of the page, its style and its code lie in gui_pictures/design_page/. Colours, sizes, icons, words, mails and
pictures come from the program itself. The script stops if a state of the program has no text or the other way round.
"""

import argparse
import faulthandler
import sys
import tempfile
from pathlib import Path

from gui_pictures.own_files import read_own_files, replace_own_files
from gui_pictures.states import all_states
from make_gui_pictures import ROOT, leave_the_profile_of_the_user
from make_page_pictures import HELP_FOR_THE_FOLDER, clean_up_when_stopped, folder_for_pictures, take_pictures

# Not ui-shots/design: the main checkout keeps the last complete book there.
DESIGN_FOLDER = ROOT / 'ui-shots' / 'new-design'
SOURCE = ROOT / 'scripts' / 'gui_pictures' / 'design_page'
SECONDS_FOR_THE_PAGE = 300
MANIFEST = 'files.json'


def read_manifest(out: Path) -> dict[str, str]:
    return read_own_files(out, MANIFEST, always_made=['design.js'])


def replace_page(made: Path, out: Path) -> None:
    "Names the changed files, because only those have to be published again."
    before = read_manifest(out)
    now, gone = replace_own_files(made, out, MANIFEST, before, is_outdated=lambda _name: True)
    changed = [name for name, digest in now.items() if before.get(name) != digest]
    print(f'{len(now)} files, {sum((out / name).stat().st_size for name in now) // 1024} kB, in {out}')
    print('Changed: ' + (', '.join(changed) if before else 'all of them, this is the first time'))
    if gone:
        print('Not made any more, take them away: ' + ', '.join(gone))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=folder_for_pictures, default=DESIGN_FOLDER, help=HELP_FOR_THE_FOLDER)
    parser.add_argument('--draft', action='store_true', help='any font')
    arguments = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    clean_up_when_stopped()
    # Before the long part, so that a wrong folder is found at once.
    read_manifest(arguments.out)
    with tempfile.TemporaryDirectory(prefix='moodle-dl-design-', ignore_cleanup_errors=True) as home:
        pictures = Path(home) / 'pictures'
        take_pictures(all_states(), pictures, arguments.draft)
        # Each way through the program has a limit of its own.
        faulthandler.dump_traceback_later(SECONDS_FOR_THE_PAGE, exit=True)
        leave_the_profile_of_the_user(Path(home))
        from gui_pictures.design_content import write_page

        write_page(SOURCE, pictures, Path(home) / 'page', Path(home))
        replace_page(Path(home) / 'page', arguments.out)


if __name__ == '__main__':
    main()
