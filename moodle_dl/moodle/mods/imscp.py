import html
import json
import logging
from urllib.parse import quote, unquote, urldefrag

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.request_helper import RequestRejectedError, replace_lone_surrogates
from moodle_dl.types import Course, File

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
    MOD_MIN_VERSION = 2015111600  # 3.0

    @classmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        return True

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        result = {}
        for course in courses:
            for section in core_contents.get(course.id, []):
                for module in section.get('modules', []):
                    if module.get('modname') == self.MOD_NAME:
                        package = {
                            'id': module.get('instance', 0),
                            'name': module.get('name', ''),
                            'files': self._build_package_files(module.get('contents')),
                        }
                        self.add_module(result, course.id, module.get('id', 0), package)

        courses_with_packages = [course for course in courses if course.id in result]
        if courses_with_packages:
            await self._add_intros(result, courses_with_packages)
        return result

    async def _add_intros(self, packages: dict[int, dict[int, dict]], courses: list[Course]) -> None:
        try:
            answer = await self.client.async_post(
                'mod_imscp_get_imscps_by_courses', self.get_data_for_mod_entries_endpoint(courses)
            )
        except RequestRejectedError as error:
            for modules in packages.values():
                for package in modules.values():
                    self.add_refused_part(package, error, _is_from_intro)
            return

        for entry in answer.get('imscps') or []:
            package = packages.get(entry.get('course'), {}).get(entry.get('coursemodule'))
            if package is None:
                continue
            intro_files = entry.get('introfiles') or []
            self.set_props_of_files(intro_files, type=INTRO_FILE_TYPE)
            package['files'] += intro_files
            if entry.get('intro'):
                package['files'].append(
                    {
                        'filename': INTRO_NAME,
                        # The text on the course page, which has the name of the activity
                        'former_filenames': (package['name'],),
                        'filepath': '/',
                        'description': entry['intro'],
                        'filesize': len(entry['intro']),
                        'type': 'description',
                    }
                )

    @classmethod
    def _build_package_files(cls, contents: object) -> list[dict]:
        entries = [entry for entry in contents if isinstance(entry, dict)] if isinstance(contents, list) else []
        files = [
            entry
            for entry in entries
            if entry.get('type') == 'file' and entry.get('fileurl') and _path_in_package(entry) != MANIFEST_PATH
        ]
        contents_page = cls._build_contents_page(entries, files)
        return [contents_page, *files] if contents_page is not None else files

    @staticmethod
    def _build_contents_page(entries: list[dict], files: list[dict]) -> dict | None:
        "@return: None if the package has no table of contents that can be read"
        structure = next((entry for entry in entries if entry.get('type') == 'content'), {})
        try:
            items = replace_lone_surrogates(json.loads(structure.get('content') or 'null'))
            if not isinstance(items, list) or not items:
                return None
            address_of_path = {_path_in_package(file): file['fileurl'] for file in files}
            page = _build_list(items, address_of_path)
            # The addresses have the revision of the package, which changes with each save of the settings.
            page_without_addresses = _build_list(items, dict.fromkeys(address_of_path, ''))
        except (TypeError, ValueError, RecursionError) as error:
            logging.debug('The table of contents of an IMS content package can not be read: %s', error)
            return None
        return {
            'filename': 'Table of Contents',
            'filepath': '/',
            'type': 'html',
            'html': f'<!DOCTYPE html>\n<html>\n<head><meta charset="utf-8"></head>\n<body>\n{page}\n</body>\n</html>\n',
            'hash_input': page_without_addresses,
            'filesize': len(page_without_addresses),
            'timemodified': structure.get('timemodified'),
            'ignores_time': True,
            'no_search_for_urls': True,
        }


def _is_from_intro(file: File) -> bool:
    # A link or a picture in a text has a prefix, and the package has no other text that is searched for links.
    return file.content_type in ('description', INTRO_FILE_TYPE) or file.module_modname != ImscpMod.MOD_NAME


def _path_in_package(file: dict) -> str:
    return f'{file.get("filepath") or "/"}{file.get("filename") or ""}'.lstrip('/')


def _build_list(items: list, address_of_path: dict[str, str]) -> str:
    """
    @param address_of_path: The addresses on Moodle. After the download, LocalLinks points them to the local files.
    """
    lines = ['<ol>']
    for item in items:
        if not isinstance(item, dict):
            continue
        href = str(item.get('href') or '')
        title = html.escape(str(item.get('title') or href or 'untitled'))
        address = _find_address(href, address_of_path)
        lines.append(f'<li><a href="{html.escape(address)}">{title}</a>' if address is not None else f'<li>{title}')
        subitems = item.get('subitems')
        if isinstance(subitems, list) and subitems:
            lines.append(_build_list(subitems, address_of_path))
        lines.append('</li>')
    lines.append('</ol>')
    return '\n'.join(lines)


def _find_address(href: str, address_of_path: dict[str, str]) -> str | None:
    "@return: None if the entry leads to nothing that the student can open"
    if href.startswith(('http://', 'https://')):
        return href
    path, fragment = urldefrag(href)
    path_without_query = path.partition('?')[0]
    for possible_path in (path, unquote(path), path_without_query, unquote(path_without_query)):
        if possible_path in address_of_path:
            return address_of_path[possible_path] + (f'#{quote(unquote(fragment))}' if fragment else '')
    return None
