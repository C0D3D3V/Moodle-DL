"""Make the pictures of chosen pages of the GUI, in all their states, themes, languages, sizes and both font sizes.

    uv run python scripts/make_page_pictures.py download settings    # into ui-shots/pages, which git ignores
    uv run python scripts/make_page_pictures.py no-new-files --out /tmp/pictures
    uv run python scripts/make_page_pictures.py                      # lists all pages and states

The pictures come from the real window, on its way through a first use of an invented Moodle site on this computer. They
are named <language>/<state>/<size>-<theme>.png, the mails are web pages beside them. They replace those of an earlier
run, but no other files. At the end the script names the states that look different from then. Needs the font Noto Sans,
but no network and no display. The settings of the user are neither read nor changed.
"""

import argparse
import faulthandler
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Collection
from pathlib import Path, PurePosixPath

from gui_pictures import LANGUAGES, LARGE_FONT, THEMES
from gui_pictures.own_files import read_own_files, replace_own_files
from gui_pictures.states import all_states, pages_with_states, states_of
from make_gui_pictures import ROOT, leave_the_profile_of_the_user

ALL_WAYS = tuple((language, look) for language in LANGUAGES for look in (*THEMES, LARGE_FONT))
PICTURE_FOLDER = ROOT / 'ui-shots' / 'pages'
HELP_FOR_THE_FOLDER = 'where the result goes, only one run at a time for each folder'
LIST_OF_THE_PICTURES = 'pictures.json'
SECONDS_FOR_ONE_WAY = 900
SECONDS_BETWEEN_LOOKS = 0.05


def take_pictures(
    states: Collection[str], folder: Path, any_font: bool, ways: Collection[tuple[str, str]] = ALL_WAYS
) -> None:
    """
    As <language>/<state>/<size>-<theme>.png. Each language and each look has a way through the program in a process of
    its own, because language, theme and font count for a whole process. None of them outlives this function.
    """
    waiting = list(ways)
    running: list[_Way] = []
    # The parent removes the folders of the ways, because Qt still writes when a process ends.
    with tempfile.TemporaryDirectory(prefix='moodle-dl-pages-', ignore_cleanup_errors=True) as homes:
        try:
            while waiting or running:
                while waiting and len(running) < (os.cpu_count() or 1):
                    running.append(_Way(*waiting.pop(0), states, folder, Path(homes), any_font))
                for way in [way for way in running if way.has_ended()]:
                    way.check_that_it_was_successful()
                    running.remove(way)
                time.sleep(SECONDS_BETWEEN_LOOKS)
        finally:
            for way in running:
                way.stop()


class _Way:
    "A process that goes through the program in one language and one look."

    def __init__(
        self, language: str, look: str, states: Collection[str], folder: Path, homes: Path, any_font: bool
    ) -> None:
        self._name = f'"{language}" with the look "{look}"'
        # The camera finds the paths of this folder by its random name.
        home = tempfile.mkdtemp(dir=homes)
        self._errors = tempfile.TemporaryFile()
        command = [sys.executable, __file__, *sorted(states), '--way', language, look, home]
        command += ['--out', str(folder / language), *['--draft'] * any_font]
        self._process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._errors)

    def has_ended(self) -> bool:
        return self._process.poll() is not None

    def check_that_it_was_successful(self) -> None:
        self._process.stdin.close()
        self._errors.seek(0)
        errors = self._errors.read().decode('utf-8', errors='replace')
        self._errors.close()
        if self._process.returncode:
            raise SystemExit(f'The way through the program in {self._name} failed:\n{errors[-4000:]}')

    def stop(self) -> None:
        self._process.kill()
        self._process.wait()


def end_together_with_the_parent() -> None:
    "Standard input ends when the parent ends, in whatever way. No signal tells that on every system."

    def wait_for_the_end_of_the_parent() -> None:
        # Not sys.stdin: Python can not end while a thread waits in it.
        os.read(0, 1)
        os._exit(1)

    threading.Thread(target=wait_for_the_end_of_the_parent, daemon=True).start()


