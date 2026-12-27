"""Saved pages and descriptions show the downloaded copies of their files, also offline."""

import json
import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.downloader import local_links
from moodle_dl.downloader.local_links import LocalLinks
from moodle_dl.moodle import mods
from moodle_dl.moodle.pluginfile import FILE_TYPES_OF_COPIES
from tests.conftest import changed_files, load_configured, store_link, sync
from tests.fake_moodle import TOKEN, resource_module, section

MODIFIED = 1_700_000_000


def stored_file(site, path, content, listed_name=None, filepath='/'):
    "A file as the list of files of an activity describes it."
    url = site.add_file(path, content, 'image/png').partition('?')[0]
    return {
        'filename': listed_name or unquote(path.rpartition('/')[2]),
        'filepath': filepath,
        'filesize': len(content),
        'fileurl': url,
        'timemodified': MODIFIED,
        'isexternalfile': False,
    }


def set_page(site, content, files=(), intro='', introfiles=(), timemodified=MODIFIED, section_name='Week 1', others=()):
    module = {'id': 501, 'name': 'Notes', 'modname': 'page', 'url': 'https://moodle.invalid/mod/page/view.php?id=501'}
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, 'Linear Algebra', [section(11, section_name, [module, *others])])
    page = {
        'id': 1,
        'coursemodule': 501,
        'course': 101,
        'name': 'Notes',
        'intro': intro,
        'introfiles': list(introfiles),
        'content': content,
        'contentfiles': list(files),
        'timemodified': timemodified,
    }
    site.ws['mod_page_get_pages_by_courses'] = lambda _form: json.loads(json.dumps({'pages': [page]}))


def content_url(site, name, revision=2):
    return f'{site.base_url}webservice/pluginfile.php/42/mod_page/content/{revision}/{name}'


def addresses_in(path):
    text = path.read_text(encoding='utf-8')
    if path.suffix == '.md':
        return re.findall(r'\]\(([^)]*)\)', text)
    return re.findall(r'<(?:img|a) (?:src|href)="([^"]*)"', text)


def shown_files(path):
    "The content of each file an address in the document leads to, as a browser resolves it."
    return [(path.parent / unquote(urlsplit(address).path)).read_bytes() for address in addresses_in(path)]


def notes_folder(workdir, section_name='Week 1'):
    return workdir / 'Linear Algebra' / section_name / 'Notes'


def state_of(folder):
    return {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in folder.rglob('*') if path.is_file()}


@pytest.fixture
def config_and_opts(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_descriptions=True)


def test_page_shows_its_pictures_from_the_local_copies(config_and_opts, fake_moodle, workdir):
    names = {
        'same%20%282%29.png': b'content picture',
        'images/deep.png': b'in a subfolder',
        'Gr%C3%B6%C3%9Fe%20100%25%3F%2A%23.png': b'special characters',
    }
    files = [
        stored_file(fake_moodle, f'42/mod_page/content/0/{name}', content, None, '/images/' if '/' in name else '/')
        for name, content in names.items()
    ]
    intro_file = stored_file(fake_moodle, '42/mod_page/intro/same%20%282%29.png', b'intro picture')
    content = '\r\n'.join(f'<p><img src="{content_url(fake_moodle, name)}" alt="x"></p>' for name in names)
    intro = f'<img src="{intro_file["fileurl"]}">'
    set_page(fake_moodle, content, files, intro, [intro_file])

    _, failed = sync(*config_and_opts)

    page = notes_folder(workdir) / 'Notes.html'
    assert failed == []
    assert shown_files(page) == list(names.values())
    assert shown_files(notes_folder(workdir) / 'Page intro.md') == [b'intro picture']
    assert page.read_bytes().count(b'</p>\r\n<p>') == 2
    assert int(page.stat().st_mtime) == MODIFIED
    assert TOKEN not in page.read_text(encoding='utf-8')


def test_saved_texts_keep_the_line_ends_of_moodle(config_and_opts, fake_moodle, workdir):
    content = '<p>a</p>\r\n<p>b</p>\n<p>c</p>'
    set_page(fake_moodle, content, intro='<pre>x\r\ny\nz</pre>')

    sync(*config_and_opts)

    assert (notes_folder(workdir) / 'Notes.html').read_bytes() == content.encode()
    assert b'x\r\n    y\n    z' in (notes_folder(workdir) / 'Page intro.md').read_bytes()


