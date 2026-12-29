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
QUICKJS_LICENCE = Source(
    'https://raw.githubusercontent.com/quickjs-ng/quickjs/v0.19.0/LICENSE',
    '96f73f9d2a16c21a36b418f06073be26e7d6d5e7c1bc99756b21a4f2c74ef171',
)
APPIMAGE_RUNTIME = Source(
    'https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64',
    '2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d',
)
APPIMAGE_RUNTIME_LICENCE = Source(
    'https://raw.githubusercontent.com/AppImage/type2-runtime/20251108/LICENSE',
    'aa154fc9070614bbe7921f89db11efd1dba7a1f3a41685958110e2230f9c0ca1',
)


def folder_of_tools(system: str = SYSTEM) -> Path:
    "Where ffmpeg, ffprobe and qjs wait for the package."
    return BUILD_FOLDER / 'tools' / system


def fetch(source: Source) -> Path:
    "@return: The file with the right checksum. It is downloaded only once."
    file = BUILD_FOLDER / 'downloads' / source.sha256[:12] / source.url.rsplit('/', 1)[1]
    if not file.exists():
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
