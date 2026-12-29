"""The foreign files that go into the packages, each with its version and checksum."""

import hashlib
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_FOLDER = ROOT / 'build' / 'packages'
FINISHED_FOLDER = ROOT / 'dist'
LICENCES_OF_QT = Path(__file__).resolve().parent / 'licences_of_qt.txt.xz'
SYSTEM = {'win32': 'windows', 'darwin': 'macos'}.get(sys.platform, 'linux')

_QUICKJS = 'https://github.com/quickjs-ng/quickjs/releases/download/v0.19.0'
_TRIES = 4


@dataclass(frozen=True)
class Source:
    url: str
    sha256: str


# The signature of the release key of ffmpeg.org (FCF986EA15E6E293A5644F10B4322F04D67658D8) fits this checksum.
FFMPEG = Source(
    'https://ffmpeg.org/releases/ffmpeg-9.0.3.tar.xz',
    'ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da',
)
QUICKJS = {
    'linux': Source(f'{_QUICKJS}/qjs-linux-x86_64', 'a3ccc5e977de30b9441a9100fa07479f2e307330d9df6cd62dec0ea7e14393cb'),
    'windows': Source(
        f'{_QUICKJS}/qjs-windows-x86_64.exe', 'b1315b129faab4fd7fa466946289f33446917476e86cbb5ad523124318e6628c'
    ),
    'macos': Source(f'{_QUICKJS}/qjs-darwin-arm64', '7d5cb645b74e3c3f69b5b3b1c0467851d8d6e597c6edff12f60492a5af09e662'),
}
APPIMAGE_RUNTIME = Source(
    'https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64',
    '2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d',
)


@dataclass(frozen=True)
class Part:
    "Foreign code inside of a finished file, which nothing in that file names"

    name: str
    licence: str
    source_code: str
    text: Source
    systems: tuple[str, ...] = ('linux', 'windows', 'macos')


# The licence of the runtime names them, and its scripts/ folder and its strings tell the versions.
PARTS_OF_THE_APPIMAGE_RUNTIME = (
    Part(
        'AppImage runtime 20251108',
        'MIT',
        'https://github.com/AppImage/type2-runtime/tree/20251108',
        Source(
            'https://raw.githubusercontent.com/AppImage/type2-runtime/20251108/LICENSE',
            'aa154fc9070614bbe7921f89db11efd1dba7a1f3a41685958110e2230f9c0ca1',
        ),
    ),
    Part(
        'libfuse 3.15.0',
        'LGPL-2.1',
        'https://github.com/libfuse/libfuse/releases/download/fuse-3.15.0/fuse-3.15.0.tar.xz',
        Source(
            'https://raw.githubusercontent.com/libfuse/libfuse/fuse-3.15.0/LGPL2.txt',
            'dc626520dcd53a22f727af3ee42c770e56c97a64fe3adb063799d8ab032fe551',
        ),
    ),
    Part(
        'squashfuse 0.5.2',
        'BSD-2-Clause',
        'https://github.com/vasi/squashfuse/archive/0.5.2.tar.gz',
        Source(
            'https://raw.githubusercontent.com/vasi/squashfuse/0.5.2/LICENSE',
            '9e909cc8a8ba27b1a649c964cf9eda37de911f3138c2b64e6d2f01703904ac13',
        ),
    ),
    Part(
        'musl 1.2.5',
        'MIT and others',
        'https://musl.libc.org/releases/musl-1.2.5.tar.gz',
        Source(
            'https://raw.githubusercontent.com/kraj/musl/v1.2.5/COPYRIGHT',
            'f9bc4423732350eb0b3f7ed7e91d530298476f8fec0c6c427a1c04ade22655af',
        ),
    ),
    Part(
        'zstd 1.5.6',
        'BSD-3-Clause',
        'https://github.com/facebook/zstd/releases/tag/v1.5.6',
        Source(
            'https://raw.githubusercontent.com/facebook/zstd/v1.5.6/LICENSE',
            '7055266497633c9025b777c78eb7235af13922117480ed5c674677adc381c9d8',
        ),
    ),
    Part(
        'zlib 1.3.1',
        'Zlib',
        'https://github.com/madler/zlib/releases/tag/v1.3.1',
        Source(
            'https://raw.githubusercontent.com/madler/zlib/v1.3.1/LICENSE',
            '845efc77857d485d91fb3e0b884aaa929368c717ae8186b66fe1ed2495753243',
        ),
    ),
    Part(
        'mimalloc 2.1.7',
        'MIT',
        'https://github.com/microsoft/mimalloc/tree/v2.1.7',
        Source(
            'https://raw.githubusercontent.com/microsoft/mimalloc/v2.1.7/LICENSE',
            '19c99805e7a44a34b297a75d1edea9985e300066dfc024d5c99d4236d4573b5d',
        ),
    ),
)
# What a program for Windows gets from the compiler, if its libraries are inside
PARTS_OF_MINGW = (
    Part(
        'mingw-w64 runtime',
        'ZPL-2.1 and others',
        'https://github.com/mingw-w64/mingw-w64',
        Source(
            'https://raw.githubusercontent.com/mingw-w64/mingw-w64/v13.0.0/COPYING.MinGW-w64-runtime/COPYING.MinGW-w64-runtime.txt',
            'e9b2dc02451ea29092a1f25fa0f3c07207ed421f1807dffb0c4e6dce69dee7bd',
        ),
        ('windows',),
    ),
    Part(
        'winpthreads',
        'MIT and BSD-3-Clause',
        'https://github.com/mingw-w64/mingw-w64/tree/master/mingw-w64-libraries/winpthreads',
        Source(
            'https://raw.githubusercontent.com/mingw-w64/mingw-w64/v13.0.0/mingw-w64-libraries/winpthreads/COPYING',
            '63263614cdd29f2f93cba85e992f041b31f9fc7b4033692f31269489a8a1b177',
        ),
        ('windows',),
    ),
    Part(
        'libgcc',
        'GPL-3.0 with the GCC Runtime Library Exception',
        'https://gcc.gnu.org/git/gcc.git',
        Source(
            'https://raw.githubusercontent.com/gcc-mirror/gcc/releases/gcc-14.2.0/COPYING.RUNTIME',
            '9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74',
        ),
        ('windows',),
    ),
)
PARTS_OF_QUICKJS = (
    Part(
        'quickjs-ng 0.19.0',
        'MIT',
        'https://github.com/quickjs-ng/quickjs/tree/v0.19.0',
        Source(
            'https://raw.githubusercontent.com/quickjs-ng/quickjs/v0.19.0/LICENSE',
            '96f73f9d2a16c21a36b418f06073be26e7d6d5e7c1bc99756b21a4f2c74ef171',
        ),
    ),
    Part(
        'mimalloc 3',
        'MIT',
        'https://github.com/microsoft/mimalloc',
        Source(
            'https://raw.githubusercontent.com/microsoft/mimalloc/v3.1.5/LICENSE',
            '82ade5d7d9b029044b5fbbc326207fc47c2d44ee4dd71e8a559c36d728217de9',
        ),
    ),
    Part(
        'musl 1.2.6',
        'MIT and others',
        'https://musl.libc.org/releases/musl-1.2.6.tar.gz',
        Source(
            'https://raw.githubusercontent.com/kraj/musl/v1.2.6/COPYRIGHT',
            'b870108ec5e7790e9f9919064f1b9421d62d5f9b0e6c230c6adf7ea2da62e97b',
        ),
        ('linux',),
    ),
    *PARTS_OF_MINGW,
)