def test_changed_page_still_shows_pictures_that_did_not_change(config_and_opts, fake_moodle, workdir):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    set_page(fake_moodle, f'<img src="{content_url(fake_moodle, "a.png", 1)}">', [picture])
    sync(*config_and_opts)
    fake_moodle.downloads.clear()
    set_page(
        fake_moodle,
        f'<p>New text</p><img src="{content_url(fake_moodle, "a.png", 2)}">',
        [picture],
        timemodified=MODIFIED + 1,
    )

    sync(*config_and_opts)

    page = notes_folder(workdir) / 'Notes.html'
    assert 'New text' in page.read_text(encoding='utf-8')
    assert shown_files(page) == [b'picture']
    assert shown_files(notes_folder(workdir) / 'Notes_old.html') == [b'picture']
    assert fake_moodle.downloads == []


def test_second_sync_downloads_nothing_and_does_not_touch_the_page(config_and_opts, fake_moodle, workdir):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    set_page(fake_moodle, f'<img src="{content_url(fake_moodle, "a.png")}">', [picture])
    sync(*config_and_opts)
    before = state_of(workdir / 'Linear Algebra')
    fake_moodle.requests.clear()

    changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []
    assert state_of(workdir / 'Linear Algebra') == before
    assert [request for request in fake_moodle.requests if 'pluginfile' in request] == []


def test_addresses_of_files_that_were_not_downloaded_stay_as_they_are(config_and_opts, fake_moodle, workdir):
    missing = {**stored_file(fake_moodle, '42/mod_page/content/0/gone.png', b'gone'), 'filename': 'gone.png'}
    fake_moodle.files.clear()
    content = (
        f'<img src="{content_url(fake_moodle, "gone.png")}">'
        '<a href="https://example.invalid/pluginfile.php/42/mod_page/content/2/gone.png?a=1&amp;b=2">x</a>'
        '<a href="mailto:a@example.invalid">m</a><a href="#top">t</a><img src="data:image/png;base64,AAAA">'
        '<a href="http://[broken">b</a>'
    )
    set_page(fake_moodle, content, [missing])

    _, failed = sync(*config_and_opts)

    assert len(failed) == 1
    assert (notes_folder(workdir) / 'Notes.html').read_text(encoding='utf-8') == content


def test_error_message_saved_under_the_name_of_a_linked_picture_is_not_shown(fake_moodle, workdir):
    url = f'{fake_moodle.base_url}webservice/pluginfile.php/42/course/section/2/a.png'
    fake_moodle.add_course(101, 'Linear Algebra', [{**section(11, 'Week 1', []), 'summary': f'<img src="{url}">'}])
    config, opts = load_configured(workdir, fake_moodle, download_descriptions=True)
    error_message = b'{"error": "A required parameter (token) was missing", "errorcode": "missingparam"}'
    store_link(config, opts, workdir, url, 'a.png', error_message)

    sync(config, opts)

    folder = workdir / 'Linear Algebra' / 'Week 1'
    assert (folder / 'a.png').read_bytes() == error_message
    assert addresses_in(folder / 'Section summary.md') == [url]


def test_picture_that_arrives_later_is_shown_by_the_unchanged_page(config_and_opts, fake_moodle, workdir):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    served = dict(fake_moodle.files)
    fake_moodle.files.clear()
    set_page(fake_moodle, f'<img src="{content_url(fake_moodle, "a.png")}">', [picture])
    sync(*config_and_opts)
    fake_moodle.files.update(served)

    sync(*config_and_opts)

    assert shown_files(notes_folder(workdir) / 'Notes.html') == [b'picture']


def test_page_saved_by_an_older_version_is_linked_without_a_download(
    config_and_opts, fake_moodle, workdir, monkeypatch
):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    set_page(fake_moodle, f'<img src="{content_url(fake_moodle, "a.png")}">', [picture])
    with monkeypatch.context() as patch:
        patch.setattr(LocalLinks, 'update_documents', lambda _links: 0)
        sync(*config_and_opts)
    page = notes_folder(workdir) / 'Notes.html'
    assert 'pluginfile.php' in page.read_text(encoding='utf-8')

    changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []
    assert shown_files(page) == [b'picture']


