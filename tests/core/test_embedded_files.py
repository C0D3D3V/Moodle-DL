"""Files of Moodle that are shown or linked in a text arrive once, next to the text."""

import json
import re
from pathlib import Path

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.mods import get_mod_plurals
from moodle_dl.moodle.result_builder import ResultBuilder
from moodle_dl.types import MoodleURL
from tests.conftest import changed_files, load_configured, store_link, sync
from tests.fake_moodle import TOKEN, section

LABEL_PICTURE = '17/mod_label/intro/banner.png'
POST_PICTURE = '33/mod_forum/post/3/sketch.png'


@pytest.fixture
def config_and_opts(workdir, fake_moodle):
    return load_configured(
        workdir, fake_moodle, download_descriptions=True, download_links_in_descriptions=True, download_forums=True
    )


def label(site, *paths, module_id=501, text=''):
    # The description of a course module has addresses for a browser, not for the web service.
    pictures = ''.join(f'<img src="{site.base_url}pluginfile.php/{path}">' for path in paths)
    return {'id': module_id, 'name': f'Label {module_id}', 'modname': 'label', 'description': text + pictures}


def set_course(site, *modules, summary='', section_name='Week 1', second_section=()):
    sections = [{**section(11, section_name, list(modules)), 'summary': summary}]
    if second_section:
        sections.append(section(12, 'Week 2', list(second_section)))
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, 'Linear Algebra', sections)


def set_forum(site, message, attachments=(), subject='Task 3', created=1_700_000_000):
    site.ws['mod_forum_get_forums_by_courses'] = [{'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'}]
    discussion = {'discussion': created, 'subject': subject, 'timemodified': created, 'created': created}
    site.ws['mod_forum_get_forum_discussions'] = lambda form: {
        'discussions': [discussion] if form['page'] == '0' else []
    }
    urls = {'view': f'{site.base_url}mod/forum/discuss.php?d=9#p3'}
    post = {'id': 3, 'urls': urls, 'message': message, 'timecreated': created, 'attachments': list(attachments)}
    site.ws['mod_forum_get_discussion_posts'] = lambda _form: json.loads(json.dumps({'posts': [post]}))
    return {'id': 601, 'name': 'Questions', 'modname': 'forum'}


def set_page(site, content, contentfiles=()):
    page = {'id': 1, 'coursemodule': 701, 'course': 101, 'name': 'Notes', 'content': content}
    page['contentfiles'] = list(contentfiles)
    site.ws['mod_page_get_pages_by_courses'] = lambda _form: json.loads(json.dumps({'pages': [page]}))
    return {'id': 701, 'name': 'Notes', 'modname': 'page'}


def add_picture(site, path, content=b'picture'):
    return site.add_file(path, content, 'image/png').partition('?')[0]


def pictures(workdir):
    return {path.relative_to(workdir).as_posix(): path.read_bytes() for path in workdir.rglob('*.png*')}


def downloads_of(site, action):
    site.downloads.clear()
    result = action()
    return result, list(site.downloads)


@pytest.mark.parametrize('domain', ['moodle.invalid', 'moodle.invalid:8080'])
@pytest.mark.parametrize('script', ['pluginfile.php', 'webservice/pluginfile.php', 'tokenpluginfile.php/a1b2c3'])
def test_embedded_files_are_found_on_a_site_with_and_without_a_port(domain, script):
    address = f'https://{domain}/moodle/{script}'
    label_text = f'<img src="{address}/17/mod_label/intro/a%20b.png?preview=thumb">'
    summary = f'<a href="{address}/16/course/section/2/C%2523%20notes.pdf">Notes</a>'
    builder = ResultBuilder(MoodleURL(False, domain, '/moodle/'), 2024100700, get_mod_plurals())

    files = builder.get_files_in_sections(
        [
            {
                **section(11, 'Week 1', [{'id': 501, 'modname': 'label', 'name': 'Label', 'description': label_text}]),
                'summary': summary,
            }
        ],
        {},
    )

    base = f'https://{domain}/moodle/webservice/pluginfile.php'
    assert [(file.content_type, file.content_filename) for file in files if file.content_type != 'description'] == [
        ('embedded_file', 'a b.png'),
        ('embedded_file', 'C%23 notes.pdf'),
    ]
    assert [file.content_fileurl for file in files if file.content_type == 'embedded_file'] == [
        f'{base}/17/mod_label/intro/a%20b.png',
        f'{base}/16/course/section/2/C%2523%20notes.pdf',
    ]


