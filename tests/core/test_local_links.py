"""Saved pages and descriptions show the downloaded copies of their files, also offline."""

import json
import os
import re
from urllib.parse import unquote, urlsplit

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.local_links import LocalLinks, pluginfile_key
from tests.conftest import changed_files, load_configured, sync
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
    url = stored_file(fake_moodle, '42/course/section/2/a.png', b'picture')['fileurl']
    fake_moodle.add_course(101, 'Linear Algebra', [{**section(11, 'Week 1', []), 'summary': f'<img src="{url}">'}])
    config, opts = load_configured(
        workdir,
        fake_moodle,
        download_descriptions=True,
        download_links_in_descriptions=True,
        download_linked_files=True,
    )

    sync(config, opts)

    folder = workdir / 'Linear Algebra' / 'Week 1'
    assert b'missingparam' in (folder / 'a.png').read_bytes()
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


def test_picture_used_on_two_lesson_pages_is_shown_on_both(fake_moodle, workdir):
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
    config, opts = load_configured(workdir, fake_moodle, download_lessons=True)

    sync(config, opts)

    lesson_file = workdir / 'Linear Algebra' / 'Week 1' / 'Lesson' / 'Lesson.html'
    assert shown_files(lesson_file) == [b'picture', b'picture']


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


@pytest.mark.parametrize(
    'url',
    [
        'https://moodle.invalid/m/webservice/pluginfile.php/42/mod_page/content/7/a%20b.png?forcedownload=1',
        'http://Moodle.invalid/m/pluginfile.php/42/mod_page/content/0/a%20b.png#x',
        'https://moodle.invalid/m/pluginfile.php?file=%2F42%2Fmod_page%2Fcontent%2F3%2Fa%20b.png',
    ],
)
def test_all_urls_of_one_file_have_the_same_key(url):
    assert pluginfile_key(url) == 'moodle.invalid/m/42/mod_page/content/0/a b.png'


@pytest.mark.parametrize(
    'url',
    [
        '',
        'a.png',
        'http://[broken/pluginfile.php/1/a/b/c',
        'https://moodle.invalid/pluginfile.php',
        'https://moodle.invalid/pluginfile.php/42/mod_page',
        'https://moodle.invalid/h5p/embed.php?url=https://moodle.invalid/pluginfile.php/1/a/b/c.h5p',
    ],
)
def test_other_urls_have_no_key(url):
    assert pluginfile_key(url) is None


def test_the_number_in_other_file_areas_belongs_to_the_file():
    first, second = (f'https://moodle.invalid/pluginfile.php/33/mod_forum/post/{post}/a.png' for post in (3, 4))

    assert pluginfile_key(first) != pluginfile_key(second)