def test_new_version_of_a_picture_is_shown_by_the_unchanged_page(config_and_opts, fake_moodle, workdir):
    content = f'<img src="{content_url(fake_moodle, "a.png")}">'
    set_page(fake_moodle, content, [stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'first')])
    sync(*config_and_opts)
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'second version')
    set_page(fake_moodle, content, [{**picture, 'timemodified': MODIFIED + 1}])

    sync(*config_and_opts)

    assert shown_files(notes_folder(workdir) / 'Notes.html') == [b'second version']
    assert (notes_folder(workdir) / 'a_old.png').read_bytes() == b'first'


def test_unchanged_page_follows_a_file_that_moved_to_another_section(config_and_opts, fake_moodle, workdir):
    slides_url = fake_moodle.add_file('77/mod_resource/content/3/slides.pdf', b'slides')
    slides = resource_module(502, 'Slides', slides_url, 'slides.pdf', 6, MODIFIED + 5)
    content = f'<a href="{fake_moodle.base_url}pluginfile.php/77/mod_resource/content/9/slides.pdf#page=2">Slides</a>'
    set_page(fake_moodle, content, others=[slides])
    sync(*config_and_opts)
    page = notes_folder(workdir) / 'Notes.html'
    assert addresses_in(page) == ['../slides.pdf#page=2']
    set_page(fake_moodle, content)
    fake_moodle.course_contents[101].append(section(12, 'Week 2', [slides]))

    sync(*config_and_opts)

    assert (workdir / 'Linear Algebra' / 'Week 2' / 'slides.pdf').exists()
    assert addresses_in(page) == ['../../Week%202/slides.pdf#page=2']


def test_renamed_section_shows_the_pictures_in_its_new_folder(config_and_opts, fake_moodle, workdir):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    content = f'<img src="{content_url(fake_moodle, "a.png")}">'
    set_page(fake_moodle, content, [picture])
    sync(*config_and_opts)
    set_page(fake_moodle, content, [picture], section_name='Introduction')

    sync(*config_and_opts)

    assert shown_files(notes_folder(workdir, 'Introduction') / 'Notes.html') == [b'picture']
    assert shown_files(notes_folder(workdir) / 'Notes.html') == [b'picture']


def test_book_chapter_shows_a_picture_whose_local_name_differs(fake_moodle, workdir):
    chapter = '<img src="what%3F.png"><a href="same.png">same</a>'
    chapter_url = fake_moodle.add_file('60/mod_book/chapter/5/index.html', chapter.encode(), 'text/html')
    listed = [
        stored_file(fake_moodle, '60/mod_book/chapter/5/what%3F.png', b'question', filepath='/5/'),
        stored_file(fake_moodle, '60/mod_book/chapter/5/same.png', b'same', filepath='/5/'),
    ]
    contents = [
        {'type': 'content', 'filename': 'structure', 'filepath': '/', 'content': '[]'},
        {'type': 'file', 'filename': 'index.html', 'filepath': '/5/', 'fileurl': chapter_url.partition('?')[0]},
        *({'type': 'file', **file} for file in listed),
    ]
    book = {'id': 700, 'name': 'Book', 'modname': 'book', 'contents': contents}
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [book])])
    fake_moodle.ws['mod_book_get_books_by_courses'] = lambda _form: {
        'books': [{'id': 1, 'course': 101, 'coursemodule': 700, 'name': 'Book', 'intro': ''}]
    }
    config, opts = load_configured(workdir, fake_moodle, download_books=True)

    sync(config, opts)
    sync(config, opts)

    chapter_file = workdir / 'Linear Algebra' / 'Week 1' / 'Book' / '5' / 'index.html'
    assert shown_files(chapter_file) == [b'question', b'same']
    assert addresses_in(chapter_file)[1] == 'same.png'


