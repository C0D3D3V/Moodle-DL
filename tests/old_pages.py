"Pages of quizzes and lessons as the versions up to 2.3.13 saved them"

from pathlib import Path

_FIXTURES = Path(__file__).parent / 'fixtures' / 'old_pages'
BEGINNING_UNTIL_2_3_6 = 'beginning_until_2.3.6'
BEGINNING_UNTIL_2_3_13 = 'beginning_until_2.3.13'
END = 'end_until_2.3.13'


def read_old_text(name: str, line_end: bytes = b'\n') -> bytes:
    # On Windows, git can write the fixtures with other line ends.
    return (_FIXTURES / f'{name}.html').read_bytes().replace(b'\r\n', b'\n').replace(b'\n', line_end)


def make_old_page(content: bytes, beginning: str = BEGINNING_UNTIL_2_3_13, line_end: bytes = b'\n') -> bytes:
    return read_old_text(beginning, line_end) + content + read_old_text(END, line_end)
