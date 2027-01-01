import html
import logging
import posixpath
from urllib.parse import quote, unquote

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.answer_fields import MalformedAnswerError, get_text, select_files
from moodle_dl.moodle.contents_list import ContentsEntry, build_contents_list, parse_contents_list
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.types import Course, File

INTRO_FUNCTION = 'mod_imscp_get_imscps_by_courses'
INTRO_FUNCTION_MIN_VERSION = 2015111600  # 3.0
INTRO_NAME = 'Package intro'
INTRO_FILE_TYPE = 'imscp_introfile'
# Moodle refuses this file to students, see imscp_pluginfile() in mod/imscp/lib.php at v4.5.0.
MANIFEST_PATH = 'imsmanifest.xml'


class ImscpMod(MoodleMod):
    """
    IMS content packages: a folder of web pages with a table of contents. The course page lists the files, the function
    of the activity only has the intro.
    """

    MOD_NAME = 'imscp'
    MOD_PLURAL_NAME = 'IMS content packages'
    # The files need no function of the activity.
    MOD_MIN_VERSION = 0

    @classmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        return config.get_download_ims_packages() or (not (file.module_modname.endswith(cls.MOD_NAME) and file.deleted))

    @classmethod
    def is_switched_off(cls, config: ConfigHelper, stored_file: File) -> bool:
        is_listed = config.get_download_ims_packages() and (_reads_intros(config) or not _is_from_intro(stored_file))
        return not is_listed and cls._is_from_this_activity(stored_file)

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        result = {}
        if not self.config.get_download_ims_packages():
            return result

        for course in courses:
            for module in self.find_modules(core_contents.get(course.id, [])):
                self.add_module(result, course.id, module.get('id', 0), self._build_package(module))

        if result:
            packages = {module_id: package for modules in result.values() for module_id, package in modules.items()}
            await self._add_intros(packages, [course for course in courses if course.id in result])
        return result

    async def _add_intros(self, packages: dict[int, dict], courses: list[Course]) -> None:
        "@param packages: By course module id"
        if not _reads_intros(self.config):
            for package in packages.values():
                self.add_unread_part(package, _is_from_intro)
            return

        if self.version < INTRO_FUNCTION_MIN_VERSION or self.client.lacks(INTRO_FUNCTION):
            logging.info('This Moodle only gives the intros of IMS content packages that the course page shows')
            for package in packages.values():
                self.add_unread_part(package, _is_from_intro)
                if isinstance(package['description'], str):
                    package['files'] += _build_intro(package['description'], package['name'])
            return

        try:
            entries = await self._fetch_entries_with_intros(courses)
        except RequestRejectedError as error:
            # The text on the course page differs a little. If it took the place of the intro, the intro would count as
            # changed now, and again when Moodle answers.
            for package in packages.values():
                self.add_refused_part(package, error, _is_from_intro)
            return

        for module_id, package in packages.items():
            if module_id not in entries and package['uservisible'] is False:
                # Moodle does not list a package that the student may not open anymore.
                continue
            try:
                package['files'] += _build_intro_files(entries.get(module_id), package['name'])
            except MalformedAnswerError as error:
                self.add_refused_part(package, error, _is_from_intro)

    async def _fetch_entries_with_intros(self, courses: list[Course]) -> dict[int, dict]:
        "@return: By course module id"
        answer = await self.client.async_post(INTRO_FUNCTION, self.get_data_for_mod_entries_endpoint(courses))
        entries = answer.get('imscps') if isinstance(answer, dict) else None
        if not isinstance(entries, list):
            raise MalformedAnswerError('Moodle did not answer with a list of packages.')
        return {
            entry['coursemodule']: entry
            for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get('coursemodule'), int)
        }

    @classmethod
    def _build_package(cls, module: dict) -> dict:
        name = module.get('name')
        package = {
            'id': module.get('instance', 0),
            'name': name if isinstance(name, str) else '',
            'description': module.get('description'),
            'uservisible': module.get('uservisible'),
            'files': [],
        }
        if 'contents' not in module and module.get('uservisible') is not True:
            # Moodle leaves it out if the student may not open the package.
            return package

        contents = module.get('contents')
        if not isinstance(contents, list):
            contents = [None]
        entries = [entry for entry in contents if isinstance(entry, dict)]
        listed_files = [entry for entry in entries if entry.get('type') == 'file']
        files = [entry for entry in listed_files if _has_usable_address(entry)]
        package['files'] += [file for file in files if _path_in_package(file) != MANIFEST_PATH]

        # Moodle lists the structure of each package, see imscp_export_contents() in mod/imscp/lib.php at v4.5.0.
        structure = next((entry for entry in entries if entry.get('type') == 'content'), None)
        if structure is None or len(entries) < len(contents) or len(files) < len(listed_files):
            logging.warning('Moodle sent a damaged list of the files of the package %r', package['name'])
            cls.add_unread_part(package, lambda file: not _is_from_intro(file) and file.content_type != 'html')
        if structure is None:
            cls.add_unread_part(package, _is_contents_page)
        else:
            cls._add_contents_page(package, structure)
        return package

    @classmethod
    def _add_contents_page(cls, package: dict, structure: dict) -> None:
        if structure.get('content') in ('null', 'false'):
            # The package has no readable manifest.
            return
        try:
            contents_entries = parse_contents_list(structure.get('content'))
        except MalformedAnswerError as error:
            logging.warning('The package %r is saved without its table of contents: %s', package['name'], error)
            cls.add_unread_part(package, _is_contents_page)
            return
        if not contents_entries:
            return

        address_of_path = {_path_in_package(file): file['fileurl'] for file in package['files']}
        # The addresses have the revision of the package, which changes with each upload. The paths only change if a
        # link leads to another page. The name is left out, because a new name alone moves no file.
        list_with_paths = _build_list(contents_entries, {path: path for path in address_of_path})
        package['files'].append(
            {
                'filename': 'Table of Contents',
                'filepath': '/',
                'type': 'html',
                # After the download, LocalLinks points the addresses to the local files.
                'html': _build_page(package['name'], _build_list(contents_entries, address_of_path)),
                'hash_input': list_with_paths,
                'filesize': len(list_with_paths),
                'timemodified': structure.get('timemodified'),
                'ignores_time': True,
                'no_search_for_urls': True,
            }
        )


