import sys

import pytest

from moodle_dl.utils import PathTools as PT


@pytest.mark.parametrize(
    'name',
    ['a/b', 'a\\b', 'con:tent', 'what?', 'quote"d', 'pipe|d', 'star*', '<tag>', 'trailing. ', '\x00null'],
)
def test_to_valid_name_strips_characters_invalid_on_any_os(name):
    result = PT.to_valid_name(name, is_file=True)
    assert result
    for forbidden in '/\\:?"|*<>\x00':
        assert forbidden not in result


def test_to_valid_name_keeps_unicode_letters():
    assert PT.to_valid_name('Vorlesung Übung 03 – Lineare Regression', is_file=True).startswith('Vorlesung Übung 03')


def test_to_valid_name_truncates_long_file_names_but_keeps_the_extension():
    result = PT.to_valid_name('x' * 400 + '.pdf', is_file=True, max_length=200)
    assert result.endswith('.pdf')
    assert len(result.encode('utf-8')) <= 255


@pytest.mark.xfail(
    sys.platform.startswith('linux'),
    strict=True,
    reason='truncate_name reserves 2 bytes for the 3 byte ellipsis on Linux and overshoots max_length (T-024)',
)
def test_to_valid_name_respects_max_length_in_bytes():
    result = PT.to_valid_name('x' * 400 + '.pdf', is_file=True, max_length=200)
    assert len(result.encode('utf-8')) <= 200


def test_to_valid_name_never_returns_an_empty_name():
    assert PT.to_valid_name('???', is_file=True) != ''


def test_get_unused_filename_appends_a_counter(tmp_path):
    (tmp_path / 'notes.pdf').write_bytes(b'')
    assert PT.get_unused_filename(str(tmp_path), 'notes', '.pdf') != 'notes.pdf'
