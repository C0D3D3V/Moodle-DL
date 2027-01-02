import random
import sys
from pathlib import Path

import pytest

from moodle_dl.file_naming import FileNaming
from moodle_dl.utils import PathTools as PT


@pytest.mark.parametrize(
    'name',
    ['a/b', 'a\\b', 'con:tent', 'what?', 'quote"d', 'pipe|d', 'star*', '<tag>', 'trailing. ', '\x00null'],
)
def test_to_valid_name_strips_characters_invalid_on_any_os(name):
    result = FileNaming(restricted=False).to_valid_name(name, is_file=True)
    assert result
    for forbidden in '/\\:?"|*<>\x00':
        assert forbidden not in result


def test_to_valid_name_keeps_unicode_letters():
    assert (
        FileNaming(restricted=False)
        .to_valid_name('Vorlesung Übung 03 – Lineare Regression', is_file=True)
        .startswith('Vorlesung Übung 03')
    )


def test_to_valid_name_truncates_long_file_names_but_keeps_the_extension():
    result = FileNaming(restricted=False).to_valid_name('x' * 400 + '.pdf', is_file=True, max_length=200)
    assert result.endswith('.pdf')
    assert len(result.encode('utf-8')) <= 255


units_of_platforms = pytest.mark.parametrize(
    ('platform', 'encoding', 'bytes_per_unit'),
    [('linux', 'utf-8', 1), ('freebsd14', 'utf-8', 1), ('win32', 'utf-16-le', 2), ('darwin', 'utf-32-le', 4)],
)


@units_of_platforms
def test_to_valid_name_uses_the_whole_max_length_in_the_units_of_the_platform(
    monkeypatch, platform, encoding, bytes_per_unit
):
    monkeypatch.setattr(sys, 'platform', platform)

    result = FileNaming(restricted=False).to_valid_name('x' * 400 + '.pdf', is_file=True, max_length=200)

    assert len(result.encode(encoding)) == 200 * bytes_per_unit


on_linux = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='only Linux limits names in bytes')


def random_unicode_name(rng):
    "Mixes characters of 1 to 4 UTF-8 bytes, without surrogates, which have no UTF-8 form."
    ranges = [(0x20, 0x7E), (0xA0, 0x7FF), (0x800, 0xD7FF), (0xE000, 0xFFFD), (0x10000, 0x10FFFF)]
    return ''.join(chr(rng.randint(*rng.choice(ranges))) for _ in range(rng.randint(1, 300)))


@pytest.mark.parametrize('restricted', [False, True])
@pytest.mark.parametrize('is_file', [False, True])
def test_truncate_filename_keeps_the_limit_and_the_start_of_random_unicode_names(restricted, is_file):
    ellipsis = '...' if restricted else '…'
    rng = random.Random(24)
    for _ in range(2000):
        name = random_unicode_name(rng).replace('.', '') + ('.pdf' if is_file else '')
        max_length = rng.randint(30, 250)

        result = FileNaming(restricted).truncate(name, is_file, max_length)

        assert PT.length_in_file_system(result) <= max_length
        if result != name:
            assert PT.length_in_file_system(name) > max_length
            suffix = ellipsis + ('.pdf' if is_file else '')
            assert result.endswith(suffix)
            kept = result[: -len(suffix)]
            assert name.startswith(kept)
            next_character = name[len(kept)]
            assert PT.length_in_file_system(kept + next_character + suffix) > max_length


@on_linux
@pytest.mark.parametrize('character', ['x', 'ü', '课', '📚'])
def test_truncate_filename_never_splits_a_character(character):
    result = FileNaming(restricted=False).truncate(character * 300, is_file=False, max_length=200)

    kept = 197 // len(character.encode('utf-8'))
    assert result == character * kept + '…'


def test_truncate_filename_leaves_a_name_at_the_limit_alone():
    assert FileNaming(restricted=False).truncate('x' * 196 + '.pdf', is_file=True, max_length=200) == 'x' * 196 + '.pdf'


@units_of_platforms
def test_names_are_cut_in_the_unit_of_the_platform(monkeypatch, platform, encoding, bytes_per_unit):
    monkeypatch.setattr(sys, 'platform', platform)

    result = FileNaming(restricted=False).truncate('📚' * 300, is_file=False, max_length=200)

    limit_in_bytes = 200 * bytes_per_unit
    assert limit_in_bytes - 8 < len(result.encode(encoding)) <= limit_in_bytes


@pytest.mark.parametrize(('platform', 'ending'), [('win32', 'e'), ('linux', 'e...')])
def test_no_folder_on_windows_ends_in_dots(monkeypatch, platform, ending):
    monkeypatch.setattr(sys, 'platform', platform)
    naming, name = FileNaming(restricted=True), 'e' * 260

    paths = [
        naming.path_of_file_in_module('moodle', [name, name], name, f'/{name}/'),
        naming.path_of_file('moodle', [name], f'/{name}/'),
        naming.flat_path_of_file('moodle', f'/{name}/'),
        f'moodle/{naming.folder_of_course(name, 101)}',
    ]

    folders = [folder for path in paths for folder in Path(path).parts[1:]]
    assert len(folders) == 8
    assert {folder.lstrip('e') for folder in folders} == {ending.lstrip('e')}


@pytest.mark.parametrize('restricted', [False, True])
def test_no_name_of_a_folder_gets_lost_with_the_dots_at_its_end(monkeypatch, restricted):
    monkeypatch.setattr(sys, 'platform', 'win32')
    naming, rng = FileNaming(restricted), random.Random(19)
    names = [''.join(rng.choices(['.', ' ', '\u2025', '_', 'a'], k=rng.choice([3, 6, 260]))) for _ in range(2000)]

    assert naming.folder_of_course(None, 101).endswith('101')
    for name in ['.', '...', '.' * 260, *names]:
        folder = naming.folder_of_course(name, 101)

        assert folder != ''
        assert not folder.endswith('.')
        # Only a name of which nothing is left in any case becomes a number.
        assert (folder in ('Course#101', 'Course\uff03101')) == (naming.to_valid_name(name, is_file=False) == '')


def test_truncate_filename_rejects_a_limit_without_room_for_the_name():
    with pytest.raises(ValueError, match='max_length'):
        FileNaming(restricted=False).truncate('lecture.pdf', is_file=True, max_length=5)


def test_to_valid_name_never_returns_an_empty_name():
    assert FileNaming(restricted=False).to_valid_name('???', is_file=True) != ''


@pytest.mark.parametrize(
    ('name', 'saved_names'), [('a.pdf', ['a.pdf', 'a_01.pdf', 'a_02.pdf']), ('A', ['A.', 'A_01.'])]
)
def test_unused_file_path_gets_a_counter(tmp_path, name, saved_names):
    paths = []
    for _ in saved_names:
        paths.append(PT.get_unused_file_path(str(tmp_path / name)))
        PT.touch_file(paths[-1])

    assert paths == [str(tmp_path / saved_name) for saved_name in saved_names]
