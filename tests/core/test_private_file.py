"""Tokens and cookies on the disk: a reader never finds a file of somebody else or half of one."""

import threading

from moodle_dl import private_file


def test_two_threads_that_replace_the_same_file_do_not_mix_their_content(tmp_path, monkeypatch):
    path = tmp_path / 'Cookies.txt'
    path.write_bytes(b'old')
    create = private_file.create_private_file
    second_is_half_done, first_is_done = threading.Event(), threading.Event()
    second = threading.Thread(target=private_file.replace_private_file, args=(path, b'second'))

    def create_in_turns(beside, content):
        create(beside, content)
        if content == b'first':
            second.start()
            assert second_is_half_done.wait(30)
        else:
            second_is_half_done.set()
            first_is_done.wait(30)

    monkeypatch.setattr(private_file, 'create_private_file', create_in_turns)
    private_file.replace_private_file(path, b'first')
    after_the_first = path.read_bytes()
    first_is_done.set()
    second.join()

    assert (after_the_first, path.read_bytes()) == (b'first', b'second')
