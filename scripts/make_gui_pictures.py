"""Make all pictures of the GUI in the README and in docs/user/gui.md again.

    uv run python scripts/make_gui_pictures.py                 # into docs/user/pictures
    uv run python scripts/make_gui_pictures.py --out /tmp/pictures --dark

Drives the real window through a first use, against an invented Moodle site on this computer. Needs the font
Noto Sans, but no network and no display. The settings of the user are neither read nor changed. The same version of
Qt gives the same pictures. optipng makes the files smaller, if it is installed.
"""

import argparse
import faulthandler
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PICTURE_FOLDER = ROOT / 'docs' / 'user' / 'pictures'
PIXELS_PER_POINT = 2
SECONDS_FOR_ALL_PICTURES = 300


def leave_the_profile_of_the_user(home: Path) -> None:
    "Qt reads these variables when it is imported or started, and also takes the look of the desktop from them."
    for name in list(os.environ):
        if name.startswith(('QT_', 'XDG_')) or name.lower().endswith('_proxy'):
            del os.environ[name]
    os.environ.update(
        HOME=str(home),
        USERPROFILE=str(home),
        APPDATA=str(home / 'config'),
        LOCALAPPDATA=str(home / 'data'),
        XDG_CONFIG_HOME=str(home / 'config'),
        XDG_DATA_HOME=str(home / 'data'),
        XDG_CACHE_HOME=str(home / 'cache'),
        XDG_STATE_HOME=str(home / 'state'),
        QT_QPA_PLATFORM='offscreen',
        QT_SCALE_FACTOR=str(PIXELS_PER_POINT),
        QT_FONT_DPI='96',
    )
    if sys.platform == 'win32':
        # The offscreen platform finds no fonts on Windows by itself.
        os.environ['QT_QPA_FONTDIR'] = os.path.join(os.environ['WINDIR'], 'Fonts')


def compress(pictures: list[Path]) -> None:
    optipng = shutil.which('optipng')
    if optipng is None:
        print('optipng is not installed, so the files are larger than they could be.')
        return
    subprocess.run([optipng, '-quiet', '-o2', '-strip', 'all', *map(str, pictures)], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=PICTURE_FOLDER, help='the folder for the pictures')
    parser.add_argument('--dark', action='store_true', help='all pictures in the dark theme too, not only one')
    parser.add_argument('--draft', action='store_true', help='faster: any font will do, and no optipng')
    args = parser.parse_args()

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    faulthandler.dump_traceback_later(SECONDS_FOR_ALL_PICTURES, exit=True)
    # On Windows a file can still be open for a moment.
    with tempfile.TemporaryDirectory(prefix='moodle-dl-pictures-', ignore_cleanup_errors=True) as home:
        leave_the_profile_of_the_user(Path(home))
        sys.path.insert(0, str(ROOT))
        from gui_pictures.first_use import make_pictures

        pictures = make_pictures(out, Path(home), all_dark=args.dark, any_font=args.draft)
    if not args.draft:
        compress(pictures)
    size_kb = sum(path.stat().st_size for path in pictures) // 1024
    print(f'{len(pictures)} pictures, {size_kb} kB, in {out}')


if __name__ == '__main__':
    main()
