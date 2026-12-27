"""A path that is still in use is recognised in every spelling."""

import os
import sys

import pytest

from moodle_dl.path_identity import PathsInUse


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'Course').mkdir()
    (tmp_path / 'Course' / 'notes.pdf').write_bytes(b'notes')
    (tmp_path / 'Course' / 'notes_old.pdf').write_bytes(b'old')
    return tmp_path


def spellings(folder):
    return [
        'Course/notes.pdf',
        './Course/../Course/notes.pdf',
        str(folder / 'Course' / 'notes.pdf'),
        '\\\\?\\' + str(folder / 'Course' / 'notes.pdf'),
        'COURSE/Notes.PDF',
    ]


@pytest.mark.parametrize('stored', range(5))
@pytest.mark.parametrize('asked', range(5))
def test_every_spelling_of_a_path_is_in_use(folder, stored, asked):
    paths = PathsInUse([spellings(folder)[stored]])

    assert paths.contain(spellings(folder)[asked])
    assert not paths.contain(str(folder / 'Course' / 'notes_old.pdf'))


def test_relative_path_of_a_run_in_another_folder_is_in_use(folder, monkeypatch):
    (folder / 'elsewhere').mkdir()
    monkeypatch.chdir(folder / 'elsewhere')

    assert PathsInUse(['Course/notes.pdf']).contain(str(folder / 'Course' / 'notes.pdf'))
    assert PathsInUse(['../Course/notes.pdf']).contain(str(folder / 'Course' / 'notes.pdf'))


@pytest.mark.skipif(sys.platform == 'win32', reason='Links need a special right on Windows')
def test_links_lead_to_the_file_in_use(folder):
    (folder / 'linked').symlink_to(folder / 'Course')
    (folder / 'other name.pdf').symlink_to(folder / 'Course' / 'notes.pdf')

    assert PathsInUse(['linked/notes.pdf']).contain('Course/notes.pdf')
    assert PathsInUse([str(folder / 'other name.pdf')]).contain('Course/notes.pdf')


def test_paths_that_no_system_can_open_are_no_error():
    assert not PathsInUse(['', 'a\0b']).contain(os.path.join('x', 'y'))


def test_file_of_a_container_or_another_computer_is_in_use(folder):
    here = folder / 'Course' / 'Week 1' / 'notes.pdf'
    here.parent.mkdir()
    here.write_bytes(b'notes')

    for elsewhere in ('/files', 'E:\\moodle', '\\\\server\\share'):
        separator = '\\' if '\\' in elsewhere else '/'
        path = separator.join([elsewhere, 'Course', 'Week 1', 'notes.pdf'])
        assert PathsInUse([path]).contain(str(here))
        assert not PathsInUse([path]).contain(str(here.with_name('notes_old.pdf')))


@pytest.mark.skipif(sys.platform != 'linux', reason='The file system does not tell upper and lower case apart')
def test_two_files_on_this_disk_are_told_apart_by_their_ids(folder):
    (folder / 'Course' / 'Notes.PDF').write_bytes(b'other')

    assert not PathsInUse([str(folder / 'Course' / 'notes.pdf')]).contain(str(folder / 'Course' / 'Notes.PDF'))


def test_drive_without_file_ids_does_not_make_every_file_used(folder, monkeypatch):
    stat = os.stat

    def stat_without_id(path, **options):
        found = list(stat(path, **options))
        found[1] = 0
        return os.stat_result(found)

    monkeypatch.setattr(os, 'stat', stat_without_id)
    paths = PathsInUse([str(folder / 'Course' / 'notes.pdf')])

    assert paths.contain('Course/notes.pdf')
    assert not paths.contain(str(folder / 'Course' / 'notes_old.pdf'))


def test_file_of_a_course_without_folders_is_in_use(folder):
    here = str(folder / 'Course' / 'notes.pdf')

    assert PathsInUse(['/files/Course/notes.pdf']).contain(here)


def test_same_path_is_in_use_also_if_the_drive_gives_it_another_id(folder):
    path = folder / 'Course' / 'notes.pdf'
    paths = PathsInUse([str(path)])
    (folder / 'Course' / 'notes_old.pdf').replace(path)

    assert paths.contain(str(path))


def test_both_forms_of_an_umlaut_are_the_same(folder):
    assert PathsInUse(['/files/\u00dcbung/notes.pdf']).contain('/home/U\u0308bung/notes.pdf')
