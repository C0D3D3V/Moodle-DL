"""Make the design page of the GUI: all pages, states and dialogs of the real program, with their rules and decisions.

    uv run python scripts/make_design_page.py                  # into ui-shots/design, which git ignores
    uv run python scripts/make_design_page.py --out /tmp/design

The folder is ready to publish, and also opens in a browser from the disk. Takes about two minutes. Needs the font Noto
Sans, but no network and no display. The settings of the user are neither read nor changed.

The texts of the page, its style and its code lie in gui_pictures/design_page/. Colours, sizes, icons, words, mails and
pictures come from the program itself. The script stops if a state of the program has no text or the other way round.
"""

import argparse
import faulthandler
import hashlib
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from make_gui_pictures import ROOT, leave_the_profile_of_the_user

DESIGN_FOLDER = ROOT / 'ui-shots' / 'design'
SOURCE = ROOT / 'scripts' / 'gui_pictures' / 'design_page'
LANGUAGES = ('en', 'de')
SECONDS_FOR_ALL = 900
MANIFEST = 'files.json'


def make_tour(arguments: argparse.Namespace) -> None:
    "One way through the program, in a process of its own, because language and font count for a whole process."
    with tempfile.TemporaryDirectory(prefix='moodle-dl-design-', ignore_cleanup_errors=True) as home:
        leave_the_profile_of_the_user(Path(home))
        from gui_pictures.first_use import make_design_pictures

        make_design_pictures(
            arguments.out, Path(home), arguments.tour, has_large_font=arguments.large_font, any_font=arguments.draft
        )


def run_tours(folder: Path, any_font: bool) -> None:
    def run_tour(language: str, has_large_font: bool) -> None:
        command = [sys.executable, __file__, '--tour', language, '--out', str(folder / language)]
        command += ['--large-font'] * has_large_font + ['--draft'] * any_font
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise SystemExit(f'The way through the program in "{language}" failed:\n{result.stderr[-4000:]}')

    with ThreadPoolExecutor() as pool:
        tours = [pool.submit(run_tour, language, is_large) for language in LANGUAGES for is_large in (False, True)]
        for tour in tours:
            tour.result()


def report_changes(out: Path) -> None:
    "Names the files that differ from the last time, because only those have to be published again."
    manifest = out / MANIFEST
    before = json.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {}
    now = {
        path.relative_to(out).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(out.rglob('*'))
        if path.is_file() and path.name != MANIFEST
    }
    manifest.write_text(json.dumps(now, indent=1), encoding='utf-8')
    changed = [name for name, digest in now.items() if before.get(name) != digest]
    gone = sorted(before.keys() - now.keys())
    print(f'{len(now)} files, {sum((out / name).stat().st_size for name in now) // 1024} kB, in {out}')
    print('Changed: ' + (', '.join(changed) if before else 'all of them, this is the first time'))
    if gone:
        print('Not made any more, take them away: ' + ', '.join(gone))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=DESIGN_FOLDER, help='the folder for the page')
    parser.add_argument('--draft', action='store_true', help='any font')
    parser.add_argument('--tour', choices=LANGUAGES, help=argparse.SUPPRESS)
    parser.add_argument('--large-font', action='store_true', help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    arguments.out = arguments.out.resolve()
    sys.path.insert(0, str(ROOT))
    faulthandler.dump_traceback_later(SECONDS_FOR_ALL, exit=True)
    if arguments.tour:
        make_tour(arguments)
        return

    with tempfile.TemporaryDirectory(prefix='moodle-dl-design-', ignore_cleanup_errors=True) as home:
        pictures = Path(home) / 'pictures'
        run_tours(pictures, arguments.draft)
        leave_the_profile_of_the_user(Path(home))
        from gui_pictures.design_content import write_page

        write_page(SOURCE, pictures, arguments.out, Path(home))
    report_changes(arguments.out)


if __name__ == '__main__':
    main()
