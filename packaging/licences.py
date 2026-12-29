"""Collects the licence texts of everything that lies in a package."""

import importlib.metadata
import shutil
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from sources import (
    APPIMAGE_RUNTIME,
    APPIMAGE_RUNTIME_LICENCE,
    FFMPEG,
    QUICKJS,
    QUICKJS_LICENCE,
    ROOT,
    SYSTEM,
    fetch,
    folder_of_tools,
)

# Their wheels have no licence text.
_PARTS_OF_QT = {'pyside6', 'pyside6-essentials', 'pyside6-addons', 'pyside6-webengine', 'pyside6-pdf', 'shiboken6'}

_INTRODUCTION = """\
Moodle-DL is free software under the GNU General Public License, version 3 (Moodle-DL.txt).
Source code: https://github.com/C0D3D3V/Moodle-DL

This package contains the parts listed below. Each folder has the licence of its part.
"""
_ABOUT_QT = """\
Qt {version} and PySide6 {version} are used under the GNU Lesser General Public License, version 3 (LGPL-3.0.txt). It
builds on the GNU General Public License, version 3 (Moodle-DL.txt in the folder above).
The libraries are separate files of this package and can be replaced.

Source code of exactly this version: https://download.qt.io/official_releases/QtForPython/pyside6/
and https://download.qt.io/official_releases/qt/{minor_version}/{version}/

The built-in browser is QtWebEngine, which contains Chromium and further parts. Their licences and copyright notices:
https://doc.qt.io/qt-6/qtwebengine-licensing.html
Further parts of Qt: https://doc.qt.io/qt-6/licenses-used-in-qt.html
"""


def collect_licences(folder: Path, modules: Iterable[str], system_libraries: Iterable[Path]) -> None:
    """
    @param modules: The Python modules of the package
    @param system_libraries: Its libraries that come from the computer that builds it
    """
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    shutil.copy2(ROOT / 'LICENSE', folder / 'Moodle-DL.txt')
    parts = [
        *_licences_of_python_packages(folder, _distributions(modules)),
        _licence_of_python(folder),
        _licence_of_qt(folder),
        *_licences_of_tools(folder),
    ]
    if SYSTEM == 'linux':
        _copy(fetch(APPIMAGE_RUNTIME_LICENCE), folder / 'AppImage runtime')
        parts.append(f'AppImage runtime (MIT and others): {APPIMAGE_RUNTIME.url}')
        parts += _licences_of_system_libraries(folder, system_libraries)
    lines = '\n'.join(f'- {part}' for part in sorted(parts, key=str.lower))
    (folder / 'README.txt').write_text(f'{_INTRODUCTION}\n{lines}\n', encoding='utf-8')


def _distributions(modules: Iterable[str]) -> list[importlib.metadata.Distribution]:
    distributions_of = importlib.metadata.packages_distributions()
    # Its start program is in the package, but no module.
    names = {'pyinstaller'}
    for module in {name.partition('.')[0] for name in modules}:
        names.update(distributions_of.get(module, []))
    return [importlib.metadata.distribution(name) for name in names]


def _licences_of_python_packages(folder: Path, distributions: list[importlib.metadata.Distribution]) -> Iterable[str]:
    for distribution in distributions:
        name = distribution.metadata['Name']
        if name.lower().replace('_', '-') in _PARTS_OF_QT | {'moodle-dl'}:
            continue
        texts = [
            file
            for file in distribution.files or []
            if '.dist-info' in file.parts[0] and file.name.upper().startswith(('LICEN', 'COPYING', 'NOTICE', 'AUTHORS'))
        ]
        if not texts:
            raise ValueError(f'{name} has no licence text')
        for text in texts:
            _copy(
                Path(distribution.locate_file(text)), folder / name, '-'.join(text.parts[1:]).replace('licenses-', '')
            )
        licence = distribution.metadata['License-Expression'] or distribution.metadata['License'] or ''
        short_licence = f' ({licence})' if 0 < len(licence) < 60 else ''
        yield f'{name} {distribution.version}{short_licence}: https://pypi.org/project/{name}/{distribution.version}/'


def _licence_of_python(folder: Path) -> str:
    version = '.'.join(map(str, sys.version_info[:2]))
    base = Path(sys.base_prefix)
    places = [base / 'LICENSE.txt', base / 'lib' / f'python{version}' / 'LICENSE.txt']
    _copy(next(place for place in places if place.exists()), folder / 'Python')
    return f'Python {sys.version.split()[0]} (PSF-2.0 and others): https://github.com/astral-sh/python-build-standalone'


def _licence_of_qt(folder: Path) -> str:
    version = importlib.metadata.version('PySide6')
    _copy(folder_of_tools() / 'COPYING.LGPLv3', folder / 'Qt', 'LGPL-3.0.txt')
    about = _ABOUT_QT.format(version=version, minor_version=version.rpartition('.')[0])
    (folder / 'Qt' / 'README.txt').write_text(about, encoding='utf-8')
    return f'Qt and PySide6 {version} (LGPL-3.0 and others): see Qt/README.txt'


def _licences_of_tools(folder: Path) -> Iterable[str]:
    for name in ('COPYING.LGPLv2.1', 'LICENSE.md', 'how-it-was-built.txt'):
        _copy(folder_of_tools() / name, folder / 'ffmpeg')
    yield f'ffmpeg and ffprobe (LGPL-2.1 or later): {FFMPEG.url}'
    _copy(fetch(QUICKJS_LICENCE), folder / 'quickjs-ng')
    yield f'quickjs-ng (MIT): {QUICKJS[SYSTEM].url}'


def _licences_of_system_libraries(folder: Path, libraries: Iterable[Path]) -> Iterable[str]:
    packages = set()
    for library in libraries:
        # dpkg knows /lib/x.so and /usr/lib/x.so as two names of one file.
        names = {str(library), str(library.resolve()), str(library.resolve()).removeprefix('/usr')}
        answer = subprocess.run(['dpkg', '-S', *names], capture_output=True, text=True).stdout
        if not answer:
            raise ValueError(f'{library} belongs to no package of the system')
        packages.add(answer.partition(':')[0])
    for package in packages:
        _copy(Path('/usr/share/doc') / package / 'copyright', folder / 'Ubuntu' / package)
        version = subprocess.run(
            ['dpkg-query', '-W', '-f', '${Version}\n', package], capture_output=True, text=True, check=True
        ).stdout.split()[0]
        yield f'{package} {version}: https://launchpad.net/ubuntu/+source, licence in Ubuntu/{package}'


def _copy(file: Path, folder: Path, name: str | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(file, folder / (name or file.name))