def test_skipped_picture_of_a_lesson_page_keeps_its_address(fake_moodle, workdir):
    def page_data(form):
        path = f'80/mod_lesson/page_contents/{form["pageid"]}/a.png'
        picture = stored_file(fake_moodle, path, b'picture')
        return {'contentfiles': [picture], 'pagecontent': f'<img src="{picture["fileurl"]}">'}

    lesson = {'id': 3, 'course': 101, 'coursemodule': 800, 'name': 'Lesson', 'intro': ''}
    pages = [{'page': {'id': page_id, 'lessonid': 3, 'timemodified': MODIFIED}} for page_id in (1, 2)]
    module = {'id': 800, 'name': 'Lesson', 'modname': 'lesson'}
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [module])])
    fake_moodle.ws['mod_lesson_get_lessons_by_courses'] = lambda _form: {'lessons': [dict(lesson)]}
    fake_moodle.ws['mod_lesson_get_user_attempt'] = lambda _form: {'answerpages': pages, 'userstats': {}}
    fake_moodle.ws['mod_lesson_get_page_data'] = page_data
    config, opts = load_configured(workdir, fake_moodle, download_lessons=True, download_all_lesson_pages=True)

    sync(config, opts)

    lesson_file = workdir / 'Linear Algebra' / 'Week 1' / 'Lesson' / 'Lesson.html'
    second_address = f'{fake_moodle.base_url}webservice/pluginfile.php/80/mod_lesson/page_contents/2/a.png'
    assert addresses_in(lesson_file) == ['a.png', second_address]


def test_long_address_in_a_description_is_not_broken_over_two_lines(config_and_opts, fake_moodle, workdir):
    name = 'a-very-long-name-with-many-hyphens-that-is-longer-than-a-line-of-text.png'
    picture = stored_file(fake_moodle, f'42/mod_page/intro/{name}', b'picture')
    missing_url = picture['fileurl'].replace('a-very', 'another')
    intro = f'<p>Some text <img src="{picture["fileurl"]}"> <a href="{missing_url}">link</a></p>'
    set_page(fake_moodle, 'x', intro=intro, introfiles=[picture])

    sync(*config_and_opts)

    assert addresses_in(notes_folder(workdir) / 'Page intro.md') == [name, missing_url]


def test_address_that_an_older_version_broke_over_two_lines_is_linked(config_and_opts, fake_moodle, workdir):
    picture = stored_file(fake_moodle, '42/mod_page/intro/a-very-long-name.png', b'picture')
    set_page(fake_moodle, 'x', intro=f'<img src="{picture["fileurl"]}">', introfiles=[picture])
    sync(*config_and_opts)
    intro = notes_folder(workdir) / 'Page intro.md'
    intro.write_text(f'![x]({picture["fileurl"].replace("very-", "very-" + chr(10))} "t")', encoding='utf-8')

    sync(*config_and_opts)

    assert intro.read_text(encoding='utf-8') == '![x](a-very-long-name.png "t")'


def test_document_that_can_not_be_changed_does_not_stop_the_others(config_and_opts, fake_moodle, workdir, monkeypatch):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    address = f'<img src="{content_url(fake_moodle, "a.png")}">'
    set_page(fake_moodle, address, [picture], intro=address)
    replace = os.replace

    def fail_for_the_page(source, target):
        if str(target).endswith('.html'):
            raise PermissionError('the file is in use')
        replace(source, target)

    monkeypatch.setattr(os, 'replace', fail_for_the_page)

    _, failed = sync(*config_and_opts)

    folder = notes_folder(workdir)
    assert failed == []
    assert sorted(path.name for path in folder.iterdir()) == ['Notes.html', 'Page intro.md', 'a.png']
    assert (folder / 'Notes.html').read_text(encoding='utf-8') == address
    assert shown_files(folder / 'Page intro.md') == [b'picture']


def test_error_while_linking_does_not_stop_the_run(config_and_opts, fake_moodle, workdir, monkeypatch):
    set_page(fake_moodle, 'text')

    def fail(_database):
        raise RuntimeError('database is locked')

    monkeypatch.setattr(StateRecorder, 'get_saved_documents', fail)

    _, failed = sync(*config_and_opts)

    assert failed == []
    assert (notes_folder(workdir) / 'Notes.html').read_text(encoding='utf-8') == 'text'


def pictures_with_the_same_name(site):
    "One in the intro, one in the content, as in a page that uses the same screenshot name twice."
    intro = stored_file(site, '42/mod_page/intro/a.png', b'intro')
    content = stored_file(site, '42/mod_page/content/0/a.png', b'content picture')
    return intro, content


def set_page_with_same_names(site, intro_file, content_file):
    text = f'<img src="{content_url(site, "a.png")}">'
    set_page(site, text, [content_file], f'<img src="{intro_file["fileurl"]}">', [intro_file])