def test_link_before_an_embedded_file_does_not_change_its_module(config_and_opts, fake_moodle):
    add_picture(fake_moodle, LABEL_PICTURE)
    link = '<a href="https://example.com/">Example</a>'
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE, text=link))

    changes, _ = sync(*config_and_opts)

    modules = {file.content_type: file.module_modname for file in changed_files(changes)}
    assert modules == {
        'description': 'label',
        'description-url': 'url-description-label',
        'embedded_file': 'embedded-label',
    }


def test_each_embedded_file_arrives_once_and_a_second_sync_downloads_nothing(config_and_opts, fake_moodle, workdir):
    section_picture = add_picture(fake_moodle, '16/course/section/2/section.png', b'section')
    post_picture = add_picture(fake_moodle, POST_PICTURE, b'post')
    page_picture = add_picture(fake_moodle, '24/mod_page/content/0/figure.png', b'page')
    add_picture(fake_moodle, LABEL_PICTURE, b'label')
    listed = {'filename': 'figure.png', 'filepath': '/', 'fileurl': page_picture, 'filesize': 4, 'timemodified': 1}
    set_course(
        fake_moodle,
        label(fake_moodle, LABEL_PICTURE),
        label(fake_moodle, LABEL_PICTURE, module_id=502),
        set_forum(fake_moodle, f'<img src="{post_picture}">'),
        set_page(fake_moodle, f'<img src="{page_picture.replace("/content/0/", "/content/7/")}">', [listed]),
        summary=f'<img src="{section_picture}">',
    )

    (_, failed), downloads = downloads_of(fake_moodle, lambda: sync(*config_and_opts))
    (second_changes, _), second_downloads = downloads_of(fake_moodle, lambda: sync(*config_and_opts))

    assert failed == []
    assert sorted(downloads) == sorted(fake_moodle.files)
    assert pictures(workdir) == {
        'Linear Algebra/Week 1/banner.png': b'label',
        'Linear Algebra/Week 1/section.png': b'section',
        'Linear Algebra/Week 1/Questions/23-11-14 Task 3/sketch.png': b'post',
        'Linear Algebra/Week 1/Notes/figure.png': b'page',
    }
    texts = [path.read_text(encoding='utf-8') for path in workdir.rglob('*') if path.suffix in ('.md', '.html')]
    assert len(texts) == 5
    assert not any('pluginfile.php' in text for text in texts)
    assert changed_files(second_changes) == []
    assert second_downloads == []


@pytest.mark.parametrize('attribute', ['src="{}"', "href='{}'", 'poster="{}"', 'data="{}"'])
@pytest.mark.parametrize('site', ['{base}', '/'])
def test_every_kind_of_reference_is_found(config_and_opts, fake_moodle, workdir, attribute, site):
    add_picture(fake_moodle, LABEL_PICTURE)
    address = f'{site.format(base=fake_moodle.base_url)}pluginfile.php/{LABEL_PICTURE}'
    set_course(fake_moodle, label(fake_moodle, text=f'<video {attribute.format(address)}></video>'))

    sync(*config_and_opts)

    assert pictures(workdir) == {'Linear Algebra/Week 1/banner.png': b'picture'}


