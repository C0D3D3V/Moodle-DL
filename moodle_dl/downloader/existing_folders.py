"""Finds the folders of an archive whose long names an older version cut a little later than PathTools does."""

import os
from pathlib import Path

from moodle_dl.utils import PathTools as PT

ELLIPSIS = '…'


def reuse_folders_cut_longer(storage_path: str, path: str) -> str:
    """
    @param path: A folder below storage_path. It does not need to exist.
    @return: The path, with each cut folder name replaced by the longer cut name of an existing folder.
    """
    result = Path(storage_path)
    for name in Path(path).relative_to(storage_path).parts:
        result = result / _existing_name_cut_longer(result, name)
    return str(result)


def _existing_name_cut_longer(parent: Path, name: str) -> str:
    kept_length = PT.MAX_NAME_LENGTH - PT.length_in_file_system(ELLIPSIS)
    # A split character and trailing spaces are dropped, so a cut name can be a little shorter
    may_be_cut = PT.length_in_file_system(name) >= kept_length - 10
    # Restricted names were always cut at the same place
    if not may_be_cut or PT.restricted_filenames or os.path.exists(parent / name):
        return name

    def start_of(folder_name: str) -> str:
        # A name that is cleaned twice loses its ellipsis, so names are compared without it
        return PT.cut_to_length(folder_name.rstrip(ELLIPSIS), kept_length).strip('. ')

    try:
        with os.scandir(parent) as entries:
            folder_names = sorted(entry.name for entry in entries if entry.is_dir())
    except OSError:
        return name
    for folder_name in folder_names:
        if PT.length_in_file_system(folder_name) > kept_length and start_of(folder_name) == start_of(name):
            return folder_name
    return name
