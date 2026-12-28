"""A lock has one holder, ends with its process, and never blocks for ever where the drive knows locks."""

import errno
import os
import threading

import pytest

from moodle_dl import file_lock
from moodle_dl.file_lock import FileLock
from tests.other_program import OtherProgram
from tests.waiting import LIMIT_SECONDS, wait_until

HOLD_IT = """
import subprocess
from moodle_dl.file_lock import FileLock
assert FileLock(Path(sys.argv[1])).try_acquire()
if 'with a child' in sys.argv:
    wait = 'import sys, time; from pathlib import Path\\nwhile not Path(sys.argv[1]).exists(): time.sleep(0.01)'
    no_pipes = dict.fromkeys(('stdin', 'stdout', 'stderr'), subprocess.DEVNULL)
    subprocess.Popen([sys.executable, '-c', wait, str(_signs / 'may end')], **no_pipes)
say_ready()
wait_for_the_end()
"""


@pytest.fixture
def path(tmp_path):
    return tmp_path / 'running.lock'


@pytest.fixture
def drive_without_locks(monkeypatch):
    def refuse(*_):
        raise OSError(errno.ENOLCK, 'No locks available')

    if os.name == 'nt':
        monkeypatch.setattr(file_lock.msvcrt, 'locking', refuse)
    else:
        monkeypatch.setattr(file_lock.fcntl, 'flock', refuse)


def test_only_one_holder_also_within_a_process(path):
    first, second = FileLock(path), FileLock(path)

    assert first.try_acquire()
    assert not second.try_acquire()
    first.release()
    assert not path.exists()
    assert second.try_acquire()
    # Whoever does not hold it takes it away from nobody.
    first.release()
    assert not first.try_acquire()
    second.release()


@pytest.mark.parametrize('child', [[], ['with a child']], ids=['alone', 'its child goes on'])
def test_a_killed_process_holds_nothing(path, tmp_path, child):
    lock = FileLock(path)
    program = OtherProgram(tmp_path / 'holder', HOLD_IT, str(path), *child)
    try:
        was_free = lock.try_acquire()
        program.kill()

        assert not was_free
        assert path.exists()
        # Windows gives the lock back a moment after the end of the process.
        wait_until(lock.try_acquire)
        lock.release()
        assert not path.exists()
    finally:
        program.clean_up()


def test_a_file_that_is_deleted_in_that_moment_does_not_block(path, monkeypatch):
    path.touch()
    lock = FileLock(path)
    open_existing = lock._open_existing

    def delete_and_open():
        path.unlink(missing_ok=True)
        return open_existing()

    monkeypatch.setattr(lock, '_open_existing', delete_and_open)

    assert lock.try_acquire()
    assert lock.leftover is None


def test_a_file_that_an_older_version_left_behind_does_not_block(path):
    path.touch()

    assert FileLock(path).try_acquire()


def test_a_file_that_belongs_to_somebody_else_does_not_block(path):
    path.touch()
    path.chmod(0o444)

    assert FileLock(path).try_acquire()


def test_without_locks_of_the_drive_the_file_counts(path, drive_without_locks):
    first, second = FileLock(path), FileLock(path)

    assert first.try_acquire()
    assert not second.try_acquire()
    first.release()
    assert not path.exists()
    path.touch()
    assert not second.try_acquire()
    assert path.exists()


def test_a_leftover_is_only_offered_where_it_blocks_for_ever(path, request):
    holder, lock = FileLock(path), FileLock(path)
    assert holder.try_acquire()
    assert not lock.try_acquire()
    leftover_on_a_normal_drive = lock.leftover
    holder.release()

    request.getfixturevalue('drive_without_locks')
    path.touch()
    assert not lock.try_acquire()
    assert lock.leftover.remove()

    assert leftover_on_a_normal_drive is None
    assert list(path.parent.iterdir()) == []
    assert lock.try_acquire()
    assert lock.leftover is None
    lock.release()
    assert not path.exists()


@pytest.fixture
def leftover(path, drive_without_locks):
    path.touch()
    lock = FileLock(path)
    assert not lock.try_acquire()
    return lock.leftover


def put_a_new_file_there(path):
    # Before the old one is gone, so that both have different numbers
    new = path.with_name('new')
    new.write_text('new', encoding='utf-8')
    os.replace(new, path)


def test_a_new_file_in_place_of_the_leftover_stays(path, leftover):
    put_a_new_file_there(path)

    assert not leftover.remove()

    assert path.read_text(encoding='utf-8') == 'new'


def test_a_leftover_that_is_gone_already_is_no_error(path, leftover):
    path.unlink()

    assert leftover.remove()


def test_only_one_of_many_windows_goes_on_after_they_remove_the_leftover(path, leftover):
    together = threading.Barrier(8)
    winners = []

    def remove_and_work():
        lock = FileLock(path)
        together.wait(LIMIT_SECONDS)
        leftover.remove()
        if lock.try_acquire():
            winners.append(lock)

    threads = [threading.Thread(target=remove_and_work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(LIMIT_SECONDS)

    assert len(winners) == 1
    assert [file.name for file in path.parent.iterdir()] == [path.name]


def test_a_file_that_the_last_holder_deletes_in_that_moment_is_not_locked(path, monkeypatch):
    first, second, late = FileLock(path), FileLock(path), FileLock(path)
    assert first.try_acquire()
    open_file = late._open_existing

    def open_and_let_others_go_on():
        opened = open_file()
        monkeypatch.undo()
        # Windows does not delete an open file, so the first one keeps it here.
        if os.name != 'nt':
            first.release()
            assert second.try_acquire()
        return opened

    monkeypatch.setattr(late, '_open_existing', open_and_let_others_go_on)

    assert not late.try_acquire()


@pytest.mark.skipif(os.name == 'nt', reason='Windows does not delete an open file')
def test_the_file_of_the_next_holder_is_not_deleted(path):
    first, second = FileLock(path), FileLock(path)
    assert first.try_acquire()
    # The message about a locked folder tells the user to do this.
    path.unlink()
    assert second.try_acquire()

    first.release()

    assert path.exists()
    assert not first.try_acquire()


def test_many_threads_are_never_inside_together(path):
    inside, meetings, rounds = [], [], []

    def work():
        lock = FileLock(path)
        for _ in range(300):
            if lock.try_acquire():
                inside.append(1)
                if len(inside) > 1:
                    meetings.append(1)
                rounds.append(1)
                inside.pop()
                lock.release()

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(LIMIT_SECONDS)

    assert meetings == []
    assert rounds
    assert FileLock(path).try_acquire()


@pytest.mark.skipif(os.name == 'nt' or os.geteuid() == 0, reason='Only the rights of other systems, and not for root')
def test_a_folder_that_must_not_be_written_to_is_an_error(path):
    path.parent.chmod(0o555)
    try:
        with pytest.raises(PermissionError):
            FileLock(path).try_acquire()
    finally:
        path.parent.chmod(0o755)
