"""A file that moved on Moodle moves once on disk, and only a file that is gone from its old place has moved."""

import asyncio
import os
import sqlite3
from pathlib import Path

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.downloader import task as task_module
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.downloader.local_links import join_moves
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import MovedFile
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
    return asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts)))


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


def test_moved_link_keeps_its_extension_and_all_its_shortcuts(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, write_url_link=True, write_desktop_link=True)
    link = url_activity(501, 'Link', 'https://example.invalid/a')
    set_course(fake_moodle, Week_1=[link])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[link])

    sync(config, opts)

    assert sorted(files_on_disk(workdir)) == ['Introduction/Link.desktop', 'Introduction/Link.url']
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
        patch.setattr(task_module, '_replace_file', fail)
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

    FakeDownloadService(fetch_changes(config, opts), config, opts, StateRecorder(config, opts)).run()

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
    ],
)
def test_moves_are_joined_per_file(moves, expected):
    joined = join_moves([MovedFile(f'/{old}', f'/{new}') for old, new in moves])

    absolute = os.path.abspath
    assert joined == {absolute(f'/{old}'): absolute(f'/{new}') for old, new in expected.items()}