def test_page_shows_a_file_of_a_page_in_another_course(config_and_opts, fake_moodle, workdir):
    picture = add_picture(fake_moodle, '99/mod_page/content/0/last-year.png')
    set_course(fake_moodle, set_page(fake_moodle, f'<img src="{picture}">'))

    sync(*config_and_opts)

    assert pictures(workdir) == {'Linear Algebra/Week 1/Notes/last-year.png': b'picture'}


@pytest.mark.parametrize(
    'options',
    [{}, {'download_descriptions': True}, {'download_links_in_descriptions': True}],
)
def test_embedded_files_follow_the_options_of_their_text(workdir, fake_moodle, options):
    add_picture(fake_moodle, LABEL_PICTURE)
    post_picture = add_picture(fake_moodle, POST_PICTURE)
    forum = set_forum(fake_moodle, f'<img src="{post_picture}">')
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE), forum)

    sync(*load_configured(workdir, fake_moodle, download_forums=True, **options))

    names = {name.rpartition('/')[2] for name in pictures(workdir)}
    assert names == ({'sketch.png', 'banner.png'} if options else {'sketch.png'})


@pytest.mark.parametrize('deleted', [0, 1])
@pytest.mark.parametrize(
    ('name', 'old_name', 'content'),
    [
        ('banner.png', 'banner_old.png', b'{"error": "A required parameter (token) was missing"}'),
        ('banner.png.desktop', 'banner.png_old.desktop', b'[Desktop Entry]'),
    ],
)
def test_link_of_an_older_version_is_replaced_by_the_file(
    config_and_opts, fake_moodle, workdir, name, old_name, content, deleted
):
    add_picture(fake_moodle, LABEL_PICTURE)
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    address = f'{fake_moodle.base_url}pluginfile.php/{LABEL_PICTURE}'
    store_link(*config_and_opts, workdir, address, name, content, deleted=deleted)

    changes, _ = sync(*config_and_opts)
    second_changes, _ = sync(*config_and_opts)

    folder = 'Linear Algebra/Week 1'
    assert pictures(workdir) == {f'{folder}/banner.png': b'picture', f'{folder}/{old_name}': content}
    assert not any(file.deleted for file in changed_files(changes))
    assert changed_files(second_changes) == []
    old_files = changed_files(StateRecorder(*config_and_opts).get_old_files())
    assert [file.saved_to for file in old_files] == [str(workdir / folder / old_name)]


def test_shortcut_to_a_moodle_page_from_an_older_version_stays_without_a_message(config_and_opts, fake_moodle, workdir):
    page = f'{fake_moodle.base_url}mod/page/view.php?id=9'
    icon = f'{fake_moodle.base_url}theme/image.php/boost/core/1/f/pdf'
    set_course(fake_moodle, label(fake_moodle, text=f'<a href="{page}"><img src="{icon}">Page</a>'))
    shortcut = store_link(*config_and_opts, workdir, page, 'page.desktop', b'[Desktop Entry]')

    changes, _ = sync(*config_and_opts)

    assert [file.content_type for file in changed_files(changes)] == ['description']
    assert [path.name for path in workdir.rglob('*.desktop')] == [shortcut.name]


def test_file_of_an_old_forum_post_is_not_downloaded_again_for_a_label(config_and_opts, fake_moodle, workdir):
    path = '33/mod_forum/attachment/3/hint.png'
    attachment = {'filename': 'hint.png', 'filepath': '/', 'url': add_picture(fake_moodle, path), 'filesize': 7}
    set_course(fake_moodle, set_forum(fake_moodle, 'See the hint', [attachment]), label(fake_moodle, path))

    sync(*config_and_opts)
    changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []
    assert list(pictures(workdir)) == ['Linear Algebra/Week 1/Questions/23-11-14 Task 3/hint.png']


