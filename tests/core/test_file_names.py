"""
Names of files, folders and entries stay as they are in the archives of the users. Another name would move a folder,
download a file again or bring back a file that the user has skipped.
"""

import json
import re
import sys
import time
from pathlib import Path

import pytest

from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync
from moodle_dl.moodle.always_skip import always_skip_key
from tests.conftest import load_configured
from tests.core.test_error_answers import save_error_texts_like_older_versions
from tests.core.test_missing_files import ALL_OPTIONS, add_every_activity
from tests.fake_forum import CREATED
from tests.fake_moodle import file_error, resource_module, section

EXPECTED = json.loads((Path(__file__).parent.parent / 'fixtures' / 'file_names.json').read_text('utf-8'))
SPECIAL, LONG = 'special', 'long'
FILLER = 'ü课x'
KEYS_OF_NAMES = ('name', 'fullname', 'title', 'subject', 'filename')
# Names that Moodle itself chooses
FIXED_NAMES = ('structure', 'index.html')
FUNCTIONS_WITHOUT_NAMES = ('core_course_check_updates', 'core_webservice_get_site_info')

pytestmark = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='each system cuts long names elsewhere')


def make_difficult(name: str, kind: str) -> str:
    stem, dot, extension = name.partition('.')
    if kind == LONG:
        return f'{stem} {FILLER * 60}{dot}{extension}'
    return f'{stem} "\u00dcb"  3/4: \u00f6? <1\xad2> & [%] \N{BOOKS} \uff11\u2026 {dot}{extension}'


def with_difficult_names(answer, kind: str):
    if isinstance(answer, list):
        return [with_difficult_names(item, kind) for item in answer]
    if not isinstance(answer, dict):
        return answer
    result = {}
    for key, value in answer.items():
        if key in KEYS_OF_NAMES and isinstance(value, str) and value not in FIXED_NAMES:
            result[key] = make_difficult(value, kind)
        elif key == 'content' and str(value).startswith('['):
            # The table of contents of a book
            result[key] = json.dumps(with_difficult_names(json.loads(value), kind))
        else:
            result[key] = with_difficult_names(value, kind)
    return result


def add_file(site, number, filename, module_id=None, modname='resource'):
    url = site.add_file(f'80/mod_{modname}/content/{number}/{number}.pdf', b'%PDF')
    module = resource_module(module_id or 800 + number, f'{modname} {number}', url, filename, 4, number)
    return {**module, 'modname': modname}


