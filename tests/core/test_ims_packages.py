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


def set_intro(site, intro, introfiles=(), module_id=501):
    entry = {'id': 7, 'course': 101, 'coursemodule': module_id, 'name': 'Golf', 'intro': intro}
    site.ws[LIST_OF_PACKAGES] = lambda _form: {'imscps': [{**entry, 'introfiles': [dict(file) for file in introfiles]}]}


def saved_files(workdir) -> dict[str, bytes]:
    folder = workdir / 'Linear Algebra' / 'Week 1'
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}


def links_in(page: Path) -> list[str]:
    return re.findall(r'<a [^>]*href="([^"]*)"', page.read_text(encoding='utf-8'))


def pages_behind_links(page: Path) -> list[bytes]:
    return [(page.parent / unquote(urlsplit(link).path)).read_bytes() for link in links_in(page)]


def entry(title, href, *subitems):
    return {'title': title, 'href': href, 'level': 0, 'subitems': list(subitems)}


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


def test_new_revision_replaces_the_pages_and_keeps_the_old_ones(configured, fake_moodle, workdir, contents_page):
    set_modules(fake_moodle, package(fake_moodle))
    sync(*configured)
    pages = {**PAGES, 'lessons/part 1.html': b'<h1>Part 1, corrected</h1>'}
    set_modules(fake_moodle, package(fake_moodle, pages, revision=10, modified=MODIFIED + 5))

    changes, _ = sync(*configured)

    saved = saved_files(workdir)
    assert saved['Golf/lessons/part 1.html'] == b'<h1>Part 1, corrected</h1>'
    links = links_in(contents_page)[:3]
    assert [unquote(urlsplit(link).path) for link in links] == [
        'shared/launchpage.html',
        'lessons/part 1.html',
        'lessons/what？.html',
    ]
    assert 'html' not in {file.content_type for file in changed_files(changes)}
    assert PAGES['lessons/part 1.html'] in [content for name, content in saved.items() if '_old' in name]
    assert [name for name in saved if 'Table of Contents' in name] == ['Golf/Table of Contents.html']


@pytest.mark.parametrize(
    ('pages_before', 'targets_before', 'targets_after'),
    [(['a.html'], ['a.html'], ['b.html']), (['a.html', 'b.html'], ['a.html', 'b.html'], ['b.html', 'a.html'])],
    ids=['renamed', 'swapped'],
)
def test_link_follows_when_only_the_target_of_an_entry_changes(
    configured, fake_moodle, contents_page, pages_before, targets_before, targets_after
):
    def set_package(names, targets, revision):
        structure = [entry(f'Part {number}', target) for number, target in enumerate(targets)]
        pages = {name: name.encode() for name in names}
        set_modules(fake_moodle, package(fake_moodle, pages, structure, revision, MODIFIED + revision))

    set_package(pages_before, targets_before, revision=1)
    sync(*configured)
    set_package(sorted(targets_after), targets_after, revision=2)

    sync(*configured)
    second_changes, _ = sync(*configured)

    assert pages_behind_links(contents_page) == [target.encode() for target in targets_after]
    assert changed_files(second_changes) == []


def test_page_that_failed_once_gets_its_link_with_the_next_revision(configured, fake_moodle, contents_page):
    structure = [entry('A', 'a.html'), entry('B', 'b.html')]
    pages = {'a.html': b'a', 'b.html': b'b'}
    set_modules(fake_moodle, package(fake_moodle, pages, structure))
    del fake_moodle.files['/webservice/pluginfile.php/501/mod_imscp/content/1/b.html']
    _, failed = sync(*configured)
    set_modules(fake_moodle, package(fake_moodle, pages, structure, revision=2, modified=MODIFIED + 5))

    sync(*configured)

    assert len(failed) == 1
    assert links_in(contents_page) == ['a.html', 'b.html']


