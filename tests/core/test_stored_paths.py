"""Which file on disk belongs to a database entry, and when nothing can tell."""

import os

import pytest

from moodle_dl.downloader.stored_paths import PreviousPlace, StoredPaths, is_same_folder
from moodle_dl.types import File

MODIFIED = 1_700_000_000
SLIDES = b'slides'
DOWNLOADS = '/downloads'


class FakeDatabase:
    def __init__(self, *entries):
        self.entries = list(entries)

    def get_current_entries(self):
        return self.entries


def entry(file_id, saved_to, url='https://e/a', modname='resource', **fields):
    values = {'time_stamp': 1, 'content_filesize': len(SLIDES), 'content_timemodified': MODIFIED, **fields}
    return File(
        file_id=file_id,
        module_id=file_id,
        section_name='Week 1',
        section_id=1,
        module_name='Slides',
        content_filepath='/',
        content_filename='slides.pdf',
        content_fileurl=url,
        module_modname=modname,
        content_type='file',
        content_isexternalfile=False,
        saved_to=str(saved_to),
        **values,
    )


def moved(old_file):
    file = entry(None, '', old_file.content_fileurl, old_file.module_modname, moved=1)
    file.old_file = old_file
    return file


def write(path, content=SLIDES, modified=MODIFIED):
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (modified, modified))
    return path


@pytest.fixture
def old_path(tmp_path):
    return tmp_path / 'Week 1' / 'slides.pdf'


@pytest.fixture
def new_path(tmp_path):
    return tmp_path / 'Week 2' / 'slides.pdf'


def test_untouched_file_at_the_old_path_wins_over_one_at_the_new_path(old_path, new_path):
    write(old_path)
    write(new_path)
    old_file = entry(1, old_path)

    place = StoredPaths(FakeDatabase(old_file), DOWNLOADS).claim_previous_place(moved(old_file), str(new_path))

    assert place == PreviousPlace(str(old_path), str(old_path))


@pytest.mark.parametrize(('size', 'is_used'), [(len(SLIDES) - 1, False), (len(SLIDES) + 1, True)])
def test_file_that_can_be_incomplete_is_not_used_if_the_moved_one_can_be_at_the_new_path(
    old_path, new_path, size, is_used
):
    write(old_path, b'x' * size, MODIFIED + 100)
    write(new_path, b'slides with notes', MODIFIED + 200)
    old_file = entry(1, old_path)

    place = StoredPaths(FakeDatabase(old_file), DOWNLOADS).claim_previous_place(moved(old_file), str(new_path))

    assert place.current_path == (str(old_path) if is_used else '')


@pytest.mark.parametrize('new_path_is_stored', [False, True])
def test_shortened_file_is_used_if_no_other_file_can_be_the_moved_one(old_path, new_path, new_path_is_stored):
    write(old_path, b'x', MODIFIED + 100)
    old_file = entry(1, old_path)
    entries = [old_file]
    if new_path_is_stored:
        write(new_path, b'another file', MODIFIED + 200)
        entries.append(entry(2, new_path, 'https://e/b'))

    place = StoredPaths(FakeDatabase(*entries), DOWNLOADS).claim_previous_place(moved(old_file), str(new_path))

    assert place.current_path == str(old_path)


def test_size_of_a_wrong_type_raises_nothing(old_path, new_path):
    write(old_path, b'x', MODIFIED + 100)
    write(new_path, b'slides with notes', MODIFIED + 200)
    old_file = entry(1, old_path)
    file = moved(old_file)
    file.content_filesize = 'many'

    place = StoredPaths(FakeDatabase(old_file), DOWNLOADS).claim_previous_place(file, str(new_path))

    assert place.current_path == str(old_path)


def test_file_that_two_entries_of_one_address_share_stays(old_path):
    write(old_path)
    first, second = entry(1, old_path, modname='url'), entry(2, old_path, modname='url')

    place = StoredPaths(FakeDatabase(first, second), DOWNLOADS).claim_previous_place(moved(first), None)

    assert place == PreviousPlace(current_path=str(old_path), is_shared=True)


def test_file_that_entries_of_different_addresses_share_is_not_used(old_path):
    write(old_path)
    first, second = entry(1, old_path), entry(2, old_path, 'https://e/b')

    place = StoredPaths(FakeDatabase(first, second), DOWNLOADS).claim_previous_place(moved(first), None)

    assert place == PreviousPlace(is_shared=True)


@pytest.mark.parametrize(('deleted_id', 'is_shared'), [(1, False), (3, True)])
def test_only_a_deleted_entry_that_is_older_leaves_the_file(old_path, deleted_id, is_shared):
    write(old_path)
    old_file = entry(2, old_path)
    database = FakeDatabase(old_file, entry(deleted_id, old_path, 'https://e/b', deleted=1))

    place = StoredPaths(database, DOWNLOADS).claim_previous_place(moved(old_file), None)

    assert place.is_shared == is_shared


def test_two_files_of_one_run_do_not_get_the_same_file(tmp_path, new_path):
    write(new_path)
    first, second = entry(1, tmp_path / 'Week 1' / 'slides.pdf'), entry(2, tmp_path / 'Week 3' / 'slides.pdf')
    stored_paths = StoredPaths(FakeDatabase(first, second), str(tmp_path.parent))

    places = [stored_paths.claim_previous_place(moved(file), str(new_path)).current_path for file in (first, second)]

    assert places == [str(new_path), '']


def test_file_on_a_drive_that_is_not_there_is_out_of_reach(tmp_path, monkeypatch):
    def is_missing(path, **_):
        raise FileNotFoundError(path)

    stored_paths = StoredPaths(FakeDatabase(), str(tmp_path))
    monkeypatch.setattr(os, 'stat', is_missing)
    monkeypatch.setattr(os.path, 'lexists', lambda _path: False)

    assert stored_paths.is_out_of_reach(str(tmp_path / 'Course' / 'slides.pdf'), 1)


def test_other_spelling_of_a_folder_is_the_same_path(tmp_path, old_path):
    write(old_path)
    other_spelling = tmp_path / 'week 1'
    if not other_spelling.exists():
        # On a file system that tells upper and lower case apart, a link stands in for the other spelling.
        other_spelling.symlink_to(old_path.parent, target_is_directory=True)
    first, second = entry(1, old_path), entry(2, other_spelling / 'slides.pdf', 'https://e/b')

    place = StoredPaths(FakeDatabase(first, second), DOWNLOADS).claim_previous_place(moved(first), None)

    assert place.is_shared


def test_folders_without_a_file_id_are_told_apart_by_name(tmp_path, monkeypatch):
    first, second = tmp_path / 'Week 1', tmp_path / 'Week 2'
    first.mkdir()
    second.mkdir()
    stat = os.stat

    def stat_without_file_id(path, **options):
        found = stat(path, **options)
        return os.stat_result((found.st_mode, 0, *found[2:]))

    monkeypatch.setattr(os, 'stat', stat_without_file_id)

    assert is_same_folder(str(first), str(first))
    assert not is_same_folder(str(first), str(second))