def add_what_has_no_option(site):
    "Files, folders, pages, links and texts, a public course, and the submissions that only a teacher sees"
    folder = add_file(site, 1, 'plan.pdf', modname='folder')
    folder['contents'][0]['filepath'] = '/Tag 1: Einf\u00fchrung/B?/'
    link = {'type': 'url', 'filename': 'Link', 'filepath': '/', 'fileurl': 'https://example.com/a', 'timemodified': 1}
    modules = site.course_contents[101][0]['modules']
    modules += [
        folder,
        {'id': 802, 'name': 'Page', 'modname': 'page'},
        add_file(site, 3, 'slides.pdf'),
        {'id': 810, 'name': 'Link', 'modname': 'url', 'contents': [link]},
        {'id': 811, 'name': 'Label', 'modname': 'label', 'description': '<a href="https://example.com/b">b</a>'},
    ]
    site.ws['mod_folder_get_folders_by_courses'] = {
        'folders': [{'id': 1, 'course': 101, 'coursemodule': 801, 'name': 'Material', 'intro': 'Read this'}]
    }
    page = {'id': 1, 'course': 101, 'coursemodule': 802, 'name': 'Page', 'content': '<p>Text</p>', 'timemodified': 1}
    site.ws['mod_page_get_pages_by_courses'] = {
        'pages': [{**page, 'contentfiles': add_file(site, 2, 'page.pdf')['contents']}]
    }
    site.course_contents[101][0]['summary'] = '<p>Welcome</p>'
    read_posts = site.ws['mod_forum_get_discussion_posts']
    reply = {'id': 7, 'parentid': 1, 'author': {'fullname': 'Zoe'}, 'message': 'Yes', 'timecreated': CREATED}
    site.ws['mod_forum_get_discussion_posts'] = lambda form: {'posts': [*read_posts(form)['posts'], reply]}
    site.add_course(102, 'Analysis', [section(21, 'Limits', [add_file(site, 4, 'flat.pdf')])])
    site.course_contents[103] = [section(31, 'Rules', [add_file(site, 5, 'public.pdf')])]
    site.ws['core_course_get_courses_by_field'] = {'courses': [{'id': 103, 'fullname': 'Public', 'visible': 1}]}

    def plugins(number):
        address = site.add_file(f'81/assignsubmission_file/submission_files/{number}/work.pdf', b'%PDF')
        files = [{'filename': 'work.pdf', 'filepath': '/', 'fileurl': address}]
        return [{'type': 'file', 'fileareas': [{'area': 'submission_files', 'files': files}]}]

    site.ws['mod_assign_get_submissions'] = lambda _form: {
        'assignments': [
            {
                'assignmentid': 3,
                'submissions': [{'userid': 8, 'plugins': plugins(1)}, {'groupid': 6, 'plugins': plugins(2)}],
            }
        ]
    }
    site.ws['core_enrol_get_enrolled_users'] = [
        {'id': 8, 'fullname': 'Ada'},
        {'id': 9, 'fullname': 'Emil', 'groups': [{'id': 6, 'name': 'Team'}]},
    ]


@pytest.fixture(params=[SPECIAL, LONG])
def kind(request):
    return request.param


@pytest.fixture
def site(fake_moodle, kind, monkeypatch):
    add_every_activity(fake_moodle)
    add_what_has_no_option(fake_moodle)
    for function, answer in fake_moodle.ws.items():
        if function not in FUNCTIONS_WITHOUT_NAMES:
            fake_moodle.ws[function] = lambda form, answer=answer: with_difficult_names(
                json.loads(json.dumps(answer(form) if callable(answer) else answer)), kind
            )
    # The names of events hold the local time.
    with monkeypatch.context() as patch:
        patch.setenv('TZ', 'UTC')
        time.tzset()
        yield fake_moodle
    time.tzset()


def make_session(folder, site, kind, restricted, **options) -> Session:
    own_name = {'overwrite_name_with': make_difficult('Own', kind), 'create_directory_structure': False}
    config, opts = load_configured(
        folder,
        site,
        **ALL_OPTIONS,
        write_desktop_link=True,
        download_public_course_ids=[103],
        options_of_courses={'102': own_name},
        restricted_filenames=restricted,
        **options,
    )
    return Session(opts, config)


def shorten(text: str, folder: Path, site) -> str:
    "The number of letters stands in place of the filler, so that a name that is cut elsewhere can be seen."
    text = text.replace(f'{folder}/', '').replace(site.base_url, 'http://moodle/')
    return re.sub(f'(?:{FILLER})+|(?:u_x)+', lambda filler: f'<{len(filler[0])}>', text)


def run(session, folder, site) -> dict:
    "@return: What the user has afterwards, and what was requested for it"
    site.downloads.clear()
    assert sync(session, RunControl(), []) == []
    with session.open_database()._transaction() as cursor:
        cursor.execute(
            """SELECT course_fullname, section_name, module_name, module_modname, content_type, content_filepath,
            content_filename, saved_to, modified, moved, deleted FROM files ORDER BY file_id"""
        )
        entries = [' | '.join(map(str, row)) for row in cursor.fetchall()]
    keys = {
        always_skip_key(course.id, file)
        for course in session.open_database().get_stored_files()
        for file in course.files
    }
    files = {str(path) for path in folder.glob('*/**/*') if path.is_file()}
    lines = {'files': files, 'entries': entries, 'keys': keys, 'downloads': site.downloads}
    return {name: sorted(shorten(line, folder, site) for line in group) for name, group in lines.items()}


