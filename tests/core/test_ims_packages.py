"""IMS content packages: a folder with the files of the package and a table of contents that leads to them."""

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.types import File
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section

LIST_OF_PACKAGES = 'mod_imscp_get_imscps_by_courses'
MODIFIED = 1_700_000_000
START_PAGE = b'<a href="../lessons/part%201.html">Part 1</a>'
PAGES = {
    'imsmanifest.xml': b'<manifest/>',
    'shared/launchpage.html': START_PAGE,
    'lessons/part 1.html': b'<h1>Part 1</h1>',
    'lessons/what?.html': b'<h1>What?</h1>',
}
STRUCTURE = [
    {
        'href': 'shared/launchpage.html',
        'title': 'Golf & more',
        'level': 0,
        'subitems': [
            {'href': 'lessons/part%201.html#rules', 'title': 'Rules', 'level': 1, 'subitems': []},
            {'href': 'lessons/what?.html', 'title': '', 'level': 1, 'subitems': []},
            {'href': '', 'title': 'Only a heading', 'level': 1, 'subitems': []},
            {'href': 'https://example.org/a?b=1&c=2', 'title': 'Elsewhere', 'level': 1, 'subitems': []},
            {'href': 'javascript:alert(1)', 'title': '<b>Script</b>', 'level': 1, 'subitems': []},
        ],
    }
]


def package(
    site, pages=PAGES, structure=STRUCTURE, revision=1, modified=MODIFIED, module_id=501, name='Golf', **fields
):
    "An `imscp` module as core_course_get_contents returns it (Moodle 4.5.17)."
    contents = [
        {
            'type': 'content',
            'filename': 'structure',
            'filepath': '/',
            'filesize': 0,
            'fileurl': None,
            'content': json.dumps(structure),
            'timemodified': modified,
        }
    ]
    for path, content in pages.items():
        folder, _, filename = f'/{path}'.rpartition('/')
        address = f'{module_id}/mod_imscp/content/{revision}/{path.replace("?", "%3F").replace(" ", "%20")}'
        contents.append(
            {
                'type': 'file',
                'filename': filename,
                'filepath': f'{folder}/',
                'filesize': len(content),
                'fileurl': site.add_file(address, content, 'text/html').partition('?')[0],
                'timemodified': modified,
                'isexternalfile': False,
            }
        )
    return {'id': module_id, 'instance': 7, 'name': name, 'modname': 'imscp', 'contents': contents, **fields}


def set_modules(site, *modules):
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', list(modules))])


def set_intro(site, intro, introfiles=()):
    entry = {'id': 7, 'course': 101, 'coursemodule': 501, 'name': 'Golf', 'intro': intro}
    site.ws[LIST_OF_PACKAGES] = lambda _form: {'imscps': [{**entry, 'introfiles': [dict(file) for file in introfiles]}]}


def saved_files(workdir) -> dict[str, bytes]:
    folder = workdir / 'Linear Algebra' / 'Week 1'
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}


def links_in(page: Path) -> list[str]:
    return re.findall(r'<a href="([^"]*)"', page.read_text(encoding='utf-8'))


@pytest.fixture
def contents_page(workdir):
    return workdir / 'Linear Algebra' / 'Week 1' / 'Golf' / 'Table of Contents.html'


def test_package_keeps_its_folders_and_the_second_sync_downloads_nothing(configured, fake_moodle, workdir):
    set_modules(fake_moodle, package(fake_moodle))

    _, failed = sync(*configured)
    saved = saved_files(workdir)
    fake_moodle.downloads.clear()
    second_changes, _ = sync(*configured)

    assert failed == []
    assert saved.keys() == {
        'Golf/Table of Contents.html',
        'Golf/shared/launchpage.html',
        'Golf/lessons/part 1.html',
        'Golf/lessons/what？.html',
    }
    assert saved['Golf/shared/launchpage.html'] == START_PAGE
    assert changed_files(second_changes) == []
    assert fake_moodle.downloads == []
    assert saved_files(workdir) == saved


def test_table_of_contents_leads_to_the_local_pages(configured, fake_moodle, contents_page):
    set_modules(fake_moodle, package(fake_moodle))

    sync(*configured)

    *local_links, external_link = links_in(contents_page)
    assert [(contents_page.parent / unquote(urlsplit(link).path)).read_bytes() for link in local_links] == [
        START_PAGE,
        PAGES['lessons/part 1.html'],
        PAGES['lessons/what?.html'],
    ]
    assert local_links[1].endswith('#rules')
    assert external_link == 'https://example.org/a?b=1&amp;c=2'
    text = contents_page.read_text(encoding='utf-8')
    assert 'Golf &amp; more' in text
    assert '<li>Only a heading' in text
    assert '<li>&lt;b&gt;Script&lt;/b&gt;' in text


def test_file_that_moodle_refuses_to_students_is_not_requested(configured, fake_moodle):
    set_modules(fake_moodle, package(fake_moodle))

    sync(*configured)

    assert not any('imsmanifest' in request for request in fake_moodle.requests)


def test_new_revision_replaces_the_pages_and_keeps_the_old_ones(configured, fake_moodle, workdir):
    set_modules(fake_moodle, package(fake_moodle))
    sync(*configured)
    pages = {**PAGES, 'lessons/part 1.html': b'<h1>Part 1, corrected</h1>'}
    set_modules(fake_moodle, package(fake_moodle, pages, revision=10, modified=MODIFIED + 5))

    sync(*configured)

    saved = saved_files(workdir)
    assert saved['Golf/lessons/part 1.html'] == b'<h1>Part 1, corrected</h1>'
    assert PAGES['lessons/part 1.html'] in [content for name, content in saved.items() if '_old' in name]
    assert [name for name in saved if 'Table of Contents' in name] == ['Golf/Table of Contents.html']