def test_missing_picture_is_no_news_and_arrives_when_the_teacher_uploads_it(config_and_opts, fake_moodle, workdir):
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    database = StateRecorder(*config_and_opts)

    _, failed = sync(*config_and_opts)
    _, failed_again = sync(*config_and_opts)
    requests = [request for request in fake_moodle.requests if LABEL_PICTURE in request]
    reported = changed_files(database.changes_to_notify())
    add_picture(fake_moodle, LABEL_PICTURE)
    sync(*config_and_opts)

    assert failed == failed_again == []
    assert len(requests) == 2
    assert [file.content_type for file in reported] == ['description']
    assert pictures(workdir) == {'Linear Algebra/Week 1/banner.png': b'picture'}


def test_missing_picture_that_leaves_the_text_is_no_news(config_and_opts, fake_moodle):
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    sync(*config_and_opts)
    set_course(fake_moodle, label(fake_moodle, text='No picture'))

    changes, _ = sync(*config_and_opts)

    assert [(file.content_type, file.deleted) for file in changed_files(changes)] == [('description', False)]


def test_old_link_keeps_its_name_while_the_picture_is_missing(config_and_opts, fake_moodle, workdir):
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    address = f'{fake_moodle.base_url}pluginfile.php/{LABEL_PICTURE}'
    store_link(*config_and_opts, workdir, address, 'banner.png.desktop', b'[Desktop Entry]')
    database = StateRecorder(*config_and_opts)
    database.notified(database.changes_to_notify())

    sync(*config_and_opts)

    assert pictures(workdir) == {'Linear Algebra/Week 1/banner.png.desktop': b'[Desktop Entry]'}
    assert [file.content_type for file in changed_files(database.changes_to_notify())] == ['description']
    add_picture(fake_moodle, LABEL_PICTURE)
    sync(*config_and_opts)
    (old_file,) = changed_files(database.get_old_files())
    assert Path(old_file.saved_to).read_bytes() == b'[Desktop Entry]'


def test_file_arrives_although_its_first_place_is_filtered(workdir, fake_moodle):
    picture = add_picture(fake_moodle, LABEL_PICTURE)
    add_picture(fake_moodle, '18/mod_label/intro/b.png', b'b')
    listed_url = add_picture(fake_moodle, '40/mod_folder/content/0/c.png', b'c')
    listed = {'type': 'file', 'filename': 'c.png', 'filepath': '/', 'fileurl': listed_url, 'filesize': 1}
    resource = {'id': 801, 'name': 'C', 'modname': 'resource', 'contents': [listed]}
    set_course(
        fake_moodle,
        label(fake_moodle, LABEL_PICTURE, '18/mod_label/intro/b.png'),
        resource,
        second_section=[
            label(fake_moodle, '18/mod_label/intro/b.png', '40/mod_folder/content/0/c.png', module_id=502),
            set_page(fake_moodle, f'<img src="{picture}">'),
        ],
    )
    options = {'options_of_courses': {'101': {'excluded_sections': [11]}}, 'download_descriptions': True}
    config, opts = load_configured(workdir, fake_moodle, **options)

    sync(config, opts)
    changes, _ = sync(config, opts)

    folder = 'Linear Algebra/Week 2'
    assert pictures(workdir) == {
        f'{folder}/Notes/banner.png': b'picture',
        f'{folder}/b.png': b'b',
        f'{folder}/c.png': b'c',
    }
    assert changed_files(changes) == []


def test_page_has_its_picture_although_descriptions_are_off(workdir, fake_moodle):
    picture = add_picture(fake_moodle, LABEL_PICTURE)
    page = set_page(fake_moodle, f'<img src="{picture}">')
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE), page)

    sync(*load_configured(workdir, fake_moodle))

    assert pictures(workdir) == {'Linear Algebra/Week 1/Notes/banner.png': b'picture'}


def test_file_arrives_although_the_user_always_skips_its_first_place(workdir, fake_moodle):
    add_picture(fake_moodle, LABEL_PICTURE)
    set_course(
        fake_moodle,
        label(fake_moodle, LABEL_PICTURE),
        second_section=[label(fake_moodle, LABEL_PICTURE, module_id=502)],
    )
    skipped = ['101::501::embedded_file::/::banner.png']

    sync(*load_configured(workdir, fake_moodle, download_descriptions=True, always_skip_files=skipped))

    assert pictures(workdir) == {'Linear Algebra/Week 2/banner.png': b'picture'}