@pytest.mark.parametrize('restricted', [False, True])
def test_names_of_a_new_archive(site, workdir, kind, restricted):
    session = make_session(workdir, site, kind, restricted)

    first = run(session, workdir, site)
    second = run(session, workdir, site)

    assert first == EXPECTED[f'{kind}, {restricted}']
    assert second == {**first, 'downloads': []}


def test_names_after_the_option_was_switched_on(site, workdir, kind):
    run(make_session(workdir, site, kind, False), workdir, site)
    session = make_session(workdir, site, kind, True)
    modules = site.course_contents[101][0]['modules']
    modules.append(add_file(site, 6, 'new.pdf'))
    [replaced] = [module['contents'][0] for module in modules if module['name'] == 'resource 3']
    replaced.update(filesize=5, timemodified=7)

    first = run(session, workdir, site)
    second = run(session, workdir, site)

    assert first == EXPECTED[f'{kind}, switched on later']
    assert second == {**first, 'downloads': []}


@pytest.mark.parametrize('restricted', [False, True])
def test_names_of_files_that_only_become_known(site, workdir, kind, restricted):
    session = make_session(workdir, site, kind, restricted)
    session.opts.without_downloading_files = True

    assert run(session, workdir, site) == EXPECTED[f'{kind}, {restricted}, only known']


@pytest.mark.parametrize('restricted', [False, True])
@pytest.mark.parametrize('kind', [SPECIAL], indirect=True)
def test_files_that_were_skipped_for_ever_stay_skipped(site, workdir, kind, restricted):
    known_keys = EXPECTED[f'{kind}, {restricted}']['keys']
    session = make_session(workdir, site, kind, restricted, always_skip_files=known_keys)

    assert run(session, workdir, site) == {'files': [], 'entries': [], 'keys': [], 'downloads': []}


@pytest.mark.parametrize('restricted', [False, True])
@pytest.mark.parametrize('refused', ['33/mod_forum/attachment/1/1.pdf', '80/mod_resource/content/3/3.pdf'])
def test_a_file_that_arrives_later_has_the_same_name(site, workdir, kind, restricted, refused):
    session = make_session(workdir, site, kind, restricted)
    site.file_errors[refused] = file_error('nopermissions')
    [_failed] = sync(session, RunControl(), [])
    site.file_errors.clear()

    later = run(session, workdir, site)

    assert later['downloads'] == [f'/webservice/pluginfile.php/{refused}']
    for group in ('files', 'keys'):
        assert later[group] == EXPECTED[f'{kind}, {restricted}'][group]


@pytest.mark.parametrize('restricted', [False, True])
def test_a_repaired_file_has_the_same_name(site, workdir, kind, restricted):
    session = make_session(workdir, site, kind, restricted)
    first = run(session, workdir, site)
    save_error_texts_like_older_versions((session.config, session.opts), workdir, 'slides*.pdf')

    repaired = run(session, workdir, site)

    assert repaired['downloads'] == ['/webservice/pluginfile.php/80/mod_resource/content/3/3.pdf']
    [old_version] = set(repaired['files']) - set(first['files'])
    assert '_old' in old_version
    assert set(first['files']) < set(repaired['files'])


@pytest.mark.parametrize('kind', [SPECIAL], indirect=True)
def test_messages_after_the_option_was_switched_on_have_the_new_names_of_courses(site, workdir, kind):
    run(make_session(workdir, site, kind, False), workdir, site)
    database = make_session(workdir, site, kind, True).open_database()
    with database._transaction() as cursor:
        cursor.execute('UPDATE files SET notified = 0')

    names = [course.fullname for course in database.changes_to_notify()]

    assert len(names) == 3
    assert all(name.isascii() for name in names)