def test_pictures_with_the_same_name_stay_apart_in_later_syncs(config_and_opts, fake_moodle, workdir):
    set_page_with_same_names(fake_moodle, *pictures_with_the_same_name(fake_moodle))
    sync(*config_and_opts)
    before = state_of(workdir / 'Linear Algebra')

    for _ in range(2):
        changes, _ = sync(*config_and_opts)
        assert changed_files(changes) == []

    folder = notes_folder(workdir)
    assert state_of(workdir / 'Linear Algebra') == before
    assert shown_files(folder / 'Notes.html') == [b'content picture']
    assert shown_files(folder / 'Page intro.md') == [b'intro']


def test_change_of_one_of_two_pictures_with_the_same_name_replaces_only_this_one(config_and_opts, fake_moodle, workdir):
    intro, content = pictures_with_the_same_name(fake_moodle)
    set_page_with_same_names(fake_moodle, intro, content)
    sync(*config_and_opts)
    new = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'a new content picture')
    set_page_with_same_names(fake_moodle, intro, {**new, 'timemodified': MODIFIED + 1})

    changes, _ = sync(*config_and_opts)

    folder = notes_folder(workdir)
    assert len(changed_files(changes)) == 1
    assert shown_files(folder / 'Notes.html') == [b'a new content picture']
    assert shown_files(folder / 'Page intro.md') == [b'intro']


def test_removal_of_one_of_two_pictures_with_the_same_name_keeps_the_other_one(config_and_opts, fake_moodle, workdir):
    intro, content = pictures_with_the_same_name(fake_moodle)
    set_page_with_same_names(fake_moodle, intro, content)
    sync(*config_and_opts)
    before = state_of(workdir / 'Linear Algebra')
    fake_moodle.downloads.clear()
    text = f'<img src="{content_url(fake_moodle, "a.png")}">'
    set_page(fake_moodle, text, intro=f'<img src="{intro["fileurl"]}">', introfiles=[intro])

    changes, _ = sync(*config_and_opts)

    assert [(file.content_fileurl, file.deleted) for file in changed_files(changes)] == [(content['fileurl'], True)]
    assert fake_moodle.downloads == []
    assert state_of(workdir / 'Linear Algebra') == before


def test_first_of_several_files_with_a_new_address_replaces_the_stored_one(config_and_opts, fake_moodle):
    set_page(fake_moodle, 'text', [stored_file(fake_moodle, '42/mod_x/submission/1/a.pdf', b'first')])
    sync(*config_and_opts)
    # A set of these positions is not in ascending order
    names = {1: 'a.pdf', 8: 'a.pdf'}
    files = [
        stored_file(fake_moodle, f'42/mod_x/submission/{10 + index}/{names.get(index, f"{index}.pdf")}', b'new file')
        for index in range(9)
    ]
    set_page(fake_moodle, 'text', files)

    changes, _ = sync(*config_and_opts)

    (replacement,) = (file for file in changed_files(changes) if file.modified)
    assert replacement.content_fileurl == files[1]['fileurl']


def test_archive_with_other_site_address_downloads_nothing_again(config_and_opts, fake_moodle, workdir):
    set_page_with_same_names(fake_moodle, *pictures_with_the_same_name(fake_moodle))
    sync(*config_and_opts)
    with sqlite3.connect(workdir / 'moodle_state.db') as database:
        database.execute(
            'UPDATE files SET content_fileurl = replace(content_fileurl, ?, ?)',
            (fake_moodle.base_url, 'https://old.moodle.invalid/'),
        )
    fake_moodle.downloads.clear()

    changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []
    assert fake_moodle.downloads == []


def test_file_with_a_new_address_replaces_the_stored_one(config_and_opts, fake_moodle, workdir):
    first = {**stored_file(fake_moodle, '42/mod_x/submission/1/a.pdf', b'first'), 'filename': 'a.pdf'}
    set_page(fake_moodle, 'text', [first])
    sync(*config_and_opts)
    second = stored_file(fake_moodle, '42/mod_x/submission/2/a.pdf', b'second')
    set_page(fake_moodle, 'text', [{**second, 'timemodified': MODIFIED + 1}])

    sync(*config_and_opts)

    folder = notes_folder(workdir)
    assert (folder / 'a.pdf').read_bytes() == b'second'
    assert (folder / 'a_old.pdf').read_bytes() == b'first'