def test_page_that_a_label_links_is_requested_with_its_revision(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True, download_linked_files=True)
    address = fake_moodle.add_file('501/mod_imscp/content/3/a.html', b'a', 'text/html').partition('?')[0]
    label = {'id': 9, 'name': 'Text', 'modname': 'label', 'description': f'<a href="{address}">A</a>'}
    set_modules(fake_moodle, label)

    _, failed = sync(*configured)

    assert failed == []
    assert fake_moodle.downloads == ['/webservice/pluginfile.php/501/mod_imscp/content/3/a.html']


def address_in_package(site, path, revision):
    return f'{site.base_url}pluginfile.php/501/mod_imscp/content/{revision}/{path}'


def text_with_link(address):
    return {'id': 9, 'name': 'Text', 'modname': 'label', 'description': f'<a href="{address}">Read this</a>'}


def page_behind_text(workdir) -> bytes:
    text = workdir / 'Linear Algebra' / 'Week 1' / 'Text.md'
    (link,) = re.findall(r'\]\(<?([^)>]*)', text.read_text(encoding='utf-8'))
    return (text.parent / unquote(link)).read_bytes()


def test_page_that_comes_back_and_fails_once_gets_no_link_to_its_old_copy(configured, fake_moodle, contents_page):
    only_a, both = [entry('A', 'a.html')], [entry('A', 'a.html'), entry('B', 'b.html')]
    set_modules(fake_moodle, package(fake_moodle, {'a.html': b'a', 'b.html': b'old'}, both))
    sync(*configured)
    set_modules(fake_moodle, package(fake_moodle, {'a.html': b'a'}, only_a, revision=2, modified=MODIFIED + 2))
    sync(*configured)
    third = package(fake_moodle, {'a.html': b'a', 'b.html': b'new'}, both, revision=3, modified=MODIFIED + 3)
    set_modules(fake_moodle, third)
    address = '/webservice/pluginfile.php/501/mod_imscp/content/3/b.html'
    page = fake_moodle.files.pop(address)

    _, failed = sync(*configured)
    link_after_failure = links_in(contents_page)[1]
    fake_moodle.files[address] = page
    sync(*configured)

    assert len(failed) == 1
    assert link_after_failure.endswith('/content/3/b.html')
    assert pages_behind_links(contents_page) == [b'a', b'new']


@pytest.mark.parametrize('is_first_sync', [True, False])
def test_old_address_in_a_text_leads_to_the_newer_copy_without_a_request(fake_moodle, workdir, is_first_sync):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True, download_linked_files=True)
    if not is_first_sync:
        set_modules(fake_moodle, package(fake_moodle, {'a.html': b'old'}, []))
        sync(*configured)
        fake_moodle.files.clear()
        fake_moodle.requests.clear()
    text = text_with_link(address_in_package(fake_moodle, 'a.html', 1))
    set_modules(fake_moodle, text, package(fake_moodle, {'a.html': b'new'}, [], revision=2, modified=MODIFIED + 2))

    _, failed = sync(*configured)
    second_changes, _ = sync(*configured)

    assert failed == []
    assert page_behind_text(workdir) == b'new'
    assert changed_files(second_changes) == []
    assert not any('/content/1/a.html' in request for request in fake_moodle.requests)
    assert fake_moodle.downloads.count('/webservice/pluginfile.php/501/mod_imscp/content/2/a.html') == 1


def test_old_address_in_a_text_waits_for_a_newer_copy_that_failed_once(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True, download_linked_files=True)
    address = address_in_package(fake_moodle, 'a.html', 1)
    current = package(fake_moodle, {'a.html': b'new'}, [], revision=2)
    set_modules(fake_moodle, text_with_link(address), current)
    path = '/webservice/pluginfile.php/501/mod_imscp/content/2/a.html'
    page = fake_moodle.files.pop(path)

    sync(*configured)
    text_after_failure = (workdir / 'Linear Algebra' / 'Week 1' / 'Text.md').read_text(encoding='utf-8')
    fake_moodle.files[path] = page
    sync(*configured)

    assert address in text_after_failure
    assert page_behind_text(workdir) == b'new'


