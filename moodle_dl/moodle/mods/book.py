import logging
from urllib.parse import quote

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.answer_fields import MalformedAnswerError
from moodle_dl.moodle.contents_list import build_contents_list, parse_contents_list
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.types import Course, File


class BookMod(MoodleMod):
    MOD_NAME = 'book'
    MOD_PLURAL_NAME = 'books'
    MOD_MIN_VERSION = 2015111600  # 3.0

    @classmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        return config.get_download_books() or (not (file.module_modname.endswith(cls.MOD_NAME) and file.deleted))

    @classmethod
    def is_switched_off(cls, config: ConfigHelper, stored_file: File) -> bool:
        return not config.get_download_books() and cls._is_from_this_activity(stored_file)

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:

        result = {}
        if not self.config.get_download_books():
            return result

        books = (
            await self.client.async_post(
                'mod_book_get_books_by_courses', self.get_data_for_mod_entries_endpoint(courses)
            )
        ).get('books', [])

        for book in books:
            course_id = book.get('course', 0)
            module_id = book.get('coursemodule', 0)
            book_name = book.get('name', 'unnamed book')

            book_files = book.get('introfiles', [])
            self.set_props_of_files(book_files, type='book_file')

            book_intro = book.get('intro', '')
            if book_intro != '':
                book_files.append(
                    {
                        'filename': 'Book intro',
                        'filepath': '/',
                        'description': book_intro,
                        'type': 'description',
                    }
                )

            book_contents = self.get_module_in_core_contents(course_id, module_id, core_contents).get('contents', [])
            # It comes first, and is missing if it could not be read. Only it lies in `/`, because each chapter has a
            # folder. A chapter has a `content` too, its title.
            has_structure = bool(book_contents) and (book_contents[0].get('filepath') or '/') == '/'
            book_files += book_contents[1:] if has_structure else book_contents

            chapter_index = self._read_chapter_index(book_contents[0]) if has_structure else None
            if chapter_index is not None:
                toc_html = '''
<!DOCTYPE html>
<html>
    <head>
        <style>
            ol {
                counter-reset: item
            }
            li {
                display: block
            }
            li:before {
                content: counters(item, ".")" ";
                counter-increment: item
            }
        </style>
    </head>
    <body>
        '''
                toc_html += chapter_index
                toc_html += '''
    </body>
</html>
                '''

                book_files.append(
                    {
                        'filename': 'Table of Contents',
                        'filepath': '/',
                        'timemodified': book.get('timemodified', 0),
                        'html': toc_html,
                        'type': 'html',
                        'no_search_for_urls': True,
                        'filesize': len(toc_html),
                    }
                )

            module = {'id': book.get('id', 0), 'name': book_name, 'files': book_files}
            if has_structure and chapter_index is None:
                logging.warning(
                    'The table of contents of the book %s in the course %s can not be read. It is left out.',
                    module_id,
                    course_id,
                )
                self.add_unread_part(module, lambda file: file.content_type == 'html')
            self.add_module(result, course_id, module_id, module)

        return result

    @staticmethod
    def _read_chapter_index(structure: dict) -> str | None:
        "@return: None if Moodle sent something else than a list of chapters"
        try:
            # Moodle sends only `subitems` for subchapters that have no visible main chapter before them.
            chapters = parse_contents_list(structure.get('content'), missing_title='untitled', missing_href='#failed')
        except MalformedAnswerError:
            return None
        return build_contents_list(chapters, quote, as_in_saved_books=True)
