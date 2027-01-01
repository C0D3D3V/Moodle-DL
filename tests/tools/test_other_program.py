"""The program that tests start beside themselves."""

from pathlib import Path

import pytest

from tests.other_program import OtherProgram


def test_a_sign_that_can_not_be_opened_yet_is_waited_for(tmp_path, monkeypatch):
    "On Windows, for a moment after the other program has renamed it."
    refusals = [PermissionError(13, 'Permission denied')] * 3
    read_text = Path.read_text

    def refuse_at_first(path, *args, **kwargs):
        text = read_text(path, *args, **kwargs)
        if path.name == 'pid' and refusals:
            raise refusals.pop()
        return text

    monkeypatch.setattr(Path, 'read_text', refuse_at_first)
    program = OtherProgram(tmp_path / 'signs', 'say_ready()\nwait_for_the_end()')
    try:
        assert refusals == []
        assert program.is_running
        program.kill()
        assert not program.is_running
    finally:
        program.clean_up()


def test_a_program_that_ends_too_early_is_shown_with_its_end(tmp_path):
    with pytest.raises(pytest.fail.Exception, match='(?s)ended with status 3 and wrote:.*no folder here'):
        OtherProgram(tmp_path / 'signs', 'print("no folder here", flush=True)\nos._exit(3)')
