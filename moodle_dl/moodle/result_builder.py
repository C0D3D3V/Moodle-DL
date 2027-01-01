import hashlib
import html
import json
import logging
import mimetypes
import re
import urllib.parse as urlparse

from moodle_dl.moodle.answer_fields import get_file_size, get_file_time
from moodle_dl.moodle.former_addresses import FormerAddresses, name_of_link
from moodle_dl.moodle.html_addresses import decode_address, find_addresses
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, build_download_url, parse_pluginfile_url
from moodle_dl.types import (
    SECTION_ID_OFF_COURSE_PAGE,
    SECTION_NAME_OFF_COURSE_PAGE,
    VIEW_LOGGING_MODS,
    Course,
    File,
    MoodleURL,
    UnreadPart,
)

_HTML_TAG = re.compile(r'</?[a-zA-Z][^<>]*>')


def _clean_section_name(name: object) -> str:
    if not isinstance(name, str):
        return ''
    unescaped = html.unescape(name)
    if _HTML_TAG.search(unescaped):
        return ' '.join(_HTML_TAG.sub('', unescaped).split())
    return name


def _parse_section_id(value: object) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _subsection_parent_ids(course_sections: list[dict]) -> dict[int, int]:
    """Maps subsection section IDs to their parent section IDs via mod_subsection customdata."""
    parents: dict[int, int] = {}
    for section in course_sections:
        if not isinstance(section, dict) or type(section.get('id')) is not int:
            continue
        parent_id = section['id']
        modules = section.get('modules', [])
        if not isinstance(modules, list):
            continue
        for module in modules:
            if not isinstance(module, dict) or module.get('modname') != 'subsection':
                continue
            customdata = module.get('customdata')
            if isinstance(customdata, str):
                try:
                    customdata = json.loads(customdata)
                except (ValueError, TypeError):
                    continue
            if not isinstance(customdata, dict):
                continue
            child_id = _parse_section_id(customdata.get('sectionid'))
            if child_id is not None and child_id != parent_id and child_id not in parents:
                parents[child_id] = parent_id
    return parents


def _resolve_section_name(section: dict, section_names: dict[int, str], parent_ids: dict[int, int]) -> str:
    section_id = section.get('id')
    name = _clean_section_name(section.get('name', ''))
    if type(section_id) is not int or section_id not in parent_ids:
        return name

    parts = [name] if name else []
    seen = {section_id}
    current = parent_ids.get(section_id)
    while current is not None and current not in seen:
        seen.add(current)
        parent_name = section_names.get(current, '')
        if parent_name:
            parts.append(parent_name)
        current = parent_ids.get(current)
    parts.reverse()
    return '_'.join(parts)


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode('utf-8')).hexdigest()


