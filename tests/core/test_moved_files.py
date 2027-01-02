"""A file that moved on Moodle moves once on disk, and only a file that is gone from its old place has moved."""

import asyncio
import errno
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from moodle_dl.core.sync import find_changes
from moodle_dl.database import StateRecorder, StoredMove
from moodle_dl.downloader import local_links
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.downloader.local_links import join_moves
from moodle_dl.file_comparison import CourseComparison
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import File, MovedFile
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import resource_module, section

MODIFIED = 1_700_000_000


def resource(site, module_id, content=b'slides', filename='slides.pdf', timemodified=MODIFIED, listed_size=None):
    url = site.add_file(f'{module_id + 1000}/mod_resource/content/1/{filename}', content)
    size = len(content) if listed_size is None else listed_size
    return resource_module(module_id, 'Slides', url, filename, size, timemodified)


def url_activity(module_id, name, url, timemodified=MODIFIED):
    module = resource_module(module_id, name, url, name, 0, timemodified)
    module['modname'] = 'url'
    module['contents'][0]['type'] = 'url'
    return module


def folder(site, module_id, files):
    "A folder activity. The keys of files are paths like /week1/slides.pdf"
    contents = []
    for path, content in files.items():
        filepath, _, filename = path.rpartition('/')
        url = site.add_file(f'{module_id + 1000}/mod_folder/content/1{path}', content)
        contents.append(
            {**resource_module(0, '', url, filename, len(content), MODIFIED)['contents'][0], 'filepath': filepath + '/'}
        )
    site.ws['mod_folder_get_folders_by_courses'] = {
        'folders': [{'id': 1, 'coursemodule': module_id, 'course': 101, 'name': 'Material'}]
    }
    return {'id': module_id, 'name': 'Material', 'modname': 'folder', 'contents': contents}


def description_with_link(module_id, modname, url):
    return {'id': module_id, 'name': 'Hint', 'modname': modname, 'description': f'<a href="{url}">x</a>'}


def set_course(site, **modules_of_sections):
    "The keys are section names with _ instead of spaces."
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(
        101,
        'Linear Algebra',
        [
            section(10 + number, name.replace('_', ' '), modules, number)
            for number, (name, modules) in enumerate(modules_of_sections.items())
        ],
    )


def files_on_disk(workdir):
    root = workdir / 'Linear Algebra'
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob('*') if path.is_file()}


def stored_paths(config, opts):
    root = Path(config.get_download_path()) / 'Linear Algebra'
    stored = changed_files(StateRecorder(config, opts).get_stored_files())
    return sorted(Path(file.saved_to).relative_to(root).as_posix() for file in stored)


def pending_notifications(config, opts):
    database = StateRecorder(config, opts)
    changes = database.changes_to_notify()
    database.notified(changes)
    return changed_files(changes)


def fetch_changes(config, opts):
    return asyncio.run(find_changes(MoodleService(config, opts), StateRecorder(config, opts)))


def assert_next_syncs_do_nothing(config, opts, site):
    pending_notifications(config, opts)
    downloads = len(site.downloads)
    for _ in range(2):
        changes, failed = sync(config, opts)
        assert (changed_files(changes), failed) == ([], [])
    assert pending_notifications(config, opts) == []
    assert len(site.downloads) == downloads


def test_renamed_section_moves_its_files_once(configured, fake_moodle, workdir):
    config, opts = configured
    modules = [resource(fake_moodle, 501), resource(fake_moodle, 502, b'notes', 'notes.pdf')]
    set_course(fake_moodle, Week_1=modules)
    sync(config, opts)
    pending_notifications(config, opts)
    set_course(fake_moodle, Introduction=modules)

    _, failed = sync(config, opts)

    assert failed == []
    assert files_on_disk(workdir) == {'Introduction/slides.pdf': b'slides', 'Introduction/notes.pdf': b'notes'}
    assert stored_paths(config, opts) == ['Introduction/notes.pdf', 'Introduction/slides.pdf']
    reported = pending_notifications(config, opts)
    assert [
        (file.moved, Path(file.saved_to).parent.name, Path(file.new_file.saved_to).parent.name) for file in reported
    ] == [(True, 'Week 1', 'Introduction')] * 2
    assert len(fake_moodle.downloads) == 2
    assert_next_syncs_do_nothing(config, opts, fake_moodle)


def test_file_of_the_same_size_and_time_as_an_existing_one_is_downloaded(configured, fake_moodle, workdir):
    config, opts = configured
    first = resource(fake_moodle, 501, b'first!', 'a.pdf')
    second = resource(fake_moodle, 502, b'second', 'b.pdf')
    set_course(fake_moodle, Week_1=[first])
    sync(config, opts)
    pending_notifications(config, opts)
    set_course(fake_moodle, Week_1=[first, second])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/a.pdf': b'first!', 'Week 1/b.pdf': b'second'}
    assert [file.content_filename for file in pending_notifications(config, opts)] == ['b.pdf']
    assert_next_syncs_do_nothing(config, opts, fake_moodle)


def test_file_removed_from_the_database_is_downloaded_again_next_to_a_similar_one(configured, fake_moodle, workdir):
    config, opts = configured
    set_course(
        fake_moodle,
        Week_1=[resource(fake_moodle, 501, b'first!', 'a.pdf'), resource(fake_moodle, 502, b'second', 'b.pdf')],
    )
    sync(config, opts)
    database = StateRecorder(config, opts)
    database.batch_delete_files_from_db(
        [file for file in changed_files(database.get_stored_files()) if file.content_filename == 'b.pdf']
    )
    (workdir / 'Linear Algebra' / 'Week 1' / 'b.pdf').unlink()

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/a.pdf': b'first!', 'Week 1/b.pdf': b'second'}


def test_new_file_takes_the_old_place_of_a_moved_one(configured, fake_moodle, workdir):
    config, opts = configured
    old, new = resource(fake_moodle, 501, b'old'), resource(fake_moodle, 502, b'new')
    set_course(fake_moodle, Week_1=[old], Week_2=[])
    sync(config, opts)
    set_course(fake_moodle, Week_1=[new], Week_2=[old])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'new', 'Week 2/slides.pdf': b'old'}
    assert_next_syncs_do_nothing(config, opts, fake_moodle)
    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'new', 'Week 2/slides.pdf': b'old'}


