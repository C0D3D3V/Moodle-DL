"""
The files that a release on GitHub gets beside the source code.

    python packaging/release_files.py collect <folder>          # adds the source of ffmpeg and prints all files
    python packaging/release_files.py attach <folder> <tag>     # only in the workflow, for a release of the maintainer
"""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from sources import FFMPEG, fetch

# The links in the guide end with these names, so they never change.
PACKAGES = ('Moodle-DL-Windows-Setup.exe', 'Moodle-DL-macOS.dmg', 'Moodle-DL-Linux-x86_64.AppImage')
CHECKSUMS = 'SHA256SUMS'
# The LGPL asks for it, because each package contains a program built from it.
SOURCE_OF_FFMPEG = FFMPEG.url.rsplit('/', 1)[1]


def collect(folder: Path) -> None:
    packages = _files_in(folder)
    if not packages:
        raise SystemExit('No package has passed its test, so there is nothing for the release.')
    shutil.copy2(fetch(FFMPEG), folder / SOURCE_OF_FFMPEG)
    print('These files belong to the release:\n')
    print(textwrap.indent(_as_text(_checksums(folder)), '    '))
    print(f'{CHECKSUMS} with these lines comes with them.')
    for name in PACKAGES:
        if name not in packages:
            print(f'\nMissing, because its job has failed: {name}')


def attach(folder: Path, tag: str) -> None:
    "A package that an earlier try has attached stays there if this one has no newer file for it."
    new = _checksums(folder)
    answer = json.loads(_gh('release', 'view', tag, '--json', 'assets'))
    attached = {
        asset['name']: (asset['digest'] or '').removeprefix('sha256:')
        for asset in answer['assets']
        if asset['name'] in (*PACKAGES, SOURCE_OF_FFMPEG)
    }
    for name, checksum in new.items():
        if attached.get(name) != checksum:
            _gh('release', 'upload', tag, str(folder / name), '--clobber')
    with tempfile.TemporaryDirectory() as temporary_folder:
        checksums = Path(temporary_folder) / CHECKSUMS
        checksums.write_text(_as_text(attached | new), encoding='ascii', newline='\n')
        _gh('release', 'upload', tag, str(checksums), '--clobber')


def _files_in(folder: Path) -> set[str]:
    names = {file.name for file in folder.iterdir()}
    if unknown := names - {*PACKAGES, SOURCE_OF_FFMPEG}:
        raise SystemExit(f'These files do not belong to a release: {sorted(unknown)}')
    return names


def _checksums(folder: Path) -> dict[str, str]:
    return {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in sorted(_files_in(folder))}


def _as_text(checksums: dict[str, str]) -> str:
    "In the form that `sha256sum --check` reads"
    return ''.join(f'{checksum}  {name}\n' for name, checksum in sorted(checksums.items()))


def _gh(*arguments: str) -> str:
    print(f'> gh {" ".join(arguments)}', flush=True)
    return subprocess.run(['gh', *arguments], check=True, stdout=subprocess.PIPE, text=True).stdout


if __name__ == '__main__':
    command, folder, *tag = sys.argv[1:]
    {'collect': collect, 'attach': attach}[command](Path(folder), *tag)
