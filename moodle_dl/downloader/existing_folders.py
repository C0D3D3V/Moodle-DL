"""Finds the folders of an archive whose long names an older version cut a little later than PathTools does."""

import os
import sys
from collections.abc import Iterable
from functools import partial
from pathlib import Path

from moodle_dl.file_naming import FileNaming, is_longer_cut_of
from moodle_dl.utils import PathTools as PT


def reuse_folders_cut_longer(
    storage_path: str, path: str, naming: FileNaming, names_cleaned_twice: Iterable[str] = ()
) -> str:
    """
    @param path: A folder below storage_path. It does not need to exist.
    @param names_cleaned_twice: Names that went through to_valid_name once before they became part of the path.
    @return: The path, with each cut folder name replaced by the longer cut name of an existing folder.
    """
    # On macOS and with restricted names, all archives have the same cut
    if sys.platform == 'darwin' or naming.restricted:
        return path
    try:
        names = Path(path).relative_to(storage_path).parts
    except ValueError:
        return path

    # Cleaning a cut name again removes its ellipsis, so the path does not show anymore that it was cut
    cut_names_without_ellipsis = {
        naming.to_valid_name(name, is_file=False) for name in names_cleaned_twice if name.endswith(PT.ELLIPSIS)
    }
    result = Path(storage_path)
    for name in names:
        if name.endswith(PT.ELLIPSIS):
            is_match = is_longer_cut_of
        elif name in cut_names_without_ellipsis:
            is_match = partial(_starts_with_cut_name, naming)
        else:
            is_match = None
        folder_name = name
        if is_match is not None and not os.path.exists(result / name):
            matches = [folder for folder in _folder_names(result) if is_match(folder, name)]
            # With several matches, nothing tells which folder belongs to the name
            if len(matches) == 1:
                folder_name = matches[0]
        result = result / folder_name
    return str(result)


def _folder_names(parent: Path) -> list[str]:
    "@return: The folders in parent, or nothing if parent can not be read."
    try:
        with os.scandir(parent) as entries:
            return [entry.name for entry in entries if entry.is_dir()]
    except OSError:
        return []


def _starts_with_cut_name(naming: FileNaming, folder_name: str, name: str) -> bool:
    kept_length = PT.MAX_NAME_LENGTH - PT.length_in_file_system(PT.ELLIPSIS)
    return (
        PT.length_in_file_system(folder_name) > kept_length
        and naming.to_valid_name(PT.cut_to_length(folder_name, kept_length), is_file=False) == name
    )