class ResultBuilder:
    """
    Combines all fetched mod files and core course files to one result based on File objects
    """

    def __init__(
        self,
        moodle_url: MoodleURL,
        version: int,
        mod_plurals: dict,
        former_addresses: FormerAddresses | None = None,
    ):
        self.former_addresses = former_addresses or FormerAddresses(moodle_url)
        self.version = version
        self.moodle_url = moodle_url
        self.mod_plurals = mod_plurals

    def get_files_in_sections(self, course_sections: list[dict], fetched_mods: dict[str, dict]) -> list[File]:
        """
        Iterates over all sections of a course to find files (or modules).
        @param course_sections: Contains the sections of the course
        @param fetched_mods: Contains the fetched mods of the course
        @return: A list of files of the course.
        """
        files = []
        parent_ids = _subsection_parent_ids(course_sections)
        section_names = {
            section['id']: _clean_section_name(section.get('name', ''))
            for section in course_sections
            if isinstance(section, dict) and type(section.get('id')) is int
        }
        for section in course_sections:
            location = {
                'section_id': section.get('id', 0),
                'section_name': _resolve_section_name(section, section_names, parent_ids),
            }
            section_modules = section.get('modules', [])
            files += self._get_files_in_modules(section_modules, fetched_mods, **location)

            section_summary = section.get('summary', '')
            if section_summary is not None and section_summary != '':
                location.update(
                    {
                        'module_id': 0,
                        'module_name': 'Section summary',
                        'module_modname': 'section_summary',
                    }
                )
                files += self._handle_description(section_summary, **location)

        files += self._get_files_not_on_main_page(fetched_mods)

        return files

    def _get_files_in_modules(self, section_modules: list, fetched_mods: dict[str, dict], **location) -> list[File]:
        """
        Iterates over all modules to find files (or content) in them.
        @param section_modules: The modules of the section.
        @param fetched_mods: Contains the fetched mods of the course
        @param location: contains
            section_id: int,
            section_name: str,
        @return: A list of files of the section.
        """
        files = []
        for module in section_modules:
            location['module_id'] = module.get('id', 0)
            location['module_name'] = module.get('name', '')
            location['module_modname'] = module.get('modname', '')

            module_url = module.get('url', '')
            module_contents = module.get('contents', [])
            module_description = module.get('description', None)

            # handle not supported modules that results in an index.html special
            if location['module_modname'] in ['moodecvideo']:
                location['module_modname'] = 'index_mod-' + location['module_modname']

            if location['module_modname'] in ['page'] and self.version < 2017051500:
                # legacy pages
                location['module_modname'] = 'index_mod-' + location['module_modname']

            if module_description is not None and location['module_modname'] not in fetched_mods:
                # Handle descriptions of Files, Labels and all mods that we do not handle in separately
                files += self._handle_description(module_description, **location)

            if location['module_modname'] in VIEW_LOGGING_MODS:
                location['module_modname'] = 'cookie_mod-' + location['module_modname']
                files += self._handle_cookie_mod(module_url, **location)

            elif location['module_modname'].startswith(('resource', 'akarifolder', 'url', 'index_mod', 'pdfannotator')):
                files += self._handle_files(module_contents, **location)

            elif location['module_modname'] in fetched_mods:
                # find mod module with same module_id
                mod = fetched_mods.get(location['module_modname'], {}).get(location['module_id'], {})
                mod['on_main_page'] = True
                mod_files = mod.get('files', [])
                files += self._handle_files(mod_files, **location)
            else:
                if location['module_modname'] not in ['label']:
                    logging.debug(
                        'Got unhandled module: name=%s mod=%s url=%s',
                        location['module_name'],
                        location['module_modname'],
                        module_url,
                    )

        return files

    def get_mod_plural_name(self, mod_name: str) -> str:
        if mod_name in self.mod_plurals:
            return self.mod_plurals[mod_name].capitalize()
        return mod_name.capitalize()

    def _get_files_not_on_main_page(self, fetched_mods: dict[str, dict]) -> list[File]:
        """
        Iterates over all mods to find files (or content) that are not listed on the main page.
        @param fetched_mods: Contains the fetched mods of the course
        @return: A list of files of mod modules not on the main page.
        """
        files = []
        for mod_name, mod_modules in fetched_mods.items():
            location = {
                'section_id': SECTION_ID_OFF_COURSE_PAGE,
                'section_name': SECTION_NAME_OFF_COURSE_PAGE.format(self.get_mod_plural_name(mod_name)),
            }

            for module_id, module in mod_modules.items():
                if 'on_main_page' in module:
                    continue
                location.update(
                    {
                        'module_id': module_id,
                        'module_name': module.get('name', ''),
                        'module_modname': mod_name,
                    }
                )

                # Handle not supported modules that results in an index.html special
                if location['module_modname'] in ['page'] and self.version < 2017051500:
                    location['module_modname'] = 'index_mod-' + location['module_modname']

                files += self._handle_files(module.get('files', []), **location)

        return files

    @staticmethod
    def filter_changing_attributes(description: str) -> str:
        """
        Tries to filter ids and stuff,
        that is knowing to change over time in descriptions.
        """
        if description is None:
            return ''

        if not isinstance(description, str):
            return description

        # The encoding of the same text can change, so only the decoded form can be compared.
        description = html.unescape(description)
        description = urlparse.unquote(description)

        # ids can change very quickly
        description = re.sub(r'id="[^"]*"', "", description)
        description = re.sub(r"id='[^']*'", "", description)

        # Embedded images from Moodle can change their timestemp (is such a theme feature)
        # We change every timestemp to -1 the default.
        description = re.sub(
            r"\/theme\/image.php\/(\w+)\/(\w+)\/\d+\/",
            r"/theme/image.php/\g<1>/\g<2>/-1/",
            description,
        )

        # some folder downloads inside a description file may have some session key inside which will always be
        # different. We remove it, to prevent always tagging this file as "modified".
        description = re.sub(r'<input type="hidden" name="sesskey" value="[0-9a-zA-Z]*" \/>', "", description)
        description = re.sub(r"<input type='hidden' name='sesskey' value='[0-9a-zA-Z]*' \/>", "", description)

        return description

    def _identify_text(self, file: File, text: str, hash_input: str | None) -> None:
        """
        Set the hash of the file, and what tells its text at each former address of the Moodle.
        @param hash_input: None for a text that is only known by its size
        """
        if hash_input is not None:
            hash_input = self.filter_changing_attributes(hash_input)
            file.hash = _hash(hash_input)
        if not self.former_addresses:
            return
        decoded_text = self.filter_changing_attributes(text)
        is_size_of_text = file.content_filesize == len(text)
        for text_before, input_before in zip(
            self.former_addresses.texts_before(decoded_text),
            self.former_addresses.texts_before(hash_input or ''),
            strict=True,
        ):
            size = file.content_filesize + (len(text_before) - len(decoded_text) if is_size_of_text else 0)
            file.texts_before_a_move.append((_hash(input_before) if hash_input is not None else None, size))

    def _find_all_urls(self, content_html: str, has_optional_text: bool, **location) -> list[File]:
        """
        Create an entry for every file of Moodle and every link in a text.

        @param location: contains
            section_id: int,
            section_name: str,
            module_id: str,
            module_name: str,
            module_modname: str,
            content_filepath: str,
        """

        # TODO: Also parse name or alt of an link to get a better name for URLs
        addresses = [address.value for address in find_addresses(content_html)]
        addresses += [decode_address(text) for text in re.findall(r'<a[^>]*>(http[^<]*)<\/a>', content_html)]

        result = []
        for address in dict.fromkeys(map(self.former_addresses.to_present_address, addresses)):
            if address == '':
                continue
            if address.startswith('/') and not address.startswith('//'):
                address = urlparse.urljoin(self.moodle_url.url_for_links, address)

            download_url = build_download_url(self.moodle_url, address)
            if download_url is not None:
                embedded_file = self._build_embedded_file(download_url, **location)
                embedded_file.has_optional_text = has_optional_text
                result.append(embedded_file)
                continue

            # The encoding of the same link can change, and yt-dlp needs the decoded form.
            url = urlparse.unquote(address)

            try:
                urlparse.urlparse(url)
            except ValueError as err:
                logging.debug('Skipped an invalid URL in %r: %s', location['module_name'], err)
                continue

            path_on_moodle = find_path_on_moodle(address, self.moodle_url)
            if path_on_moodle is not None and path_on_moodle.startswith('theme/image.php'):
                # Icons and smileys of the theme
                continue

            prefix = 'cookie_mod-description-' if path_on_moodle is not None else 'url-description-'
            link_location = {**location, 'module_modname': prefix + location['module_modname']}

            if url.startswith('data:'):
                if ',' not in url:
                    logging.debug('Skipped a data URL without data in %r', location['module_name'])
                    continue
                # Schema: data:[<mime type>][;charset=<Charset>][;base64],<Data>
                embedded_data = url.split(',', 1)[1]
                mime_type = url.split(':', 1)[1].split(',', 1)[0].split(';')[0]
                media_type = mime_type.split('/', 1)[0]
                file_extension_guess = mimetypes.guess_extension(mime_type, strict=False)
                if file_extension_guess is None:
                    file_extension_guess = f'.{media_type}'
                m = hashlib.sha1()
                if len(embedded_data) > 100000:
                    # To improve speed hash only first 100kb if file is bigger
                    m.update(embedded_data[:100000].encode(encoding='utf-8'))
                else:
                    m.update(embedded_data.encode(encoding='utf-8'))
                short_data_hash = m.hexdigest()

                fist_guess_filename = f'embedded_{media_type} ({short_data_hash}){file_extension_guess}'
            else:
                fist_guess_filename = name_of_link(url)

            result.append(
                File(
                    **link_location,
                    content_filename=fist_guess_filename,
                    content_fileurl=url,
                    content_filesize=0,
                    content_timemodified=0,
                    content_type='description-url',
                    content_isexternalfile=True,
                )
            )
        return result

    @staticmethod
    def _build_embedded_file(download_url: str, **location) -> File:
        # The prefix keeps modules like "url" apart, whose files become shortcuts.
        location['module_modname'] = f'embedded-{location["module_modname"]}'
        return File(
            **location,
            content_filename=parse_pluginfile_url(download_url).path.rpartition('/')[2],
            content_fileurl=download_url,
            content_filesize=0,
            content_timemodified=0,
            content_type=EMBEDDED_FILE_TYPE,
            content_isexternalfile=False,
        )

    def _handle_cookie_mod(self, module_url: str, **location) -> list[File]:
        """
        Create a list of files out of a cookie module
        @param module_url: The url to the cookie module.
        @param location: contains
            section_id: int,
            section_name: str,
            module_id: str,
            module_name: str,
            module_modname: str,
        """
        return [
            File(
                **location,
                content_filepath='/',
                content_filename=location['module_name'],
                content_fileurl=module_url,
                content_filesize=0,
                content_timemodified=0,
                content_type='cookie_mod',
                content_isexternalfile=True,
            )
        ]

    def _handle_files(self, module_contents: list, **location) -> list[File]:
        """
        Create a list of all files in a module
        @param module_contents: The list of content of the module
        @param location: contains
            section_id: int,
            section_name: str,
            module_id: str,
            module_name: str,
            module_modname: str,
        """
        files = []
        for content in module_contents:
            content_type = content.get('type', '')
            content_filename = content.get('filename', '')
            content_filepath = content.get('filepath', '/') or '/'
            content_fileurl = content.get('fileurl', '')
            if isinstance(content_fileurl, str):
                content_fileurl = self.former_addresses.to_present_address(content_fileurl)

            content_description = content.get('description', '')
            content_html = content.get('html', '')

            if content_fileurl == '' and location['module_modname'].startswith(('url', 'index_mod', 'cookie_mod')):
                continue

            # Add the extention condition to avoid renaming pdf files or other downloaded content from moodle pages.
            if location['module_modname'].startswith('index_mod') and content_filename.endswith('.html'):
                content_filename = location['module_name']

            new_file = File(
                **location,
                content_filepath=content_filepath,
                content_filename=content_filename,
                content_fileurl=content_fileurl,
                content_filesize=get_file_size(content),
                content_timemodified=get_file_time(content),
                content_type=content_type,
                content_isexternalfile=content.get('isexternalfile', False),
            )
            if content_type in ('description', 'html'):
                hash_input = None if content.get('no_hash', False) else content.get('hash_input', content_description)
                self._identify_text(
                    new_file, content_html if content_type == 'html' else content_description, hash_input
                )
            new_file.oldest_omitted_part = content.get('oldest_omitted_part')
            new_file.ignores_time = content.get('ignores_time', False)
            new_file.former_filenames = content.get('former_filenames', ())

            if content_type == 'description':
                new_file.text_content = content_description
                content_html = content_description
            if content_type == 'html':
                new_file.html_content = content_html

            if content_type in ['description', 'html'] and not content.get('no_search_for_urls', False):
                files += self._find_all_urls(
                    content_html,
                    has_optional_text=new_file.is_optional_description,
                    **location,
                    content_filepath=content_filepath,
                )

            files.append(new_file)
        return files

    def _handle_description(
        self,
        module_description: str,
        **location,
    ) -> list[File]:
        """
        Creates a description file
        @param module_description: The description of the module
        @param location: contains
            section_id: int,
            section_name: str,
            module_id: str,
            module_name: str,
            module_modname: str,
        @return: A list of files containing that description and URLs in that description.
        """
        files = []
        content_filepath = '/'

        if location['module_modname'].startswith(('url', 'index_mod')):
            location['module_modname'] = 'url_description'

        description = File(
            **location,
            content_filepath=content_filepath,
            content_filename=location['module_name'],
            content_fileurl='',
            content_filesize=len(module_description),
            content_timemodified=0,
            content_type='description',
            content_isexternalfile=False,
        )
        self._identify_text(description, module_description, module_description)
        description.text_content = module_description
        files.append(description)

        files += self._find_all_urls(
            module_description,
            has_optional_text=description.is_optional_description,
            **location,
            content_filepath=content_filepath,
        )

        return files

    @staticmethod
    def _get_unread_parts(fetched_mods: dict[str, dict]) -> list[UnreadPart]:
        return [
            UnreadPart(mod_name, module_id, contains, only_if_stored)
            for mod_name, modules in fetched_mods.items()
            for module_id, module in modules.items()
            for contains, only_if_stored in module.get('unread_parts', [])
        ]

    def add_files_to_courses(
        self,
        courses: list[Course],
        core_contents: dict[int, list[dict]],
        fetched_mods_files: dict[str, dict],
    ):
        """
        @param fetched_mods_files:
            Dictionary of all fetched mod modules files, indexed by mod name, then by courses, then module id
        """
        for course in courses:
            course_sections = core_contents.get(course.id, [])

            fetched_mods = {}
            for mod_name, mod_courses in fetched_mods_files.items():
                fetched_mods[mod_name] = mod_courses.get(course.id, {})

            course.files = self.get_files_in_sections(course_sections, fetched_mods)
            course.unread_parts = self._get_unread_parts(fetched_mods)
