"""Collects the licence texts of everything that lies in a package. Stops the build if a part has none."""

import importlib.metadata
import lzma
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from sources import (
    BUILD_FOLDER,
    FFMPEG,
    LICENCES_OF_QT,
    PARTS_OF_MINGW,
    PARTS_OF_PYTHON,
    PARTS_OF_PYTHON_PACKAGES,
    PARTS_OF_QUICKJS,
    PARTS_OF_THE_APPIMAGE_RUNTIME,
    RELEASE_OF_PYTHON,
    ROOT,
    SYSTEM,
    Part,
    fetch,
    folder_of_tools,
)

from moodle_dl.version import __version__

# Their wheels have no licence text.
_PACKAGES_OF_QT = {'pyside6', 'pyside6-essentials', 'pyside6-addons', 'pyside6-webengine', 'pyside6-pdf', 'shiboken6'}
_LIBRARIES_OF_PYTHON = re.compile(
    r'(libpython3|python3|libcrypto-3|libssl-3|libffi-|sqlite3|libncursesw|libpanelw)[\w.-]*'
)
_RUNTIME_OF_MICROSOFT = re.compile(r'(vcruntime|msvcp|concrt|vccorlib|vcomp|vcamp)140\w*\.dll', re.IGNORECASE)
_TEXTS_OF_DEBIAN = Path('/usr/share/common-licenses')

_INTRODUCTION = """\
Moodle-DL {version} is free software under the GNU General Public License, version 3 (Moodle-DL.txt).
Source code of exactly this program: https://github.com/C0D3D3V/Moodle-DL/tree/{commit}

This package contains the parts listed below. Each has its licence texts in the folder with its name, or in that of the
part it is inside of. The address leads to its source code.
"""
_ABOUT_QT = """\
Qt {version} and PySide6 {version} are used under the GNU Lesser General Public License, version 3 (LGPL-3.0.txt). It
builds on the GNU General Public License, version 3 (Moodle-DL.txt in the folder above).
The libraries are separate files of this package and can be replaced.

Source code of exactly this version: https://download.qt.io/official_releases/QtForPython/pyside6/
and https://download.qt.io/official_releases/qt/{minor_version}/{version}/

Qt and its built-in browser, which is made from Chromium, contain code of others. third-party.txt has its licences and
copyright notices, also those of parts of Qt that are not in this package.
"""


def collect_licences(folder: Path, files: Iterable[Path]) -> None:
    "@param files: What goes into the package, where it lies on the computer that builds it"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    shutil.copy2(ROOT / 'LICENSE', folder / 'Moodle-DL.txt')
    owners = _find_owners(files)
    parts = [
        *_licences_of_python_packages(folder, owners.python_packages),
        *_licences_of_python(folder),
        _licence_of_qt(folder),
        *_licences_of_tools(folder),
        *_licences_of_system_packages(folder, owners.system_packages),
    ]
    if SYSTEM == 'linux':
        parts += _copy_parts(PARTS_OF_THE_APPIMAGE_RUNTIME, folder / 'AppImage runtime')
    if owners.has_runtime_of_microsoft:
        parts.append(
            'Microsoft Visual C++ Runtime (Microsoft allows to pass on these files, they have no source code):'
            ' https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files'
        )
    lines = '\n'.join(f'- {part}' for part in sorted(parts, key=str.lower))
    introduction = _INTRODUCTION.format(version=__version__, commit=_commit())
    (folder / 'README.txt').write_text(f'{introduction}\n{lines}\n', encoding='utf-8')


def _commit() -> str:
    # The container that builds the AppImage has no git.
    given = os.environ.get('MOODLE_DL_COMMIT')
    return given or subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()


@dataclass
class _Owners:
    "Whose files are in the package"

    python_packages: dict[str, importlib.metadata.Distribution] = field(default_factory=dict)
    system_packages: set[str] = field(default_factory=set)
    has_runtime_of_microsoft: bool = False


def _find_owners(files: Iterable[Path]) -> _Owners:
    "@raise ValueError: A file belongs to nothing whose licence is collected."
    installed = {_key(distribution): distribution for distribution in importlib.metadata.distributions()}
    package_of = {
        Path(str(distribution.locate_file(file))).resolve(): key
        for key, distribution in installed.items()
        for file in distribution.files or []
    }
    folder_of_python = Path(sys.base_prefix).resolve()
    own_folders = [ROOT / 'moodle_dl', ROOT / 'packaging', BUILD_FOLDER]
    # Its start program is in the package, but not in the list of files.
    unknown = []
    owners = _Owners({'pyinstaller': installed['pyinstaller']})
    for path in files:
        file = path.resolve()
        if _RUNTIME_OF_MICROSOFT.fullmatch(file.name):
            owners.has_runtime_of_microsoft = True
        elif package := package_of.get(file):
            owners.python_packages[package] = installed[package]
            if package not in _PACKAGES_OF_QT and _is_copy_of_another_library(file):
                unknown.append(f'{path} in {package}')
        elif file.is_relative_to(folder_of_python):
            if _is_unknown_library_of_python(file):
                unknown.append(str(path))
        elif any(file.is_relative_to(folder) for folder in own_folders):
            continue
        elif SYSTEM == 'linux' and (package := _package_of_the_system(path)):
            owners.system_packages.add(package)
        else:
            unknown.append(str(path))
    if unknown:
        raise ValueError('These files belong to nothing with a known licence:\n' + '\n'.join(unknown))
    return owners