def test_new_file_takes_the_old_place_one_sync_after_the_move(configured, fake_moodle, workdir):
    config, opts = configured
    old, new = resource(fake_moodle, 501, b'old'), resource(fake_moodle, 502, b'new slides')
    for week_1, week_2 in (([old], []), ([], [old]), ([new], [old])):
        set_course(fake_moodle, Week_1=week_1, Week_2=week_2)
        sync(config, opts)

    assert_next_syncs_do_nothing(config, opts, fake_moodle)
    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'new slides', 'Week 2/slides.pdf': b'old'}


def test_each_file_of_a_renamed_section_keeps_its_content(configured, fake_moodle, workdir):
    config, opts = configured
    contents = [b'red  ', b'green', b'blue ']
    modules = [resource(fake_moodle, 501 + n, content, f'{n}.pdf') for n, content in enumerate(contents)]
    set_course(fake_moodle, Week_1=modules)
    sync(config, opts)
    set_course(fake_moodle, Introduction=modules[::-1])

    sync(config, opts)

    assert files_on_disk(workdir) == {f'Introduction/{n}.pdf': content for n, content in enumerate(contents)}


def test_file_in_a_new_activity_is_moved_if_only_one_can_be_meant(configured, fake_moodle, workdir):
    config, opts = configured
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501)], Week_2=[])
    sync(config, opts)
    set_course(fake_moodle, Week_1=[], Week_2=[resource(fake_moodle, 601)])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 2/slides.pdf': b'slides'}
    assert len(fake_moodle.downloads) == 1


def test_similar_files_in_new_activities_are_downloaded_instead_of_guessed(configured, fake_moodle, workdir):
    config, opts = configured
    set_course(
        fake_moodle, Week_1=[resource(fake_moodle, 501, b'red  ')], Week_2=[resource(fake_moodle, 502, b'green')]
    )
    sync(config, opts)
    set_course(
        fake_moodle, Week_3=[resource(fake_moodle, 602, b'green')], Week_4=[resource(fake_moodle, 601, b'red  ')]
    )

    sync(config, opts)

    assert files_on_disk(workdir) == {
        'Week 1/slides.pdf': b'red  ',
        'Week 2/slides.pdf': b'green',
        'Week 3/slides.pdf': b'green',
        'Week 4/slides.pdf': b'red  ',
    }


def test_new_file_with_another_name_and_activity_does_not_replace_a_removed_one(configured, fake_moodle, workdir):
    config, opts = configured
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501, b'first!', 'a.pdf')])
    sync(config, opts)
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 502, b'second', 'b.pdf')])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/a.pdf': b'first!', 'Week 1/b.pdf': b'second'}


def test_link_to_another_address_does_not_replace_a_removed_one(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, write_url_link=True)
    set_course(fake_moodle, Week_1=[url_activity(501, 'Link', 'https://example.invalid/a')], Week_2=[])
    sync(config, opts)
    set_course(fake_moodle, Week_1=[], Week_2=[url_activity(502, 'Link', 'https://example.invalid/b')])

    sync(config, opts)

    assert b'example.invalid/b' in files_on_disk(workdir)['Week 2/Link.url']


@pytest.mark.parametrize(('restricted', 'name'), [(False, 'L\u00f6sung 1'), (True, 'Losung_1')])
def test_moved_link_keeps_its_extension_and_all_its_shortcuts(workdir, fake_moodle, restricted, name):
    options = {'write_url_link': True, 'write_desktop_link': True, 'restricted_filenames': restricted}
    config, opts = load_configured(workdir, fake_moodle, **options)
    link = url_activity(501, 'L\u00f6sung 1', 'https://example.invalid/a')
    set_course(fake_moodle, Week_1=[link])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[link])

    sync(config, opts)

    files = sorted(path.relative_to(workdir).parts[1:] for path in workdir.glob('*/*/*'))
    assert files == [('Introduction', f'{name}.desktop'), ('Introduction', f'{name}.url')]
    assert_next_syncs_do_nothing(config, opts, fake_moodle)


def test_file_moved_within_a_folder_activity_is_moved_on_disk(configured, fake_moodle, workdir):
    config, opts = configured
    set_course(fake_moodle, Week_1=[folder(fake_moodle, 501, {'/a/x.pdf': b'x', '/a/y.pdf': b'yy'})])
    sync(config, opts)
    set_course(fake_moodle, Week_1=[folder(fake_moodle, 501, {'/b/x.pdf': b'x', '/a/y.pdf': b'yy'})])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/Material/b/x.pdf': b'x', 'Week 1/Material/a/y.pdf': b'yy'}
    assert len(fake_moodle.downloads) == 2


def test_file_stays_in_place_if_the_section_is_not_part_of_its_path(workdir, fake_moodle):
    options = {'101': {'create_directory_structure': False}}
    config, opts = load_configured(workdir, fake_moodle, options_of_courses=options)
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    pending_notifications(config, opts)
    set_course(fake_moodle, Introduction=[slides])

    sync(config, opts)

    assert files_on_disk(workdir) == {'slides.pdf': b'slides'}
    assert pending_notifications(config, opts) == []
    assert_next_syncs_do_nothing(config, opts, fake_moodle)


def test_move_keeps_the_time_of_a_file_the_student_changed(configured, fake_moodle, workdir):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    path = workdir / 'Linear Algebra' / 'Week 1' / 'slides.pdf'
    path.write_bytes(b'slides with notes')
    os.utime(path, (MODIFIED + 500, MODIFIED + 500))
    set_course(fake_moodle, Introduction=[slides])

    sync(config, opts)

    moved = workdir / 'Linear Algebra' / 'Introduction' / 'slides.pdf'
    assert (moved.read_bytes(), int(moved.stat().st_mtime)) == (b'slides with notes', MODIFIED + 500)


def test_file_of_the_student_at_the_new_path_is_not_overwritten(configured, fake_moodle, workdir):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    own_file = workdir / 'Linear Algebra' / 'Introduction' / 'slides.pdf'
    own_file.parent.mkdir()
    own_file.write_bytes(b'my own')
    set_course(fake_moodle, Introduction=[slides])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Introduction/slides.pdf': b'my own', 'Introduction/slides_01.pdf': b'slides'}
    assert_next_syncs_do_nothing(config, opts, fake_moodle)


