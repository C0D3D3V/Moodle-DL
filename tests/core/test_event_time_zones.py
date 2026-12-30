"""An archive of events stays as it is in another time zone or language, also if an older version made it."""

import asyncio
import re
import sqlite3
import time
from dataclasses import replace
from pathlib import Path

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import section

pytestmark = pytest.mark.skipif(not hasattr(time, 'tzset'), reason='Windows has no time zone per process')

HOUR = 3600
WINTER = 1704099600  # 2024-01-01 09:00 UTC
SUMMER = 1718787600  # 2024-06-19 09:00 UTC


def full_sync(config, opts):
    return sync(config, replace(opts, full_sync=True))


@pytest.fixture
def use_time_zone(monkeypatch):
    with monkeypatch.context() as patch:

        def use(name):
            patch.setenv('TZ', name)
            time.tzset()

        yield use
    time.tzset()


@pytest.fixture
def events(fake_moodle):
    events = []
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    fake_moodle.ws['core_calendar_get_calendar_events'] = lambda form: {
        'events': [event for event in events if event['timestart'] >= int(form['options[timestart]'])]
    }
    return events


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_calendars=True)


def event(number, name='Exam', start=WINTER, changed=5, text='', duration=0):
    return {
        'id': number,
        'name': name,
        'courseid': 101,
        'timestart': start,
        'timeduration': duration,
        'timemodified': changed,
        'description': f'text {number}{text}',
    }


def make_older_archive(configured, date_in_page='Mo 01 Jan 2024 10:00:00'):
    "Older versions stored no address, and wrote the dates in the language of the system."
    sync(*configured)
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        for file_id, saved_to in connection.execute('SELECT file_id, saved_to FROM files').fetchall():
            page = Path(saved_to).read_text('utf-8')
            page = re.sub(r'(Start|End) Time: [^<]*', rf'\1 Time: {date_in_page}', page)
            Path(saved_to).write_text(page, 'utf-8')
            connection.execute(
                "UPDATE files SET content_fileurl = '', content_filesize = ? WHERE file_id = ?", (len(page), file_id)
            )
    connection.close()


def make_current_archive(configured):
    sync(*configured)


def saved_texts(workdir, pattern='*.html'):
    return sorted(re.search(r'text [^<]*', path.read_text('utf-8'))[0] for path in workdir.rglob(pattern))


@pytest.mark.parametrize('make_archive', [make_older_archive, make_current_archive])
@pytest.mark.parametrize(
    ('first_zone', 'second_zone'),
    [('Europe/Berlin', 'UTC'), ('UTC', 'Asia/Kolkata'), ('America/New_York', 'Europe/Berlin')],
)
def test_another_time_zone_changes_nothing(
    workdir, events, configured, use_time_zone, make_archive, first_zone, second_zone
):
    events += [
        event(1, 'Winter', WINTER, duration=HOUR),
        event(2, 'Summer', SUMMER, changed=6),
        event(3, 'Tutorial', WINTER, changed=7),
        event(4, 'Tutorial', WINTER + HOUR, changed=8),
        event(5, 'Imported', WINTER),
        event(6, 'Imported', WINTER + HOUR),
        event(7, 'Same time', SUMMER, changed=5),
        event(8, 'Same time', SUMMER, changed=5, text=' longer'),
        event(9, 'Long name ' * 40, SUMMER),
    ]
    use_time_zone(first_zone)
    make_archive(configured)
    database = StateRecorder(*configured)
    database.notified(database.changes_to_notify())
    files = {path: path.read_bytes() for path in workdir.rglob('*.html')}

    use_time_zone(second_zone)
    changes = [run(*configured)[0] for run in (sync, full_sync, sync)]

    assert changes == [[], [], []]
    assert {path: path.read_bytes() for path in workdir.rglob('*.html')} == files
    assert len(files) == len(events)
    assert database.changes_to_notify() == []


def test_dates_in_the_page_have_a_fixed_format(workdir, events, configured, use_time_zone):
    events.append(event(1))
    use_time_zone('Europe/Berlin')

    sync(*configured)

    (page,) = workdir.rglob('*.html')
    assert 'Start Time: Mon Jan  1 10:00:00 2024<' in page.read_text('utf-8')


@pytest.mark.parametrize('make_archive', [make_older_archive, make_current_archive])
@pytest.mark.parametrize('run', [sync, full_sync])
def test_edited_event_replaces_its_version_from_another_time_zone(
    workdir, events, configured, use_time_zone, make_archive, run
):
    events += [event(1), event(2, start=WINTER + HOUR, changed=6), event(3, start=WINTER + 2 * HOUR, changed=7)]
    use_time_zone('Europe/Berlin')
    make_archive(configured)
    events[1].update(description='text 2, room 5', timemodified=9)

    use_time_zone('UTC')
    changes, _ = run(*configured)
    again, _ = run(*configured)

    assert [file.modified for file in changed_files(changes)] == [True]
    assert again == []
    assert saved_texts(workdir) == ['text 1', 'text 2', 'text 2, room 5', 'text 3']
    assert saved_texts(workdir, '*_old*') == ['text 2']