def test_intro_arrives_with_its_files(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    picture = {
        'filename': 'a.png',
        'filepath': '/',
        'filesize': 3,
        'timemodified': MODIFIED,
        'fileurl': fake_moodle.add_file('501/mod_imscp/intro/a.png', b'png').partition('?')[0],
    }
    set_modules(fake_moodle, package(fake_moodle))
    set_intro(fake_moodle, f'<p>Read this <img src="{picture["fileurl"]}"></p>', [picture])

    sync(*configured)
    second_changes, _ = sync(*configured)

    saved = saved_files(workdir)
    assert 'Read this ![](a.png)' in saved['Golf/Package intro.md'].decode()
    assert saved['Golf/a.png'] == b'png'
    assert changed_files(second_changes) == []


def test_text_on_the_course_page_in_an_old_archive_becomes_the_intro(fake_moodle, workdir):
    config, opts = load_configured(workdir, fake_moodle, download_descriptions=True)
    # Moodle wraps the text only on the course page.
    text_on_course_page = '<div class="no-overflow"><p>Read this</p></div>'
    path = workdir / 'Linear Algebra' / 'Week 1' / 'Golf.md'
    path.parent.mkdir(parents=True)
    path.write_text('Read this', encoding='utf-8')
    text = File(
        module_id=501,
        section_name='Week 1',
        section_id=11,
        module_name='Golf',
        content_filepath='/',
        content_filename='Golf',
        content_fileurl='',
        content_filesize=len(text_on_course_page),
        content_timemodified=0,
        module_modname='imscp',
        content_type='description',
        content_isexternalfile=False,
        saved_to=str(path),
        file_hash=hashlib.sha1(text_on_course_page.encode()).hexdigest(),
    )
    StateRecorder(config, opts).new_file(text, 101, 'Linear Algebra')
    set_modules(fake_moodle, package(fake_moodle, description=text_on_course_page))
    set_intro(fake_moodle, '<p>Read this</p>')

    changes, _ = sync(config, opts)
    second_changes, _ = sync(config, opts)

    texts = [file for file in changed_files(changes) if file.content_type == 'description']
    assert [(file.content_filename, file.modified, file.deleted) for file in texts] == [('Package intro', True, False)]
    assert {name for name in saved_files(workdir) if name.endswith('.md')} == {'Golf_old.md', 'Golf/Package intro.md'}
    assert changed_files(second_changes) == []


def test_refused_intro_costs_only_the_intro(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    set_modules(fake_moodle, package(fake_moodle))
    set_intro(fake_moodle, '<p>Read this</p>')
    sync(*configured)
    fake_moodle.ws[LIST_OF_PACKAGES] = moodle_error('accessexception', 'Access control exception')
    pages = {**PAGES, 'new.html': b'new'}
    set_modules(fake_moodle, package(fake_moodle, pages))

    changes, failed = sync(*configured)

    assert failed == []
    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('new.html', False)]


def test_course_without_a_package_needs_no_further_call(configured, fake_moodle):
    set_modules(fake_moodle, {'id': 9, 'name': 'Text', 'modname': 'label'})

    sync(*configured)

    assert fake_moodle.calls_of(LIST_OF_PACKAGES) == []


def test_moodle_without_the_function_is_not_asked(configured, fake_moodle):
    fake_moodle.site_version = '2015111500'
    set_modules(fake_moodle, package(fake_moodle))

    sync(*configured)

    assert fake_moodle.calls_of(LIST_OF_PACKAGES) == []


@pytest.mark.parametrize(
    'structure',
    [None, False, {}, 'text', [], [None, 7], [{'title': None, 'href': None, 'subitems': None}], [{'href': ['a']}]],
    ids=str,
)
def test_odd_table_of_contents_does_not_stop_the_pages(configured, fake_moodle, workdir, structure):
    set_modules(fake_moodle, package(fake_moodle, structure=structure))

    _, failed = sync(*configured)
    second_changes, _ = sync(*configured)

    assert failed == []
    assert 'Golf/shared/launchpage.html' in saved_files(workdir)
    assert changed_files(second_changes) == []


@pytest.mark.parametrize('content', [None, '', '[[', '[' * 100_000, 5])
def test_unreadable_table_of_contents_is_left_out(configured, fake_moodle, workdir, content):
    module = package(fake_moodle)
    module['contents'][0]['content'] = content
    set_modules(fake_moodle, module)

    _, failed = sync(*configured)

    assert failed == []
    assert 'Golf/Table of Contents.html' not in saved_files(workdir)
    assert 'Golf/shared/launchpage.html' in saved_files(workdir)


@pytest.mark.parametrize('contents', [None, [], {}, 'text', [None, 7, {}, {'type': 'file'}]], ids=str)
def test_damaged_list_of_files_does_not_stop_the_other_packages(configured, fake_moodle, workdir, contents):
    damaged = {**package(fake_moodle, module_id=502, name='Damaged'), 'contents': contents}
    set_modules(fake_moodle, damaged, package(fake_moodle))
    fake_moodle.ws[LIST_OF_PACKAGES] = {'imscps': [{}, {'course': 101, 'coursemodule': 502, 'introfiles': None}]}

    _, failed = sync(*configured)

    assert failed == []
    assert len(saved_files(workdir)) == 4