def test_moved_file_is_not_offered_as_an_old_copy(configured, fake_moodle, workdir):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    for name in ('Week_1', 'Introduction'):
        set_course(fake_moodle, **{name: [slides]})
        sync(config, opts)
    (workdir / 'Linear Algebra' / 'Week 1' / 'slides.pdf').write_bytes(b'my own')

    assert StateRecorder(config, opts).get_old_files() == []


def test_blocked_move_is_reported_and_done_in_the_next_sync(configured, fake_moodle, workdir, monkeypatch):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[slides])

    def fail(_source, _target):
        raise PermissionError('the file is open in another program')

    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', fail)
        _, failed = sync(config, opts)
    files_after_the_error = files_on_disk(workdir)
    sync(config, opts)

    assert len(failed) == 1
    assert files_after_the_error == {'Week 1/slides.pdf': b'slides'}
    assert files_on_disk(workdir) == {'Introduction/slides.pdf': b'slides'}


# Archives of older versions: a moved file has its old path in the database


def move_like_an_older_version(workdir, old_section, new_section):
    course = workdir / 'Linear Algebra'
    (course / new_section).mkdir(exist_ok=True)
    (course / old_section / 'slides.pdf').rename(course / new_section / 'slides.pdf')


def test_file_an_older_version_moved_is_found_at_its_new_path(configured, fake_moodle, workdir):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[slides])
    move_like_an_older_version(workdir, 'Week 1', 'Introduction')

    sync(config, opts)

    assert files_on_disk(workdir) == {'Introduction/slides.pdf': b'slides'}
    assert stored_paths(config, opts) == ['Introduction/slides.pdf']
    assert_next_syncs_do_nothing(config, opts, fake_moodle)


def test_files_an_older_version_moved_to_the_same_name_are_not_mixed_up(configured, fake_moodle, workdir):
    config, opts = configured
    red, blue = resource(fake_moodle, 501, b'red '), resource(fake_moodle, 502, b'blue')
    set_course(fake_moodle, Week_1=[red, blue])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[red, blue])
    course = workdir / 'Linear Algebra'
    (course / 'Introduction').mkdir()
    (course / 'Week 1' / 'slides_01.pdf').rename(course / 'Introduction' / 'slides.pdf')
    (course / 'Week 1' / 'slides.pdf').rename(course / 'Introduction' / 'slides_01.pdf')

    sync(config, opts)

    stored = changed_files(StateRecorder(config, opts).get_stored_files())
    contents = {file.module_id: Path(file.saved_to).read_bytes() for file in stored}
    assert contents == {501: b'red ', 502: b'blue'}


def test_another_file_at_the_new_path_is_not_taken_for_the_moved_one(configured, fake_moodle, workdir):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[slides])
    move_like_an_older_version(workdir, 'Week 1', 'Introduction')
    (workdir / 'Linear Algebra' / 'Introduction' / 'slides.pdf').write_bytes(b'my own')

    sync(config, opts)

    assert files_on_disk(workdir) == {'Introduction/slides.pdf': b'my own', 'Introduction/slides_01.pdf': b'slides'}


def test_new_file_at_the_old_path_is_not_moved_for_an_outdated_entry(configured, fake_moodle, workdir):
    config, opts = configured
    old, new = resource(fake_moodle, 501, b'old'), resource(fake_moodle, 502, b'new')
    set_course(fake_moodle, Week_1=[old])
    sync(config, opts)
    move_like_an_older_version(workdir, 'Week 1', 'Week 2')
    # The entry of the moved file is not compared with its new place yet, so it stays as an older version left it.
    set_course(fake_moodle, Week_1=[old, new])
    sync(config, opts)
    assert stored_paths(config, opts) == ['Week 1/slides.pdf'] * 2
    set_course(fake_moodle, Week_1=[new], Week_2=[old])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'new', 'Week 2/slides.pdf': b'old'}
    assert_next_syncs_do_nothing(config, opts, fake_moodle)


def test_database_without_the_table_of_moves_is_extended(configured, fake_moodle, workdir):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    connection = sqlite3.connect(StateRecorder(config, opts).db_file)
    connection.execute('DROP TABLE moves_with_outdated_links')
    connection.execute('DROP TABLE documents_with_updated_links')
    connection.commit()
    connection.close()
    set_course(fake_moodle, Introduction=[slides])

    _, failed = sync(config, opts)

    assert failed == []
    assert stored_paths(config, opts) == ['Introduction/slides.pdf']


def test_marking_as_downloaded_keeps_the_path_of_a_moved_file(configured, fake_moodle, workdir):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    pending_notifications(config, opts)
    set_course(fake_moodle, Introduction=[slides])

    asyncio.run(FakeDownloadService(fetch_changes(config, opts), config, opts, StateRecorder(config, opts)).run())

    assert stored_paths(config, opts) == ['Week 1/slides.pdf']
    assert_next_syncs_do_nothing(config, opts, fake_moodle)
    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'slides'}


# Links in descriptions


@pytest.mark.parametrize('modnames', [('label', 'label'), ('label', 'choice')])
def test_link_in_several_descriptions_is_downloaded_once(workdir, fake_moodle, modnames):
    config, opts = load_configured(workdir, fake_moodle, download_links_in_descriptions=True, write_url_link=True)
    modules = [description_with_link(501 + n, name, 'https://example.invalid/') for n, name in enumerate(modnames)]
    set_course(fake_moodle, Week_1=modules)
    sync(config, opts)

    assert_next_syncs_do_nothing(config, opts, fake_moodle)
    assert len([name for name in files_on_disk(workdir) if name.endswith('.url')]) == 1


# Relative links in saved pages after an interrupted run


def set_page_with_slides(site, page_section, slides_section):
    content = b'slides'
    slides = resource(site, 502, content)
    link = f'<a href="{site.base_url}pluginfile.php/1502/mod_resource/content/9/slides.pdf">Slides</a>'
    page = {'id': 1, 'coursemodule': 501, 'course': 101, 'name': 'Notes', 'content': link, 'timemodified': MODIFIED}
    site.ws['mod_page_get_pages_by_courses'] = lambda _form: {'pages': [dict(page)]}
    sections = {page_section: [], slides_section: []}
    sections[page_section].append({'id': 501, 'name': 'Notes', 'modname': 'page'})
    sections[slides_section].append(slides)
    set_course(site, **sections)


