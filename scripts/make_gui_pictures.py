"""Make all pictures of the GUI in the README and in docs/user/gui.md again.

    uv run python scripts/make_gui_pictures.py                 # into ui-shots/guide, which git ignores
    uv run python scripts/make_gui_pictures.py --out /tmp/pictures --dark

Drives the real window through a first use, against an invented Moodle site on this computer. Needs the font
Noto Sans, but no network and no display. The settings of the user are neither read nor changed. The same version of
Qt gives the same pictures. The pictures lie on GitHub and not in the repository. gui_pictures/uploads.json has their
addresses, and at the end the script names the pictures that must be uploaded again. It uploads nothing itself.
"""

import argparse
import faulthandler
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PICTURE_FOLDER = ROOT / 'ui-shots' / 'guide'
UPLOADS = ROOT / 'scripts' / 'gui_pictures' / 'uploads.json'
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
        XDG_RUNTIME_DIR=str(home / 'run'),
        QT_QPA_PLATFORM='offscreen',
        QT_SCALE_FACTOR=str(PIXELS_PER_POINT),
        QT_FONT_DPI='96',
    )
    # Qt refuses one that others can open.
    (home / 'run').mkdir(mode=0o700, exist_ok=True)
    if sys.platform == 'win32':
        # The offscreen platform finds no fonts on Windows by itself.
        os.environ['QT_QPA_FONTDIR'] = os.path.join(os.environ['WINDIR'], 'Fonts')


def compress(optipng: str, pictures: list[Path]) -> None:
    subprocess.run([optipng, '-quiet', '-o2', '-strip', 'all', *map(str, pictures)], check=True)


def compare_with_uploads(pictures: list[Path], uploads: dict[str, dict[str, str]]) -> list[str]:
    "@return: One line for each picture that is not the uploaded one, or that is not made any more."
    made = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in pictures}
    lines = [
        f'{name}: {"changed" if name in uploads else "new"}, upload it'
        for name, sha256 in sorted(made.items())
        if name not in uploads or uploads[name]['sha256'] != sha256
    ]
    return lines + [f'{name}: not made any more, take it out of the list' for name in sorted(uploads.keys() - made)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=PICTURE_FOLDER, help='the folder for the pictures')
    parser.add_argument('--dark', action='store_true', help='all pictures in the dark theme too, only to look at')
    parser.add_argument('--draft', action='store_true', help='faster: any font, no optipng, no comparison')
    args = parser.parse_args()
    optipng = shutil.which('optipng')
    if optipng is None and not args.draft:
        raise SystemExit('Install optipng, or use --draft. Without it, every file differs from the uploaded one.')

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
        compress(optipng, pictures)
    size_kb = sum(path.stat().st_size for path in pictures) // 1024
    print(f'{len(pictures)} pictures, {size_kb} kB, in {out}')
    if not args.draft:
        uploads = json.loads(UPLOADS.read_text(encoding='utf-8'))
        if args.dark:
            pictures = [path for path in pictures if path.name in uploads or not path.stem.endswith('-dark')]
        differences = compare_with_uploads(pictures, uploads)
        print('\n'.join(differences) or 'All pictures are the uploaded ones, so there is nothing to upload.')


if __name__ == '__main__':
    main()