def _reads_intros(config: ConfigHelper) -> bool:
    "Only these options need the one call for packages, so that the default config makes none."
    return config.get_download_descriptions() or config.get_download_links_in_descriptions()


def _build_intro_files(entry: dict | None, name_of_package: str) -> list[dict]:
    "@raise MalformedAnswerError: The intro is not known"
    if entry is None:
        raise MalformedAnswerError('Moodle did not list the package.')
    files = select_files(entry, 'introfiles')
    MoodleMod.set_props_of_files(files, type=INTRO_FILE_TYPE)
    return files + _build_intro(get_text(entry, 'intro'), name_of_package)


def _build_intro(text: str | None, name_of_package: str) -> list[dict]:
    if not text:
        return []
    return [
        {
            'filename': INTRO_NAME,
            # The text on the course page, which has the name of the activity
            'former_filenames': (name_of_package,),
            'filepath': '/',
            'description': text,
            'type': 'description',
        }
    ]


def _is_from_intro(file: File) -> bool:
    # A link or a picture in a text has a prefix, and the package has no other text that is searched for links.
    return file.content_type in ('description', INTRO_FILE_TYPE) or file.module_modname != ImscpMod.MOD_NAME


def _is_contents_page(file: File) -> bool:
    return file.content_type == 'html'


def _has_usable_address(file: dict) -> bool:
    has_name_and_url = all(isinstance(file.get(key), str) and file[key] for key in ('filename', 'fileurl'))
    return has_name_and_url and isinstance(file.get('filepath'), str | None)


def _path_in_package(file: dict) -> str:
    return f'{file.get("filepath") or "/"}{file["filename"]}'.lstrip('/')


def _build_list(entries: list[ContentsEntry], target_of_path: dict[str, str]) -> str:
    return build_contents_list(entries, lambda href: _find_target(href, target_of_path))


def _build_page(name: str, contents_list: str) -> str:
    # Moodle sends the name as HTML.
    title = html.escape(html.unescape(name) or 'Table of Contents')
    return f'''<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>ol {{ list-style: none }}</style>
</head>
<body>
<h1>{title}</h1>
{contents_list}
</body>
</html>
'''


def _find_target(href: str, target_of_path: dict[str, str]) -> str | None:
    "@return: None if the entry leads to nothing that the student can open"
    if href.startswith(('http://', 'https://')):
        return href
    path, _, fragment = href.partition('#')
    # A name can contain "#" and "?".
    path_without_query = path.partition('?')[0]
    # Dots after "#" or "?" are no folders, so only the path alone is normalised.
    for possible_path in (href, path, path_without_query, posixpath.normpath(path_without_query)):
        for clean_path in (possible_path, unquote(possible_path)):
            if clean_path in target_of_path:
                has_fragment = fragment and possible_path != href
                return target_of_path[clean_path] + (f'#{quote(unquote(fragment))}' if has_fragment else '')
    return None