def interrupted_sync(config, opts, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(DownloadService, '_link_documents_to_local_files', lambda _service: None)
        sync(config, opts)


def test_links_follow_moves_of_interrupted_runs(configured, fake_moodle, workdir, monkeypatch):
    config, opts = configured
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_1')
    sync(config, opts)
    for slides_section in ('Week_2', 'Week_3'):
        set_page_with_slides(fake_moodle, 'Week_1', slides_section)
        interrupted_sync(config, opts, monkeypatch)

    sync(config, opts)

    (page,) = workdir.rglob('Notes.html')
    assert '"../../Week%203/slides.pdf"' in page.read_text(encoding='utf-8')
    assert StateRecorder(config, opts).get_moves_with_outdated_links() == []


def test_link_follows_a_moved_file_that_the_student_had_removed(configured, fake_moodle, workdir):
    config, opts = configured
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_2')
    sync(config, opts)
    (workdir / 'Linear Algebra' / 'Week 2' / 'slides.pdf').unlink()
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_3')

    sync(config, opts)

    (page,) = workdir.rglob('Notes.html')
    assert '"../../Week%203/slides.pdf"' in page.read_text(encoding='utf-8')


@pytest.mark.parametrize(
    ('moves', 'expected'),
    [
        ([('a', 'b'), ('b', 'c')], {'a': 'c'}),
        ([('a', 'b'), ('b', 'a'), ('a', 'c')], {'a': 'c'}),
        # Another file took the place of the first one and then moved too.
        ([('a', 'b'), ('a', 'c')], {'a': 'b'}),
        ([('a', 'b'), ('c', 'a')], {'a': 'b', 'c': 'a'}),
        ([('a', 'b'), ('c', 'a'), ('a', 'd')], {'a': 'b', 'c': 'd'}),
    ],
)
def test_moves_are_joined_per_file(moves, expected):
    joined = join_moves([StoredMove(number, f'/{old}', f'/{new}') for number, (old, new) in enumerate(moves)])

    absolute = os.path.abspath
    assert joined == {absolute(f'/{old}'): absolute(f'/{new}') for old, new in expected.items()}


def set_page_and_new_slides(site):
    "The slides moved to Week 2, other ones with the same name are in Week 1, and the page links to both."
    set_page_with_slides(site, 'Week_1', 'Week_2')
    new = resource(site, 503, b'new slides')
    site.course_contents[101][0]['modules'].append(new)
    links = ''.join(
        f'<a href="{site.base_url}pluginfile.php/{context}/mod_resource/content/9/slides.pdf">x</a>'
        for context in (1502, 1503)
    )
    page = {
        'id': 1,
        'coursemodule': 501,
        'course': 101,
        'name': 'Notes',
        'content': links,
        'timemodified': MODIFIED + 1,
    }
    site.ws['mod_page_get_pages_by_courses'] = lambda _form: {'pages': [dict(page)]}


def test_links_are_not_moved_twice_if_a_run_is_killed_before_the_moves_are_forgotten(
    configured, fake_moodle, workdir, monkeypatch
):
    config, opts = configured
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_1')
    sync(config, opts)
    set_page_and_new_slides(fake_moodle)

    def killed(*_):
        raise RuntimeError('killed')

    with monkeypatch.context() as patch:
        patch.setattr(StateRecorder, 'forget_moves_with_outdated_links', killed)
        sync(config, opts)

    sync(config, opts)

    (page,) = (path for path in workdir.rglob('Notes.html'))
    text = page.read_text(encoding='utf-8')
    assert [target in text for target in ('"../../Week%202/slides.pdf"', '"../slides.pdf"')] == [True, True]
    assert StateRecorder(config, opts).get_moves_with_outdated_links() == []


def test_page_that_could_not_be_written_gets_its_links_later(configured, fake_moodle, workdir, monkeypatch):
    config, opts = configured
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_1')
    sync(config, opts)

    def fail(_path, _content):
        raise PermissionError('the page is open in another program')

    with monkeypatch.context() as patch:
        patch.setattr(local_links, '_replace_content', fail)
        for slides_section in ('Week_2', 'Week_3'):
            set_page_with_slides(fake_moodle, 'Week_1', slides_section)
            sync(config, opts)
    assert len(StateRecorder(config, opts).get_moves_with_outdated_links()) == 2

    sync(config, opts)

    (page,) = workdir.rglob('Notes.html')
    assert '"../../Week%203/slides.pdf"' in page.read_text(encoding='utf-8')
    assert StateRecorder(config, opts).get_moves_with_outdated_links() == []


def test_state_of_the_links_follows_a_moved_document(configured, fake_moodle, workdir):
    database = StateRecorder(*configured)
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    old_path = str(workdir / 'Linear Algebra' / 'Week 1' / 'slides.pdf')
    database.store_updated_links([old_path], 7)
    set_course(fake_moodle, Introduction=[slides])

    changes = fetch_changes(config, opts)
    (moved,) = changed_files(changes)
    moved.saved_to = '/new/slides.pdf'
    database.store_updated_links([moved.saved_to], 3)
    database.save_file(moved, 101, 'Linear Algebra', MovedFile(old_path, moved.saved_to))

    assert database.get_last_moves_known_to_documents() == {'/new/slides.pdf': 7}


# Paths that several entries name


@pytest.mark.parametrize('is_stored_by_an_older_version', [False, True])
def test_entry_deleted_on_moodle_does_not_block_the_path_of_a_newer_one(
    configured, fake_moodle, workdir, is_stored_by_an_older_version
):
    config, opts = configured
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501, b'old')])
    sync(config, opts)
    (workdir / 'Linear Algebra' / 'Week 1' / 'slides.pdf').unlink()
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 502, b'newer')])
    sync(config, opts)
    if is_stored_by_an_older_version:
        with sqlite3.connect(StateRecorder(config, opts).db_file) as connection:
            connection.execute('UPDATE files SET time_stamp = 0')
        connection.close()
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 502, b'newest one', timemodified=MODIFIED + 9)])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'newest one', 'Week 1/slides_old.pdf': b'newer'}


