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

# Windows opens a device instead of a file with such a name, also if an extension follows.
_DEVICE_OF_WINDOWS = re.compile(
    r'(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9\xb9\xb2\xb3]) *(?:\.|$)', re.IGNORECASE
)
_INVALID_ON_WINDOWS = re.compile(r'[<>:"|?*]|[. ]$')
_CONTROL_SIGN = re.compile(r'[\0-\x1f\x7f]')
# File systems allow 255 units, and the file can still get the extension `.html`.
_LONGEST_NAME_OF_LINKED_FILE = 250


def _is_device_of_windows(name: str) -> bool:
    return sys.platform == 'win32' and _DEVICE_OF_WINDOWS.match(name) is not None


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
        @return: The filtered string, that can be used as a filename. It is one name and never leads to another folder.
            Empty if nothing is left of the name of a folder. The files of such a section or activity lie one level
            higher, in the folder of the course.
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
        if name.startswith('.'):
            name = re.sub(r'^[\s.]+', '', name)
        if is_file and name == '':
            name = '_'
        if _is_device_of_windows(name):
            name = f'_{name}'
        name = self.truncate(name, is_file, max_length)

        return name

    def to_valid_name_of_linked_file(self, name: str) -> str:
        """
        @param name: As another website sends it. It can be a whole path.
        @return: The last part. Only a name that the system can not store is changed.
        """
        name = os.path.basename(name)
        is_invalid = (
            _CONTROL_SIGN.search(name)
            or PT.length_in_file_system(name) > _LONGEST_NAME_OF_LINKED_FILE
            or (sys.platform == 'win32' and (_INVALID_ON_WINDOWS.search(name) or _is_device_of_windows(name)))
        )
        return self.to_valid_name(name, is_file=True) if is_invalid else name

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
        folder_name = self.to_valid_name(name, is_file=False) or ''
        # Without the prefix for long paths, Windows creates a folder without the dots at the end of its name, and then
        # finds no file in the one with them.
        return folder_name.rstrip('.') if sys.platform == 'win32' else folder_name

    def sanitize_path(self, path: str):
        """
        @param path: A path to sanitize.
        @return: A relative path where every part was sanitized using to_valid_name. It never leads to a folder above.
        """
        # With the rules of the system, so that on Windows a backslash also separates folders.
        parts = os.path.normpath(path).split(os.sep)
        return os.path.join('', *(self._to_folder_name(part) for part in parts if part not in ('.', '..')))

    def folder_of_course(self, name: str, course_id: int) -> str:
        "@return: The name of the folder. If nothing is left of that of the course, one that no other course can get."
        # Without restricted names it is the full width sign, because to_valid_name() replaces that by the ordinary one.
        number_sign = '#' if self.restricted else '\N{FULLWIDTH NUMBER SIGN}'
        return self._to_folder_name(name) or f'Course{number_sign}{course_id}'

    def _folder_of_sections(self, section_names: Iterable[str]) -> Path:
        return Path(*(self._to_folder_name(name) for name in section_names))

    def path_of_file_in_module(
        self,
        course_path: str,
        section_names: Iterable[str],
        file_module_name: str,
        file_path: str,
    ):
        """
        @param course_path: The folder of the course where the file is located.
        @param section_names: The names of the sections where the file
                              is located, the outer one first.
        @param file_module_name: The name of the module where the file
                                 is located.
        @param file_path: The additional path of a file (subdirectory).
        @return: A path where the file should be saved.
        """
        path = str(
            Path(course_path)
            / self._folder_of_sections(section_names)
            / self._to_folder_name(file_module_name)
            / self.sanitize_path(file_path).strip('/')
        )
        return path

    def path_of_file(self, course_path: str, section_names: Iterable[str], file_path: str):
        """
        @param course_path: The folder of the course where the file is located.
        @param section_names: The names of the sections where the file
                              is located, the outer one first.
        @param file_path: The additional path of a file (subdirectory).
        @return: A path where the file should be saved.
        """
        path = str(
            Path(course_path) / self._folder_of_sections(section_names) / self.sanitize_path(file_path).strip('/')
        )
        return path

    def flat_path_of_file(self, course_path: str, file_path: str):
        """
        @param course_path: The folder of the course where the file is located.
        @param file_path: The additional path of a file (subdirectory).
        @return: A path where the file should be saved.
        """
        path = str(Path(course_path) / self.sanitize_path(file_path).strip('/'))
        return path


# For names of courses that the user only reads and that become no folder: letters like umlauts stay.
NAMING_IN_LISTS = FileNaming(restricted=False)


def join_below(folder: str, path: str) -> str:
    "@return: The path below the folder, also if path leads to a folder above or is an absolute one."
    # With the dot, Windows takes a drive at the beginning for a name.
    relative_path = f'./{path.strip("/")}'
    parts = os.path.normpath(relative_path).split(os.sep)
    # Every other path stays as it is, because the database has it in this form.
    if parts[0] == os.pardir:
        relative_path = './' + '/'.join(part for part in parts if part != os.pardir)
    return str(Path(folder) / relative_path)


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