def test_exact_copy_comes_before_a_newer_one(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True, download_linked_files=True)
    address = fake_moodle.add_file('501/mod_imscp/content/1/a.html', b'old', 'text/html').partition('?')[0]
    set_modules(fake_moodle, text_with_link(address))
    sync(*configured)
    # The text is written again, so its address is looked up again.
    text = text_with_link(address)
    text['description'] += '<p>More</p>'
    set_modules(fake_moodle, text, package(fake_moodle, {'a.html': b'new'}, [], revision=2, modified=MODIFIED + 2))

    sync(*configured)

    assert page_behind_text(workdir) == b'old'


@pytest.mark.parametrize(('revision', 'has_link'), [(1, True), (2, True), (3, False)])
def test_deleted_copy_stands_only_for_addresses_that_are_not_newer(fake_moodle, workdir, revision, has_link):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True, download_linked_files=True)
    set_modules(fake_moodle, package(fake_moodle, {'a.html': b'a', 'b.html': b'b'}, [], revision=2))
    sync(*configured)
    address = address_in_package(fake_moodle, 'b.html', revision)
    current = package(fake_moodle, {'a.html': b'a'}, [], revision=3, modified=MODIFIED + 3)
    set_modules(fake_moodle, text_with_link(address), current)

    sync(*configured)

    text = (workdir / 'Linear Algebra' / 'Week 1' / 'Text.md').read_text(encoding='utf-8')
    assert (address not in text) == has_link
    if has_link:
        assert page_behind_text(workdir) == b'b'


def test_dots_after_a_number_sign_lead_to_no_other_page(configured, fake_moodle, contents_page):
    structure = [entry('A', 'a.html#/../b.html'), entry('B', 'a.html?x=/../b.html')]
    set_modules(fake_moodle, package(fake_moodle, {'a.html': b'a', 'b.html': b'b'}, structure))

    sync(*configured)

    assert pages_behind_links(contents_page) == [b'a', b'a']


def test_paths_with_dots_get_a_link(configured, fake_moodle, contents_page):
    structure = [entry('A', './a/b.html'), entry('B', 'x/../a/b.html#top'), entry('C', '../a/b.html')]
    set_modules(fake_moodle, package(fake_moodle, {'a/b.html': b'page'}, structure))

    sync(*configured)

    assert links_in(contents_page) == ['a/b.html', 'a/b.html#top']


@pytest.mark.parametrize(
    ('name', 'folder', 'html_of_name'),
    [('Golf', 'Golf', 'Golf'), ('Q&amp;A', 'Q&A', 'Q&amp;A'), ('1 &lt; 2', '1 ＜ 2', '1 &lt; 2')],
)
def test_page_names_the_package(configured, fake_moodle, workdir, name, folder, html_of_name):
    # Moodle sends names as HTML, see format_string() in core_course_get_contents.
    set_modules(fake_moodle, package(fake_moodle, name=name))

    sync(*configured)
    second_changes, _ = sync(*configured)

    (page,) = workdir.rglob('Table of Contents.html')
    text = page.read_text(encoding='utf-8')
    assert page.parent.name == folder
    assert f'<title>{html_of_name}</title>' in text
    assert f'<h1>{html_of_name}</h1>' in text
    assert changed_files(second_changes) == []


def test_new_name_alone_does_not_write_the_table_of_contents_again(configured, fake_moodle, workdir):
    set_modules(fake_moodle, package(fake_moodle, name='Golf'))
    sync(*configured)
    saved = saved_files(workdir)
    set_modules(fake_moodle, package(fake_moodle, name='Tennis'))

    sync(*configured)

    assert saved_files(workdir) == {path.replace('Golf/', 'Tennis/'): content for path, content in saved.items()}


def test_file_with_a_number_sign_in_its_name_gets_a_link(configured, fake_moodle, contents_page):
    module = package(fake_moodle, {'x.html': b'page'}, [entry('A', 'a#1.html'), entry('B', 'a%231.html#top')])
    module['contents'][1]['filename'] = 'a#1.html'
    set_modules(fake_moodle, module)

    sync(*configured)

    assert links_in(contents_page) == ['a%231.html', 'a%231.html#top']