def test_picture_that_an_older_version_mixed_up_is_restored_once(config_and_opts, fake_moodle, workdir):
    intro, content = pictures_with_the_same_name(fake_moodle)
    set_page_with_same_names(fake_moodle, intro, content)
    sync(*config_and_opts)
    folder = notes_folder(workdir)
    with sqlite3.connect(workdir / 'moodle_state.db') as database:
        database.execute(
            """UPDATE files SET content_fileurl = ?, content_filesize = ?
            WHERE content_type = 'page_file' AND content_fileurl LIKE '%/content/%'""",
            (intro['fileurl'], intro['filesize']),
        )
    page = folder / 'Notes.html'
    page.write_text(f'<img src="{content_url(fake_moodle, "a.png")}">', encoding='utf-8')
    fake_moodle.downloads.clear()

    sync(*config_and_opts)
    sync(*config_and_opts)

    assert len(fake_moodle.downloads) == 1
    assert shown_files(page) == [b'content picture']


def test_new_file_at_the_old_path_of_a_moved_file_is_not_confused_with_it(config_and_opts, fake_moodle, workdir):
    old_url = fake_moodle.add_file('77/mod_resource/content/3/slides.pdf', b'old')
    new_url = fake_moodle.add_file('78/mod_resource/content/1/slides.pdf', b'new slides')
    old = resource_module(502, 'Slides', old_url, 'slides.pdf', 3, MODIFIED + 5)
    new = resource_module(503, 'Slides', new_url, 'slides.pdf', 10, MODIFIED + 9)
    set_page(fake_moodle, 'text', others=[old])
    sync(*config_and_opts)
    links = ''.join(
        f'<a href="{fake_moodle.base_url}pluginfile.php/{context}/mod_resource/content/9/slides.pdf">x</a>'
        for context in (78, 77)
    )
    set_page(fake_moodle, links, others=[new], timemodified=MODIFIED + 1)
    fake_moodle.course_contents[101].append(section(12, 'Week 2', [old]))

    sync(*config_and_opts)

    assert shown_files(notes_folder(workdir) / 'Notes.html') == [b'new slides', b'old']


@pytest.mark.parametrize('download_linked_files', [False, True])
def test_link_does_not_lead_to_the_shortcut_of_a_url_activity(fake_moodle, workdir, download_linked_files):
    url = fake_moodle.add_file('77/mod_resource/content/3/slides.pdf', b'slides')
    address = f'{fake_moodle.base_url}webservice/pluginfile.php/77/mod_resource/content/3/slides.pdf'
    contents = [{'type': 'url', 'filename': 'Link', 'filepath': None, 'filesize': 0, 'fileurl': address}]
    link = {'id': 510, 'name': 'Link', 'modname': 'url', 'contents': contents}
    slides = resource_module(502, 'Slides', url, 'slides.pdf', 6, MODIFIED + 5)
    set_page(fake_moodle, f'<a href="{address}">x</a>', others=[slides, link])
    config, opts = load_configured(workdir, fake_moodle, write_link=True, download_linked_files=download_linked_files)

    sync(config, opts)

    assert addresses_in(notes_folder(workdir) / 'Notes.html') == ['../slides.pdf']


def test_file_that_took_the_name_of_a_removed_one_is_not_shown_instead(config_and_opts, fake_moodle, workdir):
    intro, content = pictures_with_the_same_name(fake_moodle)
    address = content_url(fake_moodle, 'a.png')
    set_page(fake_moodle, 'text', [content])
    sync(*config_and_opts)
    (notes_folder(workdir) / 'a.png').unlink()
    set_page(
        fake_moodle,
        f'<img src="{address}">',
        [content],
        f'<img src="{intro["fileurl"]}">',
        [intro],
        timemodified=MODIFIED + 1,
    )

    sync(*config_and_opts)

    assert (notes_folder(workdir) / 'a.png').read_bytes() == b'intro'
    assert addresses_in(notes_folder(workdir) / 'Notes.html') == [address]


@pytest.mark.parametrize('encoding', ['latin-1', 'utf-16'])
def test_page_that_the_user_saved_in_another_encoding_keeps_its_bytes(
    config_and_opts, fake_moodle, workdir, caplog, encoding
):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    set_page(fake_moodle, 'text', [picture])
    sync(*config_and_opts)
    page = notes_folder(workdir) / 'Notes.html'
    address = content_url(fake_moodle, 'a.png')
    original = f'<p>Größe</p>\r\n<img src="{address}">'.encode(encoding)
    page.write_bytes(original)

    sync(*config_and_opts)

    expected = original.replace(address.encode(), b'a.png') if encoding == 'latin-1' else original
    assert page.read_bytes() == expected
    assert [record for record in caplog.records if 'addresses' in record.getMessage()] == []