# The release that uv installs, as the file BUILD of the Python names it. The parts and their versions come from
# pythonbuild/downloads.json and cpython-unix/targets.yml of that release.
RELEASE_OF_PYTHON = '20261215'


def _part_of_python(
    name: str, licence: str, source_code: str, file: str, sha256: str, systems: tuple[str, ...] = Part.systems
) -> Part:
    folder = f'https://raw.githubusercontent.com/astral-sh/python-build-standalone/{RELEASE_OF_PYTHON}'
    return Part(name, licence, source_code, Source(f'{folder}/LICENSE.{file}.txt', sha256), systems)


PARTS_OF_PYTHON = (
    _part_of_python(
        'Python 3.13.18',
        'PSF-2.0 and others',
        'https://www.python.org/ftp/python/3.13.18/Python-3.13.18.tar.xz',
        'cpython',
        '86e61415828a8b5b06ec8d024e6f086ce155a8b85fd0c419c0ba4dc004e74fdd',
    ),
    _part_of_python(
        'Berkeley DB 6.0.19',
        'Sleepycat',
        'https://ftp.osuosl.org/pub/blfs/conglomeration/db/db-6.0.19.tar.gz',
        'bdb',
        '3bdff06e69991c94664f2ef5c5f8096f60b7dbec071756ea6cc26b445e06ec5b',
        ('linux',),
    ),
    _part_of_python(
        'bzip2 1.0.8',
        'bzip2-1.0.6',
        'https://astral-sh.github.io/mirror/files/bzip2-1.0.8.tar.gz',
        'bzip2',
        '1f38bbc7caacafd65169276d759c0d88c991b753b643ce35d0e45ea1971dd441',
    ),
    _part_of_python(
        'expat 2.11.0',
        'MIT',
        'https://github.com/libexpat/libexpat/releases/download/R_2_11_0/expat-2.11.0.tar.xz',
        'expat',
        '122f2c27000472a201d337b9b31f7eb2b52d091b02857061a8880371612d9534',
    ),
    _part_of_python(
        'libedit 20260512-3.1',
        'BSD-3-Clause',
        'https://thrysoee.dk/editline/libedit-20260512-3.1.tar.gz',
        'libedit',
        '29cea33c32bbc9785142386377915612a2fa786482c46843383384aded2e09b1',
        ('linux',),
    ),
    _part_of_python(
        'libffi 3.8.3',
        'MIT',
        'https://github.com/libffi/libffi/releases/download/v3.8.3/libffi-3.8.3.tar.gz',
        'libffi',
        'deaf3a42effb551a5b140fa9afefed183a27f1341c6d1bf430d106a5e6931fc0',
    ),
    _part_of_python(
        'libuuid 1.0.3',
        'BSD-3-Clause',
        'https://sourceforge.net/projects/libuuid/files/libuuid-1.0.3.tar.gz',
        'libuuid',
        '122ee1f7e258f2c3c0e538a75c037684f420454bf3850ddc74ce750bbf5fe86b',
        ('linux', 'macos'),
    ),
    _part_of_python(
        'mpdecimal 4.0.0',
        'BSD-2-Clause',
        'https://astral-sh.github.io/mirror/files/mpdecimal-4.0.0.tar.gz',
        'mpdecimal',
        '669512af7219f58be03a398766d7c9da11a3b3df9d3f05cb74c5ceca25c8da3b',
    ),
    _part_of_python(
        'ncurses 6.5',
        'X11',
        'https://astral-sh.github.io/mirror/files/ncurses-6.5.tar.gz',
        'ncurses',
        '87a4c4442337b8968ef956031c406b74f9cb7149b7ba87311bdaba534816201c',
        ('linux',),
    ),
    _part_of_python(
        'OpenSSL 3.5.10',
        'Apache-2.0',
        'https://github.com/openssl/openssl/releases/download/openssl-3.5.10/openssl-3.5.10.tar.gz',
        'openssl-3',
        '7d5450cb2d142651b8afa315b5f238efc805dad827d91ba367d8516bc9d49e7a',
    ),
    _part_of_python(
        'SQLite 3.55.0',
        'public domain',
        'https://www.sqlite.org/2026/sqlite-autoconf-3550000.tar.gz',
        'sqlite',
        '38bef3d28b24f145ea293bd3b6eb4b20396982abc8303128fb493986ea5bc719',
    ),
    _part_of_python(
        'xz 5.8.5',
        '0BSD',
        'https://github.com/tukaani-project/xz/releases/download/v5.8.5/xz-5.8.5.tar.gz',
        'liblzma',
        '9a4062de0a2c388a98cf35a35d348b62fa97c838a71c3c28ee1a2d7d0a565b02',
    ),
    _part_of_python(
        'zlib 1.4',
        'Zlib',
        'https://github.com/madler/zlib/releases/download/v1.4/zlib-1.4.tar.gz',
        'zlib',
        'e32ff4e00d9d94930537635291da39e7e612703334bf6fde8c7f1686fe8a45a2',
        ('linux', 'windows'),
    ),
)
_LIBFFI = next(part for part in PARTS_OF_PYTHON if part.name.startswith('libffi'))
_ZLIB = next(part for part in PARTS_OF_PYTHON if part.name.startswith('zlib'))
# Their own licence text does not speak of the library inside. Its version stands in the source code of the package.
PARTS_OF_PYTHON_PACKAGES = {
    'cffi': (Part('libffi', 'MIT', 'https://github.com/libffi/libffi', _LIBFFI.text),),
    'pycares': (
        Part(
            'c-ares',
            'MIT',
            'https://github.com/c-ares/c-ares',
            Source(
                'https://raw.githubusercontent.com/c-ares/c-ares/v1.34.5/LICENSE.md',
                '460f5e768fda3752ca2169a95df062578a10fb126bfd65f3b9b1a1bed2f84807',
            ),
        ),
    ),
    'pyinstaller': (Part('zlib', 'Zlib', 'https://github.com/madler/zlib', _ZLIB.text),),
}


def folder_of_tools(system: str = SYSTEM) -> Path:
    "Where ffmpeg, ffprobe and qjs wait for the package."
    return BUILD_FOLDER / 'tools' / system


def fetch(source: Source) -> Path:
    "@return: The file with the right checksum. It is downloaded only once."
    file = BUILD_FOLDER / 'downloads' / source.sha256[:12] / source.url.rsplit('/', 1)[1]
    if file.exists() and hashlib.sha256(file.read_bytes()).hexdigest() == source.sha256:
        return file
    content = _download(source.url)
    found = hashlib.sha256(content).hexdigest()
    if found != source.sha256:
        raise ValueError(f'{source.url} has the checksum {found}, not {source.sha256}')
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content)
    return file


def _download(url: str) -> bytes:
    for number in range(1, _TRIES + 1):
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                return response.read()
        except OSError as error:
            if number == _TRIES:
                raise
            print(f'{url}: {error}. Trying again', flush=True)
            time.sleep(5 * number)
    raise AssertionError
