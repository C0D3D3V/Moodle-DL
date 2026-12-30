"""
Build the small ffmpeg and ffprobe of the packages (LGPL). They join and repair recordings, but convert nothing.

    python packaging/build_ffmpeg.py linux windows    # in packaging/linux/ffmpeg.Dockerfile
    python packaging/build_ffmpeg.py macos            # on a Mac
"""

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from sources import FFMPEG, fetch, folder_of_tools

OPTIONS = [
    '--disable-everything',
    '--disable-autodetect',
    '--disable-network',
    '--disable-doc',
    '--disable-debug',
    '--disable-ffplay',
    '--disable-avdevice',
    '--disable-swscale',
    '--disable-x86asm',
    '--enable-small',
    '--enable-demuxers',
    '--enable-muxers',
    '--enable-parsers',
    '--enable-bsfs',
    '--enable-protocol=file,pipe,concat,crypto',
    # yt-dlp repairs an HLS recording only if ffmpeg can read the sound and the picture.
    '--enable-decoder=aac,aac_latm,h264,hevc,mp3,ac3,eac3,opus,vorbis,vp8,vp9,flac,webvtt,movtext,subrip,srt,ass',
    '--enable-encoder=webvtt,movtext,subrip,srt,ass',
]
OPTIONS_OF_SYSTEM = {
    'linux': [],
    'windows': [
        '--arch=x86_64',
        '--target-os=mingw32',
        '--cross-prefix=x86_64-w64-mingw32-',
        '--extra-ldflags=-static',
    ],
    'macos': ['--extra-cflags=-mmacosx-version-min=14.0', '--extra-ldflags=-mmacosx-version-min=14.0'],
}
LICENCES = ('COPYING.LGPLv2.1', 'COPYING.LGPLv3', 'LICENSE.md')


def build(system: str) -> None:
    target = folder_of_tools(system)
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        with tarfile.open(fetch(FFMPEG)) as archive:
            archive.extractall(folder, filter='data')
        (source,) = Path(folder).iterdir()
        options = [*OPTIONS, *OPTIONS_OF_SYSTEM[system]]
        with (source / 'build.log').open('w+') as log:
            try:
                for command in (['./configure', *options], ['make', f'-j{os.cpu_count()}']):
                    subprocess.run(command, cwd=source, check=True, stdout=log, stderr=subprocess.STDOUT)
            except subprocess.CalledProcessError:
                log.seek(0)
                print(''.join(log.readlines()[-60:]))
                raise
            log.seek(0)
            if unknown := [line for line in log if 'did not match anything' in line]:
                raise ValueError(f'Options that configure does not know: {unknown}')
        if '#define CONFIG_GPL 0' not in (source / 'config.h').read_text():
            raise ValueError('This ffmpeg would not be LGPL')
        suffix = '.exe' if system == 'windows' else ''
        for name in (f'ffmpeg{suffix}', f'ffprobe{suffix}'):
            shutil.copy2(source / name, target / name)
            print(f'{system}: {name}, {(target / name).stat().st_size / 1e6:.1f} MB', flush=True)
        for name in LICENCES:
            shutil.copy2(source / name, target / name)
        (target / 'how-it-was-built.txt').write_text(f'{FFMPEG.url}\n./configure {" ".join(options)}\n')


if __name__ == '__main__':
    for system in sys.argv[1:]:
        build(system)