def test_entry_marked_as_downloaded_does_not_take_the_file_of_a_deleted_one(configured, fake_moodle, workdir):
    config, opts = configured
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501, b'old')])
    sync(config, opts)
    new = resource(fake_moodle, 502, b'newer')
    set_course(fake_moodle, Week_1=[new])
    asyncio.run(FakeDownloadService(fetch_changes(config, opts), config, opts, StateRecorder(config, opts)).run())
    set_course(fake_moodle, Week_2=[new])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'old', 'Week 2/slides.pdf': b'newer'}


def test_changed_file_whose_path_two_entries_share_is_not_renamed(configured, fake_moodle, workdir):
    config, opts = configured
    first, second = resource(fake_moodle, 501, b'red'), resource(fake_moodle, 502, b'green')
    set_course(fake_moodle, Week_1=[first])
    sync(config, opts)
    set_course(fake_moodle, Week_1=[first, second])
    asyncio.run(FakeDownloadService(fetch_changes(config, opts), config, opts, StateRecorder(config, opts)).run())
    set_course(fake_moodle, Week_1=[first, resource(fake_moodle, 502, b'dark green', timemodified=MODIFIED + 9)])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'red', 'Week 1/slides_01.pdf': b'dark green'}


def share_file_of_first_entry(config, opts):
    "As if two activities had the same address, for which yt-dlp saves only one file."
    connection = sqlite3.connect(StateRecorder(config, opts).db_file)
    connection.execute(
        """UPDATE files SET (saved_to, content_fileurl) =
        (SELECT saved_to, content_fileurl FROM files WHERE module_id = 501) WHERE module_id = 502"""
    )
    connection.commit()
    connection.close()


def test_moved_file_that_another_entry_needs_too_stays(configured, fake_moodle, workdir):
    config, opts = configured
    first, second = resource(fake_moodle, 501), resource(fake_moodle, 502)
    set_course(fake_moodle, Week_1=[first, second], Week_2=[])
    sync(config, opts)
    (workdir / 'Linear Algebra' / 'Week 1' / 'slides_01.pdf').unlink()
    share_file_of_first_entry(config, opts)
    set_course(fake_moodle, Week_1=[second], Week_2=[first])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'slides'}
    assert stored_paths(config, opts) == ['Week 1/slides.pdf'] * 2


def test_changed_file_that_another_entry_needs_too_is_not_renamed(configured, fake_moodle, workdir):
    config, opts = configured
    first, second = resource(fake_moodle, 501), resource(fake_moodle, 502)
    set_course(fake_moodle, Week_1=[first, second])
    sync(config, opts)
    (workdir / 'Linear Algebra' / 'Week 1' / 'slides_01.pdf').unlink()
    share_file_of_first_entry(config, opts)
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501, b'new slides', timemodified=MODIFIED + 9), second])

    sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'slides', 'Week 1/slides_01.pdf': b'new slides'}


# Interrupted runs and other states on disk


def test_part_of_another_file_at_the_old_path_is_not_taken_for_the_moved_one(configured, fake_moodle, workdir):
    config, opts = configured
    old, new = resource(fake_moodle, 501, b'old slides'), resource(fake_moodle, 502, b'new slides, longer')
    set_course(fake_moodle, Week_1=[old])
    sync(config, opts)
    move_like_an_older_version(workdir, 'Week 1', 'Week 2')
    (workdir / 'Linear Algebra' / 'Week 1' / 'slides.pdf').write_bytes(b'new sli')
    set_course(fake_moodle, Week_1=[new], Week_2=[old])

    sync(config, opts)

    assert stored_paths(config, opts) == ['Week 1/slides_01.pdf', 'Week 2/slides.pdf']
    assert files_on_disk(workdir) == {
        'Week 1/slides.pdf': b'new sli',
        'Week 1/slides_01.pdf': b'new slides, longer',
        'Week 2/slides.pdf': b'old slides',
    }


def test_file_without_an_extension_that_an_older_version_moved_is_found(configured, fake_moodle, workdir):
    config, opts = configured
    makefile = resource(fake_moodle, 501, filename='Makefile')
    set_course(fake_moodle, Week_1=[makefile])
    sync(config, opts)
    ((name, _),) = files_on_disk(workdir).items()
    set_course(fake_moodle, Introduction=[makefile])
    course = workdir / 'Linear Algebra'
    (course / 'Introduction').mkdir()
    (course / name).rename(course / name.replace('Week 1', 'Introduction'))

    sync(config, opts)

    assert files_on_disk(workdir) == {name.replace('Week 1', 'Introduction'): b'slides'}


def test_generated_page_that_an_older_version_moved_is_found(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, download_quizzes=True)
    fake_moodle.ws['mod_quiz_get_quizzes_by_courses'] = {
        'quizzes': [{'id': 1, 'coursemodule': 501, 'course': 101, 'name': 'Test'}]
    }
    fake_moodle.ws['mod_quiz_get_user_attempts'] = {
        'attempts': [{'id': 1, 'quiz': 1, 'state': 'finished', 'timemodified': MODIFIED}]
    }
    fake_moodle.ws['mod_quiz_get_attempt_review'] = {'questions': [{'html': '<p>1 + 1</p>'}]}
    quiz = {'id': 501, 'name': 'Test', 'modname': 'quiz'}
    set_course(fake_moodle, Week_1=[quiz])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[quiz])
    (workdir / 'Linear Algebra' / 'Week 1').rename(workdir / 'Linear Algebra' / 'Introduction')

    sync(config, opts)

    assert list(files_on_disk(workdir)) == stored_paths(config, opts)
    assert len(stored_paths(config, opts)) == 1


def test_new_spelling_of_the_same_folder_renames_nothing(configured, fake_moodle, workdir):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, week_1=[slides])
    sync(config, opts)
    pending_notifications(config, opts)
    folder = workdir / 'Linear Algebra'
    if not (folder / 'Week 1').exists():
        # On a file system that tells upper and lower case apart, a link stands in for the other spelling.
        (folder / 'Week 1').symlink_to(folder / 'week 1', target_is_directory=True)
    set_course(fake_moodle, Week_1=[slides])

    sync(config, opts)

    assert [path.name for path in (folder / 'week 1').iterdir()] == ['slides.pdf']
    assert pending_notifications(config, opts) == []