@pytest.mark.parametrize('make_archive', [make_older_archive, make_current_archive])
def test_new_event_with_the_file_name_of_another_one_arrives(workdir, events, configured, use_time_zone, make_archive):
    events.append(event(1))
    use_time_zone('Europe/Berlin')
    make_archive(configured)
    # 10:00 in UTC, like the first one in Berlin
    events.append(event(2, start=WINTER + HOUR, changed=9))

    use_time_zone('UTC')
    changes, _ = sync(*configured)
    again, _ = full_sync(*configured)

    assert [file.modified for file in changed_files(changes)] == [False]
    assert again == []
    assert saved_texts(workdir) == ['text 1', 'text 2']


@pytest.mark.parametrize('has_event_with_its_file_name', [True, False])
def test_event_that_is_edited_in_the_other_season_replaces_only_its_own_version(
    workdir, events, configured, use_time_zone, has_event_with_its_file_name
):
    events += [event(1, 'Winter'), event(2, start=SUMMER)]
    use_time_zone('Europe/Berlin')
    make_older_archive(configured)
    events[1].update(description='text 2, room 5', timemodified=8)
    if has_event_with_its_file_name:
        events.append(event(3, start=SUMMER + 2 * HOUR, changed=9))

    use_time_zone('UTC')
    sync(*configured)
    again, _ = full_sync(*configured)

    assert again == []
    new_text = ['text 3'] if has_event_with_its_file_name else []
    assert saved_texts(workdir) == ['text 1', 'text 2', 'text 2, room 5', *new_text]
    # Two events can be the edited one, so none replaces the saved one.
    assert saved_texts(workdir, '*_old*') == ([] if has_event_with_its_file_name else ['text 2'])


def test_event_that_is_edited_while_one_with_its_file_name_is_new_keeps_both(
    workdir, events, configured, use_time_zone
):
    events.append(event(1))
    use_time_zone('Europe/Berlin')
    sync(*configured)
    events[0].update(description='text 1, room 5', timemodified=8)
    events.append(event(2, start=WINTER + HOUR, changed=9))

    use_time_zone('UTC')
    sync(*configured)
    again, _ = sync(*configured)

    assert again == []
    assert saved_texts(workdir) == ['text 1', 'text 1, room 5', 'text 2']
    assert saved_texts(workdir, '*_old*') == ['text 1']


def test_new_event_of_another_hour_from_the_same_second_arrives(workdir, events, configured, use_time_zone):
    events.append(event(1))
    use_time_zone('Europe/Berlin')
    make_older_archive(configured)
    events[:] = [event(2, start=WINTER + 2 * HOUR)]

    sync(*configured)

    assert saved_texts(workdir) == ['text 1', 'text 2']


@pytest.mark.parametrize('is_first_deleted', [True, False])
def test_same_named_events_in_another_language_arrive_once_if_their_number_changes(
    workdir, events, configured, use_time_zone, is_first_deleted
):
    use_time_zone('UTC')
    events += [event(number, changed=number) for number in (1, 2, 3)]
    make_older_archive(configured, 'Montag, 1. Januar 2024 10:00:00')
    if is_first_deleted:
        del events[0]
    else:
        events.append(event(4, changed=4))

    changes, _ = full_sync(*configured)

    assert len(changed_files(changes)) == (0 if is_first_deleted else 1)
    assert saved_texts(workdir) == ['text 1', 'text 2', 'text 3'] + ([] if is_first_deleted else ['text 4'])


def test_archive_with_a_copy_from_each_time_zone_gets_no_more(workdir, events, configured, use_time_zone):
    events += [event(1), event(2, start=SUMMER, changed=6)]
    use_time_zone('UTC')
    make_older_archive(configured)
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        connection.execute("UPDATE files SET module_modname = 'hidden'")
        use_time_zone('Europe/Berlin')
    sync(*configured)
    with connection:
        connection.execute("UPDATE files SET module_modname = 'calendar', content_fileurl = '', deleted = 0")
    connection.close()
    assert saved_texts(workdir) == ['text 1', 'text 1', 'text 2', 'text 2']

    events[0].update(description='text 1, room 5', timemodified=9)
    changes, _ = full_sync(*configured)
    again, _ = full_sync(*configured)

    assert [file.modified for file in changed_files(changes)] == [True]
    assert again == []
    assert saved_texts(workdir) == ['text 1', 'text 1', 'text 1, room 5', 'text 2', 'text 2']


@pytest.mark.parametrize('second_zone', ['UTC', 'Europe/Berlin'])
def test_note_of_an_older_version_arrives_once(workdir, events, configured, use_time_zone, second_zone):
    events.append(event(2, 'Unchanged'))
    use_time_zone('Europe/Berlin')
    make_older_archive(configured)
    events.append(event(1))
    (missing_event,) = changed_files(_fetch(configured))
    missing_event.content_fileurl = ''
    StateRecorder(*configured).store_pending_files([(101, missing_event)])
    events[1].update(description='text 1, room 5', timemodified=9)

    use_time_zone(second_zone)
    sync(*configured)
    again, _ = sync(*configured)

    assert again == []
    assert saved_texts(workdir) == ['text 1, room 5', 'text 2']
    assert StateRecorder(*configured).get_pending_files() == []


def _fetch(configured):
    return asyncio.run(MoodleService(*configured).fetch_state(StateRecorder(*configured)))