def test_write_protected_page_is_not_changed(config_and_opts, fake_moodle, workdir, monkeypatch):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    set_page(fake_moodle, f'<img src="{content_url(fake_moodle, "a.png")}">', [picture])
    # root may write everything, so the mode of the file proves nothing in a container
    monkeypatch.setattr(os, 'access', lambda *_: False)

    sync(*config_and_opts)

    assert addresses_in(notes_folder(workdir) / 'Notes.html') == [content_url(fake_moodle, 'a.png')]


def test_file_of_an_interrupted_run_does_not_stay(config_and_opts, fake_moodle, workdir, monkeypatch):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    set_page(fake_moodle, f'<img src="{content_url(fake_moodle, "a.png")}">', [picture])
    folder = notes_folder(workdir)
    with monkeypatch.context() as patch:
        # As after a kill: neither the replacement nor the clean up happens.
        patch.setattr(os, 'replace', lambda *_: None)
        sync(*config_and_opts)
    assert len(list(folder.iterdir())) == 3

    sync(*config_and_opts)

    assert sorted(path.name for path in folder.iterdir()) == ['Notes.html', 'a.png']
    assert shown_files(folder / 'Notes.html') == [b'picture']


def test_link_whose_text_is_its_address_leads_to_the_file(config_and_opts, fake_moodle, workdir):
    name = 'a-very-long-name-with-many-hyphens-that-is-longer-than-a-line-of-text.pdf'
    sheet = stored_file(fake_moodle, f'42/mod_page/intro/{name}', b'sheet')
    set_page(fake_moodle, 'x', intro=f'<a href="{sheet["fileurl"]}">{sheet["fileurl"]}</a>', introfiles=[sheet])

    sync(*config_and_opts)

    text = (notes_folder(workdir) / 'Page intro.md').read_text(encoding='utf-8')
    assert text == f'[{sheet["fileurl"]}]({name})'


def test_long_paths_get_the_windows_prefix(monkeypatch):
    monkeypatch.setattr(local_links.sys, 'platform', 'win32')

    assert local_links._path_for_access('C:\\a\\b.html') == '\\\\?\\C:\\a\\b.html'
    assert local_links._path_for_access('\\\\server\\share') == '\\\\server\\share'


def test_every_file_type_of_the_content_providers_counts_as_a_local_copy():
    sources = [path.read_text(encoding='utf-8') for path in Path(mods.__file__).parent.glob('*.py')]
    file_types = {name for source in sources for name in re.findall(r"""type=['"](\w*file)['"]""", source)}

    assert 'page_file' in file_types
    assert file_types - set(FILE_TYPES_OF_COPIES) == set()


def test_page_whose_addresses_have_no_local_copy_is_not_parsed(config_and_opts, fake_moodle, workdir, monkeypatch):
    picture = stored_file(fake_moodle, '42/mod_page/intro/a.png', b'picture')
    set_page(fake_moodle, f'<img src="{content_url(fake_moodle, "a.png")}">', introfiles=[picture])
    parsed_texts = []

    def record(text, _find_new_address):
        parsed_texts.append(text)
        return text

    monkeypatch.setattr(local_links, 'replace_addresses_in_html', record)

    sync(*config_and_opts)

    assert (notes_folder(workdir) / 'Notes.html').exists()
    assert parsed_texts == []


@pytest.mark.parametrize(
    'address',
    [
        'pluginfile.php?file=%2F42%2Fmod_page%2Fcontent%2F2%2Fa.png',
        'pluginfile.php?forcedownload=1&amp;file=/42/mod_page/content/2/a.png',
        'pluginfile.php&#47;42/mod_page/content/2/a.png',
    ],
)
def test_address_in_an_unusual_form_is_linked(config_and_opts, fake_moodle, workdir, address):
    picture = stored_file(fake_moodle, '42/mod_page/content/0/a.png', b'picture')
    set_page(fake_moodle, f'<img src="{fake_moodle.base_url}{address}">', [picture])

    sync(*config_and_opts)

    assert shown_files(notes_folder(workdir) / 'Notes.html') == [b'picture']