@pytest.mark.parametrize('can_remove_the_old_file', [True, False])
def test_move_to_another_drive_copies_the_file(configured, fake_moodle, workdir, monkeypatch, can_remove_the_old_file):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[slides])

    def is_another_drive(*_):
        raise OSError(errno.EXDEV, 'Invalid cross-device link')

    def fail(_path):
        raise PermissionError('read only folder')

    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', is_another_drive)
        if not can_remove_the_old_file:
            patch.setattr(os, 'remove', fail)
        _, failed = sync(config, opts)

    assert failed == []
    assert stored_paths(config, opts) == ['Introduction/slides.pdf']
    old_files = {} if can_remove_the_old_file else {'Week 1/slides.pdf': b'slides'}
    assert files_on_disk(workdir) == {'Introduction/slides.pdf': b'slides', **old_files}
    (moved,) = workdir.rglob('Introduction/slides.pdf')
    assert int(moved.stat().st_mtime) == MODIFIED
    assert_next_syncs_do_nothing(config, opts, fake_moodle)


def test_copy_on_another_drive_is_on_disk_before_the_old_file_is_removed(configured, fake_moodle, workdir, monkeypatch):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[slides])
    old_path = workdir / 'Linear Algebra' / 'Week 1' / 'slides.pdf'
    old_file_existed = []
    fsync = os.fsync

    def is_another_drive(*_):
        raise OSError(errno.EXDEV, 'Invalid cross-device link')

    def record_fsync(descriptor):
        old_file_existed.append(old_path.exists())
        fsync(descriptor)

    monkeypatch.setattr(os, 'replace', is_another_drive)
    monkeypatch.setattr(os, 'fsync', record_fsync)

    sync(config, opts)

    assert old_file_existed == [True]
    assert not old_path.exists()


@pytest.mark.parametrize(('error', 'is_moved'), [(errno.EINVAL, True), (errno.ENOTSUP, True), (errno.EIO, False)])
def test_file_moves_to_a_drive_that_can_not_flush(configured, fake_moodle, workdir, monkeypatch, error, is_moved):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[slides])

    def is_another_drive(*_):
        raise OSError(errno.EXDEV, 'Invalid cross-device link')

    def fail(_descriptor):
        raise OSError(error, 'can not flush')

    monkeypatch.setattr(os, 'replace', is_another_drive)
    monkeypatch.setattr(os, 'fsync', fail)

    sync(config, opts)

    section_name = 'Introduction' if is_moved else 'Week 1'
    assert files_on_disk(workdir) == {f'{section_name}/slides.pdf': b'slides'}


def test_hard_link_at_the_new_path_does_not_keep_the_file_in_its_old_folder(configured, fake_moodle, workdir):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    folder = workdir / 'Linear Algebra'
    (folder / 'Introduction').mkdir()
    os.link(folder / 'Week 1' / 'slides.pdf', folder / 'Introduction' / 'slides.pdf')
    set_course(fake_moodle, Introduction=[slides])

    sync(config, opts)

    assert stored_paths(config, opts) == ['Introduction/slides_01.pdf']


def test_copy_on_another_drive_is_removed_if_it_can_not_be_stored(configured, fake_moodle, workdir, monkeypatch):
    config, opts = configured
    slides = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[slides])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[slides])

    def is_another_drive(*_):
        raise OSError(errno.EXDEV, 'Invalid cross-device link')

    def is_locked(*_):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(os, 'replace', is_another_drive)
    monkeypatch.setattr(StateRecorder, 'move_file', is_locked)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'slides'}


@pytest.mark.parametrize('size', [None, 'many', -1])
def test_moved_file_with_a_size_of_a_wrong_type_does_not_stop_the_others(configured, fake_moodle, workdir, size):
    config, opts = configured
    good, broken = resource(fake_moodle, 501), resource(fake_moodle, 502, filename='broken.pdf')
    set_course(fake_moodle, Week_1=[good, broken])
    sync(config, opts)
    broken['contents'][0]['filesize'] = size
    set_course(fake_moodle, Introduction=[good, broken])

    sync(config, opts)

    assert 'Introduction/slides.pdf' in files_on_disk(workdir)


# Several links with one name


@pytest.mark.parametrize('moved_id', [501, 502])
def test_moved_link_takes_only_its_own_shortcuts_along(workdir, fake_moodle, moved_id):
    config, opts = load_configured(workdir, fake_moodle, write_url_link=True, write_desktop_link=True)
    links = [
        url_activity(501, 'Link', 'https://example.invalid/ab'),
        url_activity(502, 'Link', 'https://example.invalid/a', MODIFIED + 1),
    ]
    set_course(fake_moodle, Week_1=links, Week_2=[])
    sync(config, opts)
    moved = [link for link in links if link['id'] == moved_id]
    set_course(fake_moodle, Week_1=[link for link in links if link['id'] != moved_id], Week_2=moved)

    sync(config, opts)

    address_line = b'URL=' + moved[0]['contents'][0]['fileurl'].encode()
    files = files_on_disk(workdir)
    assert {name.split('/')[0] for name, text in files.items() if address_line in text.splitlines()} == {'Week 2'}
    assert len(files) == 4
    assert sorted(name for name in files if name.startswith('Week 2')) == ['Week 2/Link.desktop', 'Week 2/Link.url']


def test_all_shortcuts_of_a_link_come_along_whatever_their_numbers_are(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, write_url_link=True, write_desktop_link=True)
    link = url_activity(501, 'Link', 'https://example.invalid/1')
    set_course(fake_moodle, Week_1=[link], Week_2=[])
    sync(config, opts)
    folder = workdir / 'Linear Algebra' / 'Week 1'
    # Two links of one name that are saved at the same time can get such numbers.
    (folder / 'Link.url').rename(folder / 'Link_02.url')
    set_course(fake_moodle, Week_1=[], Week_2=[link])

    sync(config, opts)

    assert sorted(files_on_disk(workdir)) == ['Week 2/Link.desktop', 'Week 2/Link.url']