def clean_up_when_stopped() -> None:
    "By default these signals end Python at once, without `finally`. Windows does not send them."
    for name in ('SIGTERM', 'SIGHUP'):
        number = getattr(signal, name, None)
        if number is not None and signal.getsignal(number) != signal.SIG_IGN:
            signal.signal(number, lambda received, _frame: sys.exit(128 + received))


def _mails() -> set[str]:
    return set(pages_with_states()['mails'])


def _go_one_way(arguments: argparse.Namespace) -> None:
    faulthandler.dump_traceback_later(SECONDS_FOR_ONE_WAY, exit=True)
    language, look, home = arguments.way
    leave_the_profile_of_the_user(Path(home))
    from gui_pictures.first_use import make_pictures_of_pages
    from gui_pictures.mails import write_mails

    # Only now: on Windows, a library can hang while it is loaded if a thread already reads from standard input.
    end_together_with_the_parent()
    states = states_of(arguments.names)
    mails = states & _mails()
    if mails and look == THEMES[0]:
        write_mails(arguments.out, Path(home), language, mails)
    if states - mails:
        make_pictures_of_pages(
            arguments.out, Path(home), language, look, any_font=arguments.draft, states=states - mails
        )


def folder_for_pictures(text: str) -> Path:
    "For argparse. Refuses the folder in every checkout, because the last book of the old kind lies in the main one."
    folder = Path(text)
    for spelling in (folder.absolute(), folder.resolve()):
        names = [name.lower() for name in spelling.parts]
        if ('ui-shots', 'design') in zip(names, names[1:], strict=False):
            raise argparse.ArgumentTypeError('ui-shots/design holds the last book of the old kind, which is kept.')
    return folder.resolve()


def replace_pictures(made: Path, out: Path) -> list[str]:
    """
    The pictures of an earlier run go if their state was made again without them, or if there is no such state any more.
    @return: The states that had other pictures before or none, as <language>/<state>.
    """
    before = read_own_files(out, LIST_OF_THE_PICTURES)
    states = {picture.parent.relative_to(made).as_posix() for picture in made.rglob('*') if picture.is_file()}
    known_states = all_states()

    def is_outdated(name: str) -> bool:
        state = PurePosixPath(name).parent
        return state.as_posix() in states or state.name not in known_states

    now, gone = replace_own_files(made, out, LIST_OF_THE_PICTURES, before, is_outdated)
    changed = [name for name, digest in now.items() if before.get(name) != digest]
    return sorted(states & {PurePosixPath(name).parent.as_posix() for name in (*changed, *gone)})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        'names', nargs='*', metavar='NAME', help='a page or a single state; a name that is both stands for the page'
    )
    parser.add_argument('--out', type=folder_for_pictures, default=str(PICTURE_FOLDER), help=HELP_FOR_THE_FOLDER)
    parser.add_argument('--draft', action='store_true', help='any font')
    parser.add_argument('--way', nargs=3, help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    if not arguments.names:
        for page, states in pages_with_states().items():
            print(page, *(f'    {name}: {title}' for name, title in states.items()), sep='\n')
        return
    try:
        states = states_of(arguments.names)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    sys.path.insert(0, str(ROOT))
    if arguments.way:
        _go_one_way(arguments)
        return
    clean_up_when_stopped()
    # Before the long part, so that a wrong folder is found at once.
    read_own_files(arguments.out, LIST_OF_THE_PICTURES)
    with tempfile.TemporaryDirectory(prefix='moodle-dl-pages-', ignore_cleanup_errors=True) as folder:
        # Mails look the same in every look.
        ways = ALL_WAYS if states - _mails() else [(language, THEMES[0]) for language in LANGUAGES]
        take_pictures(states, Path(folder), arguments.draft, ways)
        changed = replace_pictures(Path(folder), arguments.out)
    print(f'The pictures of {len(states)} states are in {arguments.out}')
    print('New or different: ' + (', '.join(changed) or 'none'))


if __name__ == '__main__':
    main()
