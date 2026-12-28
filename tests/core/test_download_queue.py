"""How many files are downloaded at the same time, by their size."""

import threading
import time
from collections import Counter
from types import SimpleNamespace

import pytest

from moodle_dl.downloader.download_queue import DownloadQueue
from moodle_dl.run_options import SMALL_FILE_BYTES, get_download_limits
from tests.conftest import load_configured, sync
from tests.fake_moodle import FakeMoodle, resource_module, section

PDF = b'%PDF-1.4 slides'


def tasks_of(sizes: str):
    "s is a small file, L a large one."
    return [SimpleNamespace(task_id=number, is_small=size == 's') for number, size in enumerate(sizes)]


def start_all_that_fit(queue, running):
    started = []
    while (task := queue.take_next(running)) is not None:
        running.append(task)
        started.append(task.task_id)
    return started


def test_small_files_pass_large_ones_that_have_to_wait():
    queue = DownloadQueue(tasks_of('LLLLLLLsssssssL'), get_download_limits(None))
    running = []

    assert start_all_that_fit(queue, running) == [0, 1, 2, 3, 4, 7, 8, 9, 10, 11]

    del running[0]
    assert start_all_that_fit(queue, running) == [5]
    # Two small ones
    del running[4:6]
    assert start_all_that_fit(queue, running) == [12, 13]


def test_a_number_of_the_user_counts_for_all_files_in_their_order():
    assert start_all_that_fit(DownloadQueue(tasks_of('LLLLLLLLsL'), get_download_limits(8)), []) == list(range(8))
    assert start_all_that_fit(DownloadQueue(tasks_of('ssssssssssssss'), get_download_limits(12)), []) == list(range(12))
    assert start_all_that_fit(DownloadQueue(tasks_of('LsL'), get_download_limits(1)), []) == [0]


@pytest.fixture
def most_at_once(monkeypatch) -> Counter:
    "The highest number of downloads at the same time: of large files, of small files and in all."
    most = Counter()
    active = Counter()
    lock = threading.Lock()
    handle_file = FakeMoodle._handle_file

    def count(site, request):
        kinds = ('all', 'large' if 'large' in request.path else 'small')
        with lock:
            active.update(kinds)
            for kind in kinds:
                most[kind] = max(most[kind], active[kind])
        time.sleep(0.05)
        with lock:
            active.subtract(kinds)
        return handle_file(site, request)

    monkeypatch.setattr(FakeMoodle, '_handle_file', count)
    return most


def add_files(site: FakeMoodle, *names_and_sizes: tuple[str, object]) -> None:
    modules = []
    for module_id, (name, size) in enumerate(names_and_sizes, start=500):
        url = site.add_file(f'{module_id}/mod_resource/content/1/{name}{module_id}.pdf', PDF)
        modules.append(resource_module(module_id, f'File {module_id}', url, f'{name}{module_id}.pdf', size, 1))
    site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', modules)])


def test_automatic_loads_ten_files_of_which_five_are_large(workdir, fake_moodle, most_at_once):
    large = [('large', SMALL_FILE_BYTES)] * 12
    add_files(fake_moodle, *large, *[('small', SMALL_FILE_BYTES - 1)] * 25)

    _, failed = sync(*load_configured(workdir, fake_moodle))

    assert failed == []
    assert most_at_once['large'] == 5
    assert most_at_once['all'] == 10
    assert len(list(workdir.rglob('*.pdf'))) == 37


@pytest.mark.parametrize('size', [0, None, -1, 'many', 5 * SMALL_FILE_BYTES])
def test_a_file_of_unknown_size_counts_as_a_large_one(workdir, fake_moodle, most_at_once, size):
    add_files(fake_moodle, *[('large', size)] * 12)

    sync(*load_configured(workdir, fake_moodle))

    assert most_at_once['all'] == 5


@pytest.mark.parametrize('number', [2, 8])
def test_a_saved_number_counts_for_small_and_large_files(workdir, fake_moodle, most_at_once, number):
    add_files(fake_moodle, *[('large', 5 * SMALL_FILE_BYTES)] * 12, *[('small', 10)] * 12)
    config, opts = load_configured(workdir, fake_moodle)
    opts.max_parallel_downloads = number

    _, failed = sync(config, opts)

    assert failed == []
    assert most_at_once['all'] == number
    assert most_at_once['large'] == number


def test_a_file_that_is_larger_than_announced_arrives_complete(workdir, fake_moodle):
    content = PDF * (SMALL_FILE_BYTES // 10)
    add_files(fake_moodle, *[('small', 10)] * 12)
    for file in fake_moodle.files.values():
        file.content = content

    _, failed = sync(*load_configured(workdir, fake_moodle))

    assert failed == []
    assert {path.read_bytes() for path in workdir.rglob('*.pdf')} == {content}
