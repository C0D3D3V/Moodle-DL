"""Tokens and cookies on the disk: a reader never finds a file of somebody else or half of one."""

import os
import threading

from moodle_dl import private_file


class NoticedLock:
    def __init__(self):
        self.lock = threading.Lock()
        self.has_waited = threading.Event()

    def __enter__(self):
        if not self.lock.acquire(blocking=False):
            self.has_waited.set()
            self.lock.acquire()

    def __exit__(self, *_):
        self.lock.release()


def test_a_second_thread_waits_until_the_file_is_replaced(tmp_path, monkeypatch):
    path = tmp_path / 'Cookies.txt'
    path.write_bytes(b'old')
    lock, create = NoticedLock(), private_file.create_private_file
    second = threading.Thread(target=private_file.replace_private_file, args=(path, b'second'))
    before_the_second = []

    def create_in_turns(beside, content):
        create(beside, content)
        if content == b'first':
            second.start()
            assert lock.has_waited.wait(30)
        else:
            before_the_second.append(path.read_bytes())

    monkeypatch.setattr(private_file, '_one_at_a_time', lock)
    monkeypatch.setattr(private_file, 'create_private_file', create_in_turns)
    private_file.replace_private_file(path, b'first')
    second.join()

    assert (before_the_second, path.read_bytes()) == ([b'first'], b'second')


def test_a_leftover_of_a_killed_run_with_the_same_process_id_goes(tmp_path):
    path = tmp_path / 'config.json'
    (tmp_path / f'config.json.{os.getpid()}.tmp').write_bytes(b'token')

    private_file.replace_private_file(path, b'new')

    assert [file.name for file in tmp_path.iterdir()] == ['config.json']