def test_page_and_text_of_the_same_name_are_told_apart():
    def file(section_name, content_type):
        return File(
            module_id=1,
            section_name=section_name,
            section_id=1,
            module_name='Lesson',
            content_filepath='/',
            content_filename='Lesson intro',
            content_fileurl='',
            content_filesize=0,
            content_timemodified=MODIFIED,
            module_modname='lesson',
            content_type=content_type,
            content_isexternalfile=False,
            file_hash='1',
        )

    stored, moved, text = file('Week 1', 'html'), file('Week 2', 'html'), file('Week 2', 'description')

    comparison = CourseComparison([stored], [moved, text])

    assert comparison.new_place_of(stored) is moved
    assert comparison.is_new(text)


# Pages while the links of another one are outdated


def set_pages_and_slides(site, new_slides=False, version_of_first=0):
    "Two pages link to the slides of both activities. With new_slides, these have the name and place of the first ones."
    old, new = resource(site, 602), resource(site, 603, b'brand new')
    links = ''.join(
        f'<a href="{site.base_url}pluginfile.php/{context}/mod_resource/content/9/slides.pdf">x</a>'
        for context in (1602, 1603)
    )
    versions = {501: version_of_first, 502: 0}
    pages = [
        {
            'id': page_id,
            'coursemodule': page_id,
            'course': 101,
            'name': f'Notes{page_id}',
            'content': links + 'v' * version,
            'timemodified': MODIFIED + version,
        }
        for page_id, version in versions.items()
    ]
    site.ws['mod_page_get_pages_by_courses'] = lambda _form: {'pages': [dict(page) for page in pages]}
    modules = [{'id': page_id, 'name': f'Notes{page_id}', 'modname': 'page'} for page_id in versions]
    if new_slides:
        set_course(site, Week_1=[*modules, new], Week_2=[old])
    else:
        set_course(site, Week_1=[*modules, old], Week_2=[])


@pytest.fixture
def second_page_is_blocked(monkeypatch):
    replace_content = local_links._replace_content

    def replace_unless_blocked(path, content):
        if 'Notes502' in path:
            raise PermissionError('the page is open in another program')
        replace_content(path, content)

    monkeypatch.setattr(local_links, '_replace_content', replace_unless_blocked)


@pytest.mark.parametrize('can_be_renamed', [True, False])
def test_old_version_of_a_page_keeps_its_links_while_another_page_is_blocked(
    configured, fake_moodle, workdir, monkeypatch, second_page_is_blocked, can_be_renamed
):
    config, opts = configured
    set_pages_and_slides(fake_moodle)
    sync(config, opts)
    set_pages_and_slides(fake_moodle, new_slides=True)
    sync(config, opts)
    (page,) = workdir.rglob('Notes501.html')
    text = page.read_text(encoding='utf-8')
    assert '"../slides.pdf"' in text and '"../../Week%202/slides.pdf"' in text
    set_pages_and_slides(fake_moodle, new_slides=True, version_of_first=1)

    def fail(*_):
        raise PermissionError('the page is open in another program')

    with monkeypatch.context() as patch:
        if not can_be_renamed:
            patch.setattr(shutil, 'move', fail)
            patch.setattr(os, 'link', fail)
        sync(config, opts)
    sync(config, opts)

    old_version = page.with_name('Notes501_old.html') if can_be_renamed else page
    assert old_version.read_text(encoding='utf-8') == text


def test_only_the_blocked_page_is_parsed_again(configured, fake_moodle, workdir, monkeypatch, second_page_is_blocked):
    config, opts = configured
    set_pages_and_slides(fake_moodle)
    # This page has no link that the move changes.
    pages = fake_moodle.ws['mod_page_get_pages_by_courses']({})['pages']
    pages[0]['content'] = 'text'
    fake_moodle.ws['mod_page_get_pages_by_courses'] = lambda _form: {'pages': [dict(page) for page in pages]}
    sync(config, opts)
    set_course(
        fake_moodle,
        Week_1=[{'id': page['id'], 'name': page['name'], 'modname': 'page'} for page in pages],
        Week_2=[resource(fake_moodle, 602)],
    )
    sync(config, opts)
    parsed = []
    replace_addresses = local_links.replace_addresses_in_html

    def record(text, new_address):
        parsed.append(text)
        return replace_addresses(text, new_address)

    monkeypatch.setattr(local_links, 'replace_addresses_in_html', record)

    sync(config, opts)

    assert len(parsed) == 1 and parsed[0] != 'text'


def test_write_protected_page_gets_its_links_when_it_can_be_written(configured, fake_moodle, workdir, monkeypatch):
    config, opts = configured
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_1')
    sync(config, opts)
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_2')
    (page,) = workdir.rglob('Notes.html')
    with monkeypatch.context() as patch:
        # Also for root, who can write to every file
        patch.setattr(os, 'access', lambda *_: False)
        sync(config, opts)
    assert '"../slides.pdf"' in page.read_text(encoding='utf-8')

    sync(config, opts)

    assert '"../../Week%202/slides.pdf"' in page.read_text(encoding='utf-8')


def test_page_does_not_change_if_its_state_can_not_be_stored(configured, fake_moodle, workdir, monkeypatch):
    config, opts = configured
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_1')
    sync(config, opts)
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_2')
    (page,) = workdir.rglob('Notes.html')

    def is_locked(*_):
        raise sqlite3.OperationalError('database is locked')

    with monkeypatch.context() as patch:
        patch.setattr(StateRecorder, '_store_updated_links', is_locked)
        sync(config, opts)
    assert '"../slides.pdf"' in page.read_text(encoding='utf-8')

    sync(config, opts)

    assert '"../../Week%202/slides.pdf"' in page.read_text(encoding='utf-8')


def test_page_does_not_change_while_another_program_reads_the_database(configured, fake_moodle, workdir, monkeypatch):
    config, opts = configured
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_1')
    sync(config, opts)
    set_page_with_slides(fake_moodle, 'Week_1', 'Week_2')
    (page,) = workdir.rglob('Notes.html')
    link_documents = DownloadService._link_documents_to_local_files
    connect = sqlite3.connect

    def link_documents_while_reading(service):
        reader = connect(service.database.db_file, check_same_thread=False)
        reader.execute('BEGIN')
        reader.execute('SELECT * FROM files').fetchone()
        link_documents(service)
        reader.close()

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, 'connect', lambda path: connect(path, timeout=0.1))
        patch.setattr(DownloadService, '_link_documents_to_local_files', link_documents_while_reading)
        sync(config, opts)
    assert '"../slides.pdf"' in page.read_text(encoding='utf-8')

    sync(config, opts)

    assert '"../../Week%202/slides.pdf"' in page.read_text(encoding='utf-8')


