"""Puts the PNG files of the program icon into the icon files of Windows and macOS. Both formats can hold PNG files."""

import struct
from pathlib import Path

from sources import ROOT

ICON_FOLDER = ROOT / 'moodle_dl' / 'gui' / 'app_icon'
_SIZES_FOR_WINDOWS = (16, 24, 32, 48, 64, 128, 256)
_SIZE_OF_TYPE_FOR_MACOS = {
    b'ic11': 32,
    b'ic12': 64,
    b'ic07': 128,
    b'ic13': 256,
    b'ic08': 256,
    b'ic14': 512,
    b'ic09': 512,
}


def write_icon_for_windows(file: Path) -> Path:
    pictures = [(size, _png(size)) for size in _SIZES_FOR_WINDOWS]
    header = struct.pack('<HHH', 0, 1, len(pictures))
    entries, position = b'', len(header) + 16 * len(pictures)
    for size, png in pictures:
        # 0 stands for 256.
        entries += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(png), position)
        position += len(png)
    file.write_bytes(header + entries + b''.join(png for _size, png in pictures))
    return file


def write_icon_for_macos(file: Path) -> Path:
    pictures = b''
    for icon_type, size in _SIZE_OF_TYPE_FOR_MACOS.items():
        png = _png(size)
        pictures += icon_type + struct.pack('>I', len(png) + 8) + png
    file.write_bytes(b'icns' + struct.pack('>I', len(pictures) + 8) + pictures)
    return file


def _png(size: int) -> bytes:
    return (ICON_FOLDER / f'moodle-dl-{size}.png').read_bytes()
