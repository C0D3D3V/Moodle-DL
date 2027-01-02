"""How names on Moodle become names of files and folders."""

import html
import os
import re
import sys
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from moodle_dl.utils import PathTools as PT

# Moodle adds this only for the Moodle app, see core_course_external::get_course_contents() at v4.5.0
_NAME_FOR_THE_APP = re.compile(r'<span class="course-[a-z0-9_]+">(?P<name>.*)</span>', re.DOTALL)


@dataclass(frozen=True)
class FileNaming:
    """
    The rule of one config, see ConfigHelper.get_file_naming(). A file that is named after another rule is moved or
    downloaded again, so the rule is always passed on and has no default.
    """

    # Only some ASCII characters, the option restricted_filenames
    restricted: bool

    def to_valid_name(self, name: str, is_file: bool, max_length: int = PT.MAX_NAME_LENGTH) -> str:
        """
        Filtering invalid characters in filenames and paths.

        @param name: The string that will go through the filtering
        @param is_file: If true, it is tried to keep the extension of the file name
        @param max_length: In the units of length_in_file_system
        @return: The filtered string, that can be used as a filename.
        """

        if name is None:
            return None

        # Moodle saves the title of a section in HTML-Format,
        # so we need to unescape the string
        name = html.unescape(name)

        # Moodle and other websites often use full width characters and other weird UTF-8 codes, we normalize this
        name = unicodedata.normalize('NFKC', name)

        name = name.replace('\n', ' ')
        name = name.replace('\r', ' ')
        name = name.replace('\t', ' ')
        name = name.replace('\xad', '')
        while '  ' in name:
            name = name.replace('  ', ' ')
        name = PT.sanitize_filename(name, self.restricted)
        name = name.strip('. ')
        name = name.strip()
        name = self.truncate(name, is_file, max_length)

        return name

    def truncate(self, name: str, is_file: bool, max_length: int = PT.MAX_NAME_LENGTH) -> str:
        """
        @param is_file: If true, the extension is kept
        @param max_length: In the units of length_in_file_system
        @return: The name, shortened with an ellipsis if it is longer than max_length.
        """
        if PT.length_in_file_system(name) <= max_length:
            return name

        stem, ext = PT.get_file_stem_and_ext(name) if is_file else (name, None)
        ext_length = PT.length_in_file_system(ext or '')
        # Extensions longer than 20 are probably no extensions
        if 0 < ext_length <= 20:
            return f'{self._cut_with_ellipsis(stem, max_length - ext_length - 1)}.{ext}'
        return self._cut_with_ellipsis(name, max_length)

    def _cut_with_ellipsis(self, name: str, max_length: int) -> str:
        ellipsis = '...' if self.restricted else PT.ELLIPSIS
        kept_length = max_length - PT.length_in_file_system(ellipsis)
        if kept_length < 1:
            raise ValueError('max_length must leave room for one unit of the name, the ellipsis and the extension')
        return PT.cut_to_length(name, kept_length) + ellipsis

    def _to_folder_name(self, name: str) -> str:
        folder_name = self.to_valid_name(name, is_file=False)
        # Without the prefix for long paths, Windows creates a folder without the dots at the end of its name, and then
        # finds no file in the one with them.
        return folder_name.rstrip('.') if sys.platform == 'win32' else folder_name

    def sanitize_path(self, path: str):
        """
        @param path: A path to sanitize.
        @return: A path where every part was sanitized using to_valid_name.
        """
        drive_or_unc, _ = os.path.splitdrive(path)
        norm_path = os.path.normpath(PT.remove_start(path, drive_or_unc)).split(os.path.sep)
        if drive_or_unc:
            norm_path.pop(0)

        sanitized_path = [
            path_part if path_part in ['.', '..'] else self._to_folder_name(path_part) for path_part in norm_path
        ]

        if drive_or_unc:
            sanitized_path.insert(0, drive_or_unc + os.path.sep)
        return os.path.join(*sanitized_path)

    def _folder_of_sections(self, section_names: Iterable[str]) -> Path:
        return Path(*(self._to_folder_name(name) for name in section_names))

    def path_of_file_in_module(
        self,
        storage_path: str,
        course_fullname: str,
        section_names: Iterable[str],
        file_module_name: str,
        file_path: str,
    ):
        """
        @param storage_path: The path where all files should be stored.
        @param course_fullname: The name of the course where the file is
                                located.
        @param section_names: The names of the sections where the file
                              is located, the outer one first.
        @param file_module_name: The name of the module where the file
                                 is located.
        @param file_path: The additional path of a file (subdirectory).
        @return: A path where the file should be saved.
        """
        path = str(
            Path(storage_path)
            / self._to_folder_name(course_fullname)
            / self._folder_of_sections(section_names)
            / self._to_folder_name(file_module_name)
            / self.sanitize_path(file_path).strip('/')
        )
        return path

    def path_of_file(self, storage_path: str, course_fullname: str, section_names: Iterable[str], file_path: str):
        """
        @param storage_path: The path where all files should be stored.
        @param course_fullname: The name of the course where the file is
                                located.
        @param section_names: The names of the sections where the file
                              is located, the outer one first.
        @param file_path: The additional path of a file (subdirectory).
        @return: A path where the file should be saved.
        """
        path = str(
            Path(storage_path)
            / self._to_folder_name(course_fullname)
            / self._folder_of_sections(section_names)
            / self.sanitize_path(file_path).strip('/')
        )
        return path

    def flat_path_of_file(self, storage_path: str, course_fullname: str, file_path: str):
        """
        @param storage_path: The path where all files should be stored.
        @param course_fullname: The name of the course where the file is
                                located.
        @param file_path: The additional path of a file (subdirectory).
        @return: A path where the file should be saved.
        """
        path = str(
            Path(storage_path) / self._to_folder_name(course_fullname) / self.sanitize_path(file_path).strip('/')
        )
        return path


# For names of courses that the user only reads and that become no folder: letters like umlauts stay.
NAMING_IN_LISTS = FileNaming(restricted=False)


def clean_section_name(name: object) -> str:
    "@return: The name without the tag that Moodle puts around that of a subsection. Other tags are part of a name."
    if not isinstance(name, str):
        return ''
    tagged = _NAME_FOR_THE_APP.fullmatch(name)
    return tagged['name'] if tagged is not None else name


def is_longer_cut_of(archive_name: str, name: str) -> bool:
    """
    Archives of older versions hold names above MAX_NAME_LENGTH, cut a little later or not at all.
    Cutting such a name again gives the name that is generated today. The cut here ends in the ellipsis character,
    so this is no answer for restricted names.
    """
    return archive_name != name and NAMING_IN_LISTS.truncate(archive_name, is_file=False) == name