def _key(distribution: importlib.metadata.Distribution) -> str:
    return distribution.metadata['Name'].lower().replace('_', '-')


def _is_unknown_library_of_python(file: Path) -> bool:
    is_module = file.suffix == '.pyd' or file.parent.name == 'lib-dynload'
    is_library = file.suffix in ('.dll', '.dylib') or '.so' in file.suffixes
    return is_library and not is_module and not _LIBRARIES_OF_PYTHON.fullmatch(file.name)


def _is_copy_of_another_library(file: Path) -> bool:
    "The tools that repair wheels put them into such folders."
    return any(part.endswith(('.libs', '.dylibs')) for part in file.parts) or file.suffix == '.dll'


def _package_of_the_system(library: Path) -> str | None:
    # dpkg knows /lib/x.so and /usr/lib/x.so as two names of one file.
    names = {str(library), str(library.resolve()), str(library.resolve()).removeprefix('/usr')}
    answer = subprocess.run(['dpkg', '-S', *names], capture_output=True, text=True).stdout
    return answer.partition(':')[0] or None


def _licences_of_python_packages(
    folder: Path, distributions: dict[str, importlib.metadata.Distribution]
) -> Iterable[str]:
    for key, distribution in distributions.items():
        if key in _PACKAGES_OF_QT | {'moodle-dl'}:
            continue
        name = distribution.metadata['Name']
        texts = [
            file
            for file in distribution.files or []
            if '.dist-info' in file.parts[0] and file.name.upper().startswith(('LICEN', 'COPYING', 'NOTICE', 'AUTHORS'))
        ]
        if not any(text.name.upper().startswith(('LICEN', 'COPYING')) for text in texts):
            raise ValueError(f'{name} has no licence text')
        for text in texts:
            _copy(
                Path(str(distribution.locate_file(text))),
                folder / name,
                '-'.join(text.parts[1:]).replace('licenses-', ''),
            )
        licence = distribution.metadata['License-Expression'] or distribution.metadata['License'] or ''
        short_licence = f' ({licence})' if 0 < len(licence) < 60 else ''
        yield f'{name} {distribution.version}{short_licence}: https://pypi.org/project/{name}/{distribution.version}/'
        yield from _copy_parts(PARTS_OF_PYTHON_PACKAGES.get(key, ()), folder / name)


def _licences_of_python(folder: Path) -> Iterable[str]:
    file_with_release = Path(sys.base_prefix) / 'BUILD'
    release = file_with_release.read_text().strip() if file_with_release.exists() else 'none of python-build-standalone'
    version = f'Python {sys.version.split()[0]}'
    if release != RELEASE_OF_PYTHON or version not in {part.name for part in PARTS_OF_PYTHON}:
        raise ValueError(
            f'{sys.base_prefix} is {version} of the release {release}, but sources.py names the licences of the'
            f' release {RELEASE_OF_PYTHON}'
        )
    yield from _copy_parts(PARTS_OF_PYTHON, folder / 'Python')


def _licence_of_qt(folder: Path) -> str:
    version = importlib.metadata.version('PySide6')
    texts = lzma.decompress(LICENCES_OF_QT.read_bytes()).decode()
    if texts.partition('\n')[0] != f'Qt {version}':
        raise ValueError(f'{LICENCES_OF_QT.name} is not for Qt {version}. Run collect_licences_of_qt.py')
    _copy(folder_of_tools() / 'COPYING.LGPLv3', folder / 'Qt', 'LGPL-3.0.txt')
    about = _ABOUT_QT.format(version=version, minor_version=version.rpartition('.')[0])
    (folder / 'Qt' / 'README.txt').write_text(about, encoding='utf-8')
    (folder / 'Qt' / 'third-party.txt').write_text(texts, encoding='utf-8')
    return f'Qt and PySide6 {version} (LGPL-3.0 and others): see Qt/README.txt'


def _licences_of_tools(folder: Path) -> Iterable[str]:
    for name in ('COPYING.LGPLv2.1', 'LICENSE.md', 'how-it-was-built.txt'):
        _copy(folder_of_tools() / name, folder / 'ffmpeg')
    yield f'ffmpeg and ffprobe (LGPL-2.1 or later): {FFMPEG.url}'
    yield from _copy_parts(PARTS_OF_MINGW, folder / 'ffmpeg')
    yield from _copy_parts(PARTS_OF_QUICKJS, folder / 'quickjs-ng')


def _licences_of_system_packages(folder: Path, packages: set[str]) -> Iterable[str]:
    for package in packages:
        _copy(Path('/usr/share/doc') / package / 'copyright', folder / 'Ubuntu' / package)
        source, version = (
            subprocess.run(
                ['dpkg-query', '-W', '-f', '${source:Package} ${source:Version}\n', package],
                capture_output=True,
                text=True,
                check=True,
            )
            .stdout.splitlines()[0]
            .split()
        )
        yield f'{package} (see Ubuntu/{package}): https://launchpad.net/ubuntu/+source/{source}/{version}'
    if packages:
        # Many of the files above only point to them.
        shutil.copytree(_TEXTS_OF_DEBIAN, folder / 'Ubuntu' / 'common-licenses')


def _copy_parts(parts: Iterable[Part], folder: Path) -> Iterable[str]:
    for part in parts:
        if SYSTEM in part.systems:
            _copy(fetch(part.text), folder, f'{part.name}.txt')
            yield f'{part.name} ({part.licence}), inside of {folder.name}: {part.source_code}'


def _copy(file: Path, folder: Path, name: str | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(file, folder / (name or file.name))