def test_closed_package_loses_its_intro_together_with_its_files(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    set_modules(fake_moodle, package(fake_moodle))
    set_intro(fake_moodle, '<p>Read this</p>')
    sync(*configured)
    module = package(fake_moodle, uservisible=False)
    del module['contents']
    set_modules(fake_moodle, module)
    fake_moodle.ws[LIST_OF_PACKAGES] = lambda _form: {'imscps': []}

    changes, _ = sync(*configured)

    files = changed_files(changes)
    assert len(files) == 5
    assert all(file.deleted for file in files)


def test_damaged_list_of_files_keeps_the_saved_package(configured, fake_moodle, workdir):
    good = package(fake_moodle)
    set_modules(fake_moodle, good)
    sync(*configured)
    saved = saved_files(workdir)
    structure, *files = good['contents']

    for contents in (None, 'text', [], [None, *files], [{**structure, 'type': 'other'}, *files]):
        set_modules(fake_moodle, {**good, 'contents': contents})
        changes, failed = sync(*configured)
        assert (changed_files(changes), failed) == ([], []), contents
    without_contents = {key: value for key, value in good.items() if key != 'contents'}
    set_modules(fake_moodle, {**without_contents, 'uservisible': True})
    changes, _ = sync(*configured)
    assert changed_files(changes) == []

    set_modules(fake_moodle, good)
    sync(*configured)
    assert saved_files(workdir) == saved


def test_paths_that_lead_out_of_the_folder_stay_in_it(configured, fake_moodle, workdir):
    module = package(fake_moodle, {f'{number}.html': b'%d' % number for number in range(3)})
    odd_paths = [('/../../../../esc/', 'a.html'), ('/', '../../../esc.html'), ('\\..\\..\\', '..\\b.html')]
    for file, (filepath, filename) in zip(module['contents'][1:], odd_paths, strict=True):
        file.update(filepath=filepath, filename=filename)
    set_modules(fake_moodle, module)

    _, failed = sync(*configured)

    assert failed == []
    folder = workdir / 'Linear Algebra' / 'Week 1' / 'Golf'
    saved = {path.read_bytes(): path for path in workdir.parent.rglob('*.html')}
    assert {b'0', b'1', b'2'} <= saved.keys()
    assert all(path.is_relative_to(folder) for path in saved.values())


def test_package_can_have_a_table_of_contents_of_its_own(configured, fake_moodle, workdir):
    own_page = b'<h1>My own list</h1>'
    structure = [entry('List', 'Table of Contents.html')]
    set_modules(fake_moodle, package(fake_moodle, {'Table of Contents.html': own_page}, structure))

    sync(*configured)
    second_changes, _ = sync(*configured)

    saved = saved_files(workdir)
    assert len(saved) == 2
    (generated_page,) = (name for name, content in saved.items() if content != own_page)
    assert pages_behind_links(workdir / 'Linear Algebra' / 'Week 1' / generated_page) == [own_page]
    assert changed_files(second_changes) == []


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


@pytest.mark.parametrize('is_old', [True, False], ids=['old version', 'function is not offered'])
def test_without_the_function_the_text_on_the_course_page_is_the_intro(fake_moodle, workdir, is_old):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    if is_old:
        fake_moodle.site_version = '2015111500'
    else:
        fake_moodle.offered_functions = {'core_webservice_get_site_info', 'core_course_get_contents'}
    set_modules(fake_moodle, package(fake_moodle, description='<p>Read this</p>'))

    _, failed = sync(*configured)
    second_changes, _ = sync(*configured)

    assert failed == []
    saved = saved_files(workdir)
    assert b'Read this' in saved['Golf/Package intro.md']
    assert 'Golf/shared/launchpage.html' in saved
    assert changed_files(second_changes) == []
    assert fake_moodle.calls_of(LIST_OF_PACKAGES) == []


def test_refusal_that_can_pass_does_not_replace_the_intro(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    set_modules(fake_moodle, package(fake_moodle, description='<div class="no-overflow"><p>Read this</p></div>'))
    set_intro(fake_moodle, '<p>Read this</p>')
    sync(*configured)
    fake_moodle.ws[LIST_OF_PACKAGES] = moodle_error('accessexception', 'Access control exception')

    changes, _ = sync(*configured)

    assert changed_files(changes) == []


GOOD_ENTRY = {'course': 101, 'coursemodule': 501, 'intro': '<p>Read this</p>', 'introfiles': []}


@pytest.mark.parametrize(
    'answer',
    [
        [],
        None,
        'x',
        {},
        {'imscps': None},
        {'imscps': {'a': 1}},
        {'imscps': 5},
        {'imscps': [None]},
        {'imscps': [{**GOOD_ENTRY, 'coursemodule': [1]}]},
        *({'imscps': [{**GOOD_ENTRY, 'introfiles': files}]} for files in ('x', {'a': 1}, [None], [{'filename': 5}])),
        *({'imscps': [{**GOOD_ENTRY, 'intro': intro}]} for intro in (5, ['x'])),
    ],
    ids=str,
)
def test_damaged_answer_costs_no_saved_intro_and_no_file(fake_moodle, workdir, answer):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    set_modules(fake_moodle, package(fake_moodle))
    set_intro(fake_moodle, GOOD_ENTRY['intro'])
    sync(*configured)
    fake_moodle.ws[LIST_OF_PACKAGES] = lambda _form: answer
    set_modules(fake_moodle, package(fake_moodle, {**PAGES, 'new.html': b'new'}))

    changes, failed = sync(*configured)

    assert failed == []
    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('new.html', False)]


def test_damaged_entry_costs_only_its_own_intro(fake_moodle, workdir):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    set_modules(fake_moodle, package(fake_moodle, module_id=502, name='Damaged'), package(fake_moodle))
    fake_moodle.ws[LIST_OF_PACKAGES] = {
        'imscps': [None, {**GOOD_ENTRY, 'coursemodule': 502, 'intro': 5}, {**GOOD_ENTRY, 'course': [1]}]
    }

    _, failed = sync(*configured)

    assert failed == []
    assert {name for name in saved_files(workdir) if name.endswith('.md')} == {'Golf/Package intro.md'}


@pytest.mark.parametrize(
    'damage',
    [{'filename': 5}, {'filename': None}, {'filepath': 5}, {'filepath': ['a']}, {'fileurl': 5}, {'fileurl': None}],
    ids=str,
)
def test_damaged_file_costs_only_itself_and_keeps_its_saved_copy(configured, fake_moodle, workdir, damage):
    set_modules(fake_moodle, package(fake_moodle))
    sync(*configured)
    module = package(fake_moodle, {**PAGES, 'new.html': b'new'})
    module['contents'][2].update(damage)
    set_modules(fake_moodle, module)

    changes, failed = sync(*configured)

    assert failed == []
    assert 'Golf/new.html' in saved_files(workdir)
    assert not any(file.deleted for file in changed_files(changes))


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
def test_unreadable_table_of_contents_is_left_out_and_named(configured, fake_moodle, workdir, caplog, content):
    module = package(fake_moodle)
    module['contents'][0]['content'] = content
    set_modules(fake_moodle, module)

    _, failed = sync(*configured)

    assert failed == []
    assert 'Golf/Table of Contents.html' not in saved_files(workdir)
    assert "The package 'Golf' is saved without its table of contents" in caplog.text
    assert 'Golf/shared/launchpage.html' in saved_files(workdir)


def test_saved_table_of_contents_stays_if_the_new_one_can_not_be_read(configured, fake_moodle, contents_page):
    set_modules(fake_moodle, package(fake_moodle))
    sync(*configured)
    module = package(fake_moodle)
    module['contents'][0]['content'] = '[[' * 100_000
    set_modules(fake_moodle, module)

    changes, _ = sync(*configured)

    assert changed_files(changes) == []
    assert contents_page.exists()


@pytest.mark.parametrize('contents', [None, [], {}, 'text', [None, 7, {}, {'type': 'file'}]], ids=str)
def test_damaged_list_of_files_does_not_stop_the_other_packages(configured, fake_moodle, workdir, contents):
    damaged = {**package(fake_moodle, module_id=502, name='Damaged'), 'contents': contents}
    set_modules(fake_moodle, damaged, package(fake_moodle))
    fake_moodle.ws[LIST_OF_PACKAGES] = {'imscps': [{}, {'course': 101, 'coursemodule': 502, 'introfiles': None}]}

    _, failed = sync(*configured)

    assert failed == []
    assert len(saved_files(workdir)) == 4


PICTURE_IN_INTRO = '501/mod_imscp/intro/a.png'


def set_package_with_intro(site):
    picture = {
        'filename': 'a.png',
        'filepath': '/',
        'filesize': 3,
        'timemodified': MODIFIED,
        'fileurl': site.add_file(PICTURE_IN_INTRO, b'png').partition('?')[0],
    }
    linked = site.add_file('17/course/section/2/plan.pdf', b'%PDF').partition('?')[0]
    set_modules(site, package(site, {'a.html': b'a'}, [entry('A', 'a.html')]))
    set_intro(site, f'<p>Read <a href="{linked}">this</a></p>', [picture])


PAGES_OF_PACKAGE = {'Golf/a.html', 'Golf/Table of Contents.html'}
INTRO = {'Golf/Package intro.md'}
FILES_OF_INTRO = {'Golf/a.png', 'Golf/plan.pdf'}


@pytest.mark.parametrize(
    ('options', 'calls', 'files'),
    [
        ({}, 0, PAGES_OF_PACKAGE),
        ({'download_descriptions': True}, 1, PAGES_OF_PACKAGE | INTRO | FILES_OF_INTRO),
        ({'download_links_in_descriptions': True}, 1, PAGES_OF_PACKAGE | FILES_OF_INTRO),
        ({'download_ims_packages': False}, 0, set()),
        ({'download_ims_packages': False, 'download_descriptions': True}, 0, set()),
    ],
    ids=['default', 'descriptions', 'links in descriptions', 'off', 'off with descriptions'],
)
def test_moodle_is_only_asked_for_an_intro_that_is_wanted(fake_moodle, workdir, options, calls, files):
    set_package_with_intro(fake_moodle)

    _, failed = sync(*load_configured(workdir, fake_moodle, **options))

    assert failed == []
    assert len(fake_moodle.calls_of(LIST_OF_PACKAGES)) == calls
    assert saved_files(workdir).keys() == files


def test_package_adds_no_call_to_the_default_config(configured, fake_moodle):
    set_modules(fake_moodle, {'id': 9, 'name': 'Text', 'modname': 'label'})
    sync(*configured)
    calls_without_package = sorted(call['wsfunction'] for call in fake_moodle.calls)
    fake_moodle.calls.clear()
    set_package_with_intro(fake_moodle)

    sync(*configured)

    assert sorted(call['wsfunction'] for call in fake_moodle.calls) == calls_without_package


@pytest.mark.parametrize(
    'switched_off',
    [
        {'download_ims_packages': False},
        {'download_descriptions': False, 'download_links_in_descriptions': False},
        {'download_descriptions': False},
    ],
    ids=str,
)
def test_an_option_off_and_on_again_deletes_and_repeats_nothing(fake_moodle, workdir, switched_off):
    all_on = {'download_descriptions': True, 'download_links_in_descriptions': True}
    set_package_with_intro(fake_moodle)
    sync(*load_configured(workdir, fake_moodle, **all_on))
    saved = saved_files(workdir)
    fake_moodle.downloads.clear()

    changes_off, _ = sync(*load_configured(workdir, fake_moodle, **all_on | switched_off))
    changes_on, _ = sync(*load_configured(workdir, fake_moodle, **all_on))

    assert changed_files(changes_off) == changed_files(changes_on) == []
    assert fake_moodle.downloads == []
    assert saved_files(workdir) == saved
