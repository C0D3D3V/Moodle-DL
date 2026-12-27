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
        str(folder / 'COURSE' / 'Notes.PDF'),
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
