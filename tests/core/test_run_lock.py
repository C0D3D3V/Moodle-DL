"""Waiting for another run, and a plan that another run has made outdated."""

import asyncio
import threading

import pytest

from moodle_dl import file_lock
from moodle_dl.core import run_lock as run_lock_module
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.run_lock import (
    RunLockedError,
    check_that_no_run_is_going_on,
    run_lock,
    wait_for_the_end_of_other_runs,
)
from moodle_dl.core.session import Session
from moodle_dl.core.sync import OutdatedPlanError, download, plan_sync, sync
from tests.conftest import load_configured, make_opts
from tests.fake_moodle import add_course_with_two_files, resource_module
from tests.waiting import LIMIT_SECONDS, wait_until

PDF = b'%PDF-1.4 notes\n'


@pytest.fixture
def session(workdir, fake_moodle, monkeypatch):
    monkeypatch.setattr(run_lock_module, '_SECONDS_BETWEEN_TRIES', 0.01)
    add_course_with_two_files(fake_moodle, PDF)
    config, opts = load_configured(workdir, fake_moodle)
    return Session(opts, config)


def test_a_second_run_is_refused_until_the_first_has_ended(session, workdir):
    with pytest.raises(ZeroDivisionError), run_lock(session):
        with pytest.raises(RunLockedError, match=r'already running\. Delete .*running\.lock if you think'):
            with run_lock(session):
                pass
        raise ZeroDivisionError

    with run_lock(session):
        assert (workdir / 'running.lock').exists()
    assert not (workdir / 'running.lock').exists()


class Waiting(threading.Thread):
    def __init__(self, session):
        super().__init__(daemon=True)
        self.session, self.stop = session, threading.Event()

    def run(self):
        wait_for_the_end_of_other_runs(self.session, self.stop)


def test_the_wait_ends_with_the_other_run(session, monkeypatch):
    tries = []
    check = run_lock_module.check_that_no_run_is_going_on
    monkeypatch.setattr(run_lock_module, 'check_that_no_run_is_going_on', lambda *args: (tries.append(1), check(*args)))
    waiting = Waiting(session)

    with run_lock(session):
        waiting.start()
        wait_until(lambda: len(tries) > 2)
        is_waiting = waiting.is_alive()
    waiting.join(LIMIT_SECONDS)

    assert is_waiting
    assert not waiting.is_alive()
    check(session)


def test_the_wait_can_be_stopped_at_once(session, monkeypatch):
    monkeypatch.setattr(run_lock_module, '_SECONDS_BETWEEN_TRIES', 2 * LIMIT_SECONDS)
    waiting = Waiting(session)

    with run_lock(session):
        waiting.start()
        waiting.stop.set()
        waiting.join(LIMIT_SECONDS)

        assert not waiting.is_alive()


def test_only_a_drive_without_locks_needs_somebody_who_deletes_the_file(session, workdir, monkeypatch):
    with run_lock(session), pytest.raises(RunLockedError) as normal:
        check_that_no_run_is_going_on(session)
    monkeypatch.setattr(file_lock, '_try_to_lock', lambda _descriptor: file_lock._Result.NOT_SUPPORTED)
    (workdir / 'running.lock').touch()
    with pytest.raises(RunLockedError) as without_locks:
        check_that_no_run_is_going_on(session)

    assert (normal.value.only_the_file_counts, without_locks.value.only_the_file_counts) == (False, True)
    assert without_locks.value.path == workdir / 'running.lock'


def test_a_plan_is_outdated_after_a_sync_that_brought_something(session, workdir):
    plan = asyncio.run(plan_sync(session, RunControl()))
    sync(session, RunControl(), [])

    with pytest.raises(OutdatedPlanError):
        asyncio.run(download(session, plan, RunControl()))

    assert sorted(path.name for path in workdir.rglob('*.pdf')) == ['done.pdf', 'stalled.pdf']
    assert len(plan.database.get_current_entries()) == 2


def test_a_plan_stays_valid_after_a_sync_that_brought_nothing(session, workdir, fake_moodle):
    sync(session, RunControl(), [])
    url = fake_moodle.add_file('9/mod_resource/content/1/new.pdf', PDF)
    modules = fake_moodle.course_contents[202][0]['modules']
    modules.append(resource_module(700, 'New', url, 'new.pdf', len(PDF), 1))
    plan = asyncio.run(plan_sync(session, RunControl()))
    modules.pop()
    sync(session, RunControl(), [])

    assert asyncio.run(download(session, plan, RunControl())) == []

    assert (workdir / 'Analysis' / 'Week 1' / 'new.pdf').exists()


@pytest.mark.parametrize('change', ['changed', 'deleted'])
def test_a_plan_is_outdated_after_a_file_was(session, fake_moodle, change):
    sync(session, RunControl(), [])
    plan = asyncio.run(plan_sync(session, RunControl()))
    modules = fake_moodle.course_contents[202][0]['modules']
    if change == 'deleted':
        modules.pop()
    else:
        modules[0]['contents'][0] |= {'timemodified': 2, 'filesize': 1}
    sync(session, RunControl(), [])

    with pytest.raises(OutdatedPlanError):
        asyncio.run(download(session, plan, RunControl()))


def test_two_sessions_of_different_folders_do_not_wait_for_each_other(session, tmp_path, fake_moodle):
    other_folder = tmp_path / 'other'
    other_folder.mkdir()
    config, _ = load_configured(other_folder, fake_moodle)

    with run_lock(session), run_lock(Session(make_opts(other_folder), config)):
        pass
