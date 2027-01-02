"""The last check before a file gets its place: nothing is created or moved outside the download folder."""

import os
import sys
from pathlib import Path


class OutsideStorageFolderError(ValueError):
    def __init__(self, path: str, storage_path: str):
        super().__init__(f'{path!r} is not inside the download folder {storage_path!r}, so nothing was saved there')


def check_is_in_storage_folder(path: str, storage_path: str) -> None:
    """
    Compares only the names and never looks at the disk, because the folder and the folders in it can be links.

    @param path: Begins with storage_path as it stands there, also if that is a relative path
    @raise OutsideStorageFolderError: The path leads to another place.
    """
    try:
        names = Path(path).relative_to(storage_path).parts
    except ValueError:
        raise OutsideStorageFolderError(path, storage_path) from None
    if os.pardir in names or (sys.platform == 'win32' and any(map(_is_no_name_on_windows, names))):
        raise OutsideStorageFolderError(path, storage_path)


def _is_no_name_on_windows(name: str) -> bool:
    "Windows removes dots and spaces at the end, and a colon leads to a drive or to hidden data of a file."
    return ':' in name or name.strip('. ') == ''
