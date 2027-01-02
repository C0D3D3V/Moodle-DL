"""What the core refuses before it skips a file, and that a file is only skipped if it can be found again."""

import asyncio
import json
import sqlite3

import pytest

from moodle_dl.config import ConfigHelper
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.skipping import always_skip, identify, skip_this_time, stop_skipping
from moodle_dl.core.sync import plan_sync
from tests.conftest import load_configured
from tests.fake_forum import Forum


@pytest.fixture
def session(workdir, fake_moodle):
    Forum(fake_moodle, 1)
    config, opts = load_configured(workdir, fake_moodle, download_forums=True, always_skip_files=['1::2::file::/::a'])
    return Session(opts, config)


@pytest.fixture
def plan(session):
    return asyncio.run(plan_sync(session, RunControl(), keep_always_skipped=True))


def test_nothing_is_skipped_for_ever_if_it_could_not_be_found_again(session, plan, workdir, monkeypatch):
    def fail(_files):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(plan.database, 'store_pending_files', fail)
    before = (workdir / 'config.json').read_bytes()
    [course] = plan.courses

    with pytest.raises(sqlite3.OperationalError):
        always_skip(session, plan, [(course, file) for file in course.files])

    assert (workdir / 'config.json').read_bytes() == before


@pytest.mark.parametrize(
    'skip',
    [
        lambda _session, plan, files: skip_this_time(plan, files),
        always_skip,
        lambda session, _plan, files: stop_skipping(session, files),
    ],
)
def test_a_file_without_its_course_is_refused(session, plan, workdir, skip):
    before = (workdir / 'config.json').read_bytes()
    [course] = plan.courses
    first, second, *_ = course.files

    with pytest.raises(ValueError, match='^files must be'):
        skip(session, plan, [(course, first), (course.id, second)])

    assert (workdir / 'config.json').read_bytes() == before
    assert plan.database.get_pending_files() == []


def test_files_that_another_program_skips_stay_skipped(session, plan, workdir):
    first, second = ((plan.courses[0], file) for file in plan.courses[0].files[:2])
    other_program = ConfigHelper(session.opts)
    other_program.load()

    always_skip(Session(session.opts, other_program), plan, [first])
    always_skip(session, plan, [second])
    after_both = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['always_skip_files']
    stop_skipping(Session(session.opts, other_program), [first])

    assert set(after_both) == {'1::2::file::/::a', identify(*first), identify(*second)}
    assert set(session.config.get_always_skip_files()) == set(after_both)
    assert set(other_program.get_always_skip_files()) == {'1::2::file::/::a', identify(*second)}