def test_link_to_another_moodle_in_a_folder_of_the_same_host_stays_a_link(config_and_opts, fake_moodle, workdir):
    path = '17/course/section/2/plan.png'
    add_picture(fake_moodle, path, b'wrong plan')
    address = f'{fake_moodle.base_url}archive2023/pluginfile.php/{path}'
    set_course(fake_moodle, label(fake_moodle, text=f'<img src="{address}">'))

    changes, _ = sync(*config_and_opts)

    assert fake_moodle.downloads == []
    (link,) = [file for file in changed_files(changes) if file.content_type != 'description']
    assert (link.content_type, link.content_fileurl, link.module_modname) == (
        'description-url',
        address,
        'url-description-label',
    )


@pytest.mark.parametrize(
    ('tag', 'name'),
    [
        ('<img src="{}Prof\'s%20plan.png">', "Prof's plan.png"),
        ('<img src="{}a b.png">', 'a b.png'),
        ('<IMG SRC="{}a%20b.png">', 'a b.png'),
        ("<img src = '{}a%20b.png'>", 'a b.png'),
        ('<img src={}a%20b.png>', 'a b.png'),
        ('<table background="{}a%20b.png">', 'a b.png'),
    ],
)
def test_address_is_read_like_a_browser_reads_it(config_and_opts, fake_moodle, workdir, tag, name):
    folder = '17/mod_label/intro/'
    add_picture(fake_moodle, folder + name)
    set_course(fake_moodle, label(fake_moodle, text=tag.format(f'{fake_moodle.base_url}pluginfile.php/{folder}')))

    sync(*config_and_opts)

    assert [path.name for path in workdir.rglob('*.png')] == [name]


@pytest.mark.parametrize('deleted', [0, 1])
def test_file_that_an_older_version_downloaded_with_the_token_is_taken_over(
    config_and_opts, fake_moodle, workdir, deleted
):
    add_picture(fake_moodle, LABEL_PICTURE)
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    address = f'{fake_moodle.base_url}webservice/pluginfile.php/{LABEL_PICTURE}'
    modname = 'index_mod-description-label'
    path = store_link(*config_and_opts, workdir, address, 'banner.png', b'picture', modname, deleted=deleted)

    changes, _ = sync(*config_and_opts)
    second_changes, _ = sync(*config_and_opts)

    assert fake_moodle.downloads == []
    assert pictures(workdir) == {'Linear Algebra/Week 1/banner.png': b'picture'}
    assert [file.content_type for file in changed_files(changes)] == ['description']
    assert changed_files(second_changes) == []
    assert 'pluginfile.php' not in (path.parent / 'Label 501.md').read_text(encoding='utf-8')


def test_error_message_that_an_older_version_saved_with_the_token_is_replaced(config_and_opts, fake_moodle, workdir):
    add_picture(fake_moodle, LABEL_PICTURE)
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    address = f'{fake_moodle.base_url}webservice/pluginfile.php/{LABEL_PICTURE}'
    error = b'{"error": "Can not find data record", "errorcode": "invalidrecord"}'
    store_link(*config_and_opts, workdir, address, 'banner.png', error, 'index_mod-description-label')

    sync(*config_and_opts)

    assert pictures(workdir) == {
        'Linear Algebra/Week 1/banner.png': b'picture',
        'Linear Algebra/Week 1/banner_old.png': error,
    }