def test_old_version_does_not_take_over_the_state_of_a_removed_one(configured, fake_moodle, workdir):
    config, opts = configured
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501)])
    sync(config, opts)
    database = StateRecorder(config, opts)
    database.store_updated_links([str(workdir / 'Linear Algebra' / 'Week 1' / 'slides_old.pdf')], 7)
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501, b'new slides', timemodified=MODIFIED + 9)])
    (changed,) = changed_files(fetch_changes(config, opts))
    changed.saved_to = changed.old_file.saved_to
    changed.old_file.saved_to = str(workdir / 'Linear Algebra' / 'Week 1' / 'slides_old.pdf')

    database.save_file(changed, 101, 'Linear Algebra')

    assert database.get_last_moves_known_to_documents() == {}


def test_file_of_the_student_at_the_old_path_of_a_page_is_not_changed(configured, fake_moodle, workdir):
    config, opts = configured
    lesson_time = {'timemodified': MODIFIED}
    quiz = {'id': 501, 'name': 'Test', 'modname': 'quiz'}
    config.set_property('download_quizzes', True)
    fake_moodle.ws['mod_quiz_get_quizzes_by_courses'] = {
        'quizzes': [{'id': 1, 'coursemodule': 501, 'course': 101, 'name': 'Test'}]
    }
    fake_moodle.ws['mod_quiz_get_user_attempts'] = {'attempts': [{'id': 1, 'state': 'finished', **lesson_time}]}
    fake_moodle.ws['mod_quiz_get_attempt_review'] = {'questions': [{'html': '<p>1 + 1</p>'}]}
    slides = resource(fake_moodle, 502)
    set_course(fake_moodle, Week_1=[quiz, slides])
    sync(config, opts)
    (attempt,) = workdir.rglob('*.html')
    set_course(fake_moodle, Introduction=[quiz], Week_1=[slides])
    sync(config, opts)
    assert not attempt.exists()
    own_text = f'<a href="{fake_moodle.base_url}pluginfile.php/1502/mod_resource/content/9/slides.pdf">x</a>'
    attempt.write_text(own_text, encoding='utf-8')

    sync(config, opts)

    assert attempt.read_text(encoding='utf-8') == own_text


def test_renamed_assignment_moves_its_files_and_notifies(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, download_submissions=True)
    url = fake_moodle.add_file('1501/mod_assign/introattachment/0/sheet.pdf', b'assignment sheet')
    intro_file = {
        'filename': 'sheet.pdf',
        'filepath': '/',
        'filesize': len(b'assignment sheet'),
        'fileurl': url,
        'timemodified': MODIFIED,
        'mimetype': 'application/pdf',
    }

    def set_assignment(name):
        fake_moodle.ws['mod_assign_get_assignments'] = {
            'courses': [
                {
                    'id': 101,
                    'assignments': [
                        {
                            'id': 1,
                            'cmid': 501,
                            'course': 101,
                            'name': name,
                            'timemodified': MODIFIED,
                            'intro': '',
                            'introfiles': [],
                            'introattachments': [intro_file],
                        }
                    ],
                }
            ]
        }
        fake_moodle.ws['mod_assign_get_submissions'] = {'assignments': []}
        fake_moodle.ws['mod_assign_get_submission_status'] = {'lastattempt': {}}
        set_course(fake_moodle, Week_1=[{'id': 501, 'name': name, 'modname': 'assign'}])

    set_assignment('Assignment 1')
    sync(config, opts)
    pending_notifications(config, opts)
    assert files_on_disk(workdir) == {'Week 1/Assignment 1/sheet.pdf': b'assignment sheet'}
    downloads = len(fake_moodle.downloads)

    set_assignment('Homework 1')
    _, failed = sync(config, opts)

    assert failed == []
    assert files_on_disk(workdir) == {'Week 1/Homework 1/sheet.pdf': b'assignment sheet'}
    assert stored_paths(config, opts) == ['Week 1/Homework 1/sheet.pdf']
    reported = pending_notifications(config, opts)
    assert [
        (file.moved, Path(file.saved_to).parent.name, Path(file.new_file.saved_to).parent.name) for file in reported
    ] == [(True, 'Assignment 1', 'Homework 1')]
    assert len(fake_moodle.downloads) == downloads
    assert_next_syncs_do_nothing(config, opts, fake_moodle)


def test_renamed_folder_moves_its_files_and_notifies(configured, fake_moodle, workdir):
    config, opts = configured
    activity = folder(fake_moodle, 501, {'/week1/slides.pdf': b'slides'})
    activity['name'] = 'Old Folder'
    fake_moodle.ws['mod_folder_get_folders_by_courses']['folders'][0]['name'] = 'Old Folder'
    set_course(fake_moodle, Week_1=[activity])
    sync(config, opts)
    pending_notifications(config, opts)
    assert files_on_disk(workdir) == {'Week 1/Old Folder/week1/slides.pdf': b'slides'}
    downloads = len(fake_moodle.downloads)

    activity['name'] = 'New Folder'
    fake_moodle.ws['mod_folder_get_folders_by_courses']['folders'][0]['name'] = 'New Folder'
    set_course(fake_moodle, Week_1=[activity])
    _, failed = sync(config, opts)

    assert failed == []
    assert files_on_disk(workdir) == {'Week 1/New Folder/week1/slides.pdf': b'slides'}
    assert stored_paths(config, opts) == ['Week 1/New Folder/week1/slides.pdf']
    reported = pending_notifications(config, opts)
    assert [
        (file.moved, Path(file.saved_to).parent.parent.name, Path(file.new_file.saved_to).parent.parent.name)
        for file in reported
    ] == [(True, 'Old Folder', 'New Folder')]
    assert len(fake_moodle.downloads) == downloads
    assert_next_syncs_do_nothing(config, opts, fake_moodle)