def test_all_old_links_to_one_file_become_old_versions(config_and_opts, fake_moodle, workdir):
    add_picture(fake_moodle, LABEL_PICTURE)
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    address = f'{fake_moodle.base_url}pluginfile.php/{LABEL_PICTURE}'
    for number in (1, 2, 3):
        store_link(*config_and_opts, workdir, address, f'{number}.png.desktop', b'link', module_id=500 + number)

    changes, _ = sync(*config_and_opts)
    second_changes, _ = sync(*config_and_opts)

    assert not any(file.deleted for file in changed_files(changes))
    assert changed_files(second_changes) == []
    old_files = changed_files(StateRecorder(*config_and_opts).get_old_files())
    assert len({file.saved_to for file in old_files}) == 3
    assert all(Path(file.saved_to).read_bytes() == b'link' for file in old_files)


def test_file_above_the_size_limit_arrives_after_the_limit_was_raised(config_and_opts, fake_moodle, workdir):
    config, opts = config_and_opts
    add_picture(fake_moodle, LABEL_PICTURE, b'x' * 5000)
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    config.set_property('max_file_size', 1000)

    _, failed = sync(config, opts)
    limited = pictures(workdir)
    config.set_property('max_file_size', 0)
    sync(config, opts)

    assert failed == []
    assert limited == {}
    assert len(pictures(workdir)['Linear Algebra/Week 1/banner.png']) == 5000


def test_picture_of_an_old_post_stays_when_another_discussion_shows_it(config_and_opts, fake_moodle, workdir):
    picture = add_picture(fake_moodle, POST_PICTURE)
    set_course(fake_moodle, set_forum(fake_moodle, f'<img src="{picture}">'))
    sync(*config_and_opts)
    before = pictures(workdir)
    set_course(fake_moodle, set_forum(fake_moodle, f'<img src="{picture}">', subject='Task 4', created=1_700_100_000))

    changes, _ = sync(*config_and_opts)

    assert pictures(workdir) == before
    assert [file.content_type for file in changed_files(changes)] == ['description']


def test_another_picture_is_downloaded_and_not_confused_with_the_removed_one(config_and_opts, fake_moodle, workdir):
    add_picture(fake_moodle, LABEL_PICTURE, b'old')
    add_picture(fake_moodle, '18/mod_label/intro/new.png', b'new')
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    sync(*config_and_opts)
    set_course(fake_moodle, label(fake_moodle, '18/mod_label/intro/new.png'))

    sync(*config_and_opts)

    folder = 'Linear Algebra/Week 1'
    assert pictures(workdir) == {f'{folder}/banner.png': b'old', f'{folder}/new.png': b'new'}


def test_picture_moves_with_its_section(config_and_opts, fake_moodle, workdir):
    add_picture(fake_moodle, LABEL_PICTURE)
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE))
    sync(*config_and_opts)
    set_course(fake_moodle, label(fake_moodle, LABEL_PICTURE), section_name='Vectors')

    _, downloads = downloads_of(fake_moodle, lambda: sync(*config_and_opts))

    assert downloads == []
    assert pictures(workdir) == {'Linear Algebra/Vectors/banner.png': b'picture'}


@pytest.mark.parametrize(
    'address',
    [
        '{base}pluginfile.php/../other/pluginfile.php/1/a/b/c.png',
        '{base}pluginfile.php/%2e%2e/%2E%2E/other/1/a/b/c.png',
        '{base}pluginfile.php?file=/../../other/1/a/b/c.png',
        '{base}webservice/rest/server.php?wsfunction=core_message_send_instant_messages',
        'http://127.0.0.1:{port}/pluginfile.php/1/a/b/c.png',
    ],
)
def test_token_is_sent_only_for_files_of_the_site(workdir, fake_moodle, address):
    port = fake_moodle.domain.partition(':')[2]
    set_course(
        fake_moodle, label(fake_moodle, text=f'<img src="{address.format(base=fake_moodle.base_url, port=port)}">')
    )
    config, opts = load_configured(
        workdir, fake_moodle, download_links_in_descriptions=True, download_linked_files=True
    )

    sync(config, opts)

    assert not any(re.search(f'token={TOKEN}', request) for request in fake_moodle.requests)
