"""Events have the time of the Moodle, and an archive of them stays as it is in another time zone or language."""

import asyncio
import re
import sqlite3
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import section

HOUR = 3600
WINTER = 1704099600  # 2024-01-01 09:00 UTC
SUMMER = 1718787600  # 2024-06-19 09:00 UTC


# Rules instead of names, because a system without time zone files takes each name as UTC.
RULES = {
    'UTC': 'UTC0',
    'Europe/London': 'GMT0BST,M3.5.0/1,M10.5.0',
    'Europe/Berlin': 'CET-1CEST,M3.5.0,M10.5.0/3',
    'Asia/Kolkata': 'IST-5:30',
    'America/New_York': 'EST5EDT,M3.2.0,M11.1.0',
}


def full_sync(config, opts):
    return sync(config, replace(opts, full_sync=True))


@pytest.fixture
def use_time_zone(monkeypatch):
    if not hasattr(time, 'tzset'):
        pytest.skip('Windows has no time zone per process')
    with monkeypatch.context() as patch:

        def use(name):
            patch.setenv('TZ', RULES[name])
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
def tell_time_zone(fake_moodle):
    def tell(timezone, forcetimezone='99'):
        settings = [{'name': 'timezone', 'value': timezone}, {'name': 'forcetimezone', 'value': forcetimezone}]
        fake_moodle.ws['tool_mobile_get_config'] = {'settings': settings, 'warnings': []}

    return tell


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_calendars=True, language='en')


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


def make_older_archive(configured, date_in_page='Mon Jan  1 10:00:00 2024'):
    "Older versions stored no address, and wrote the dates in the language of the system."
    sync(*configured)
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        for file_id, saved_to in connection.execute('SELECT file_id, saved_to FROM files').fetchall():
            page = Path(saved_to).read_text('utf-8')
            page = re.sub(r'(</span>)(Start|End): [^<]*', rf'\1\2 Time: {date_in_page}', page)
            page = page.replace('<title>Calendar event<', '<title>Calendar Event<')
            Path(saved_to).write_text(page, 'utf-8')
            connection.execute(
                "UPDATE files SET content_fileurl = '', content_filesize = ? WHERE file_id = ?", (len(page), file_id)
            )
    connection.close()


def execute(configured, statement):
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        connection.execute(statement)
    connection.close()


def saved_texts(workdir, pattern='*.html'):
    return sorted(re.search(r'text [^<]*', path.read_text('utf-8'))[0] for path in workdir.rglob(pattern))


@pytest.mark.parametrize(
    ('first_zone', 'second_zone'),
    [('Europe/Berlin', 'UTC'), ('UTC', 'Asia/Kolkata'), ('America/New_York', 'Europe/Berlin')],
)
def test_another_time_zone_changes_nothing(workdir, events, configured, use_time_zone, first_zone, second_zone):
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
    sync(*configured)
    database = StateRecorder(*configured)
    database.notified(database.changes_to_notify())
    files = {path: path.read_bytes() for path in workdir.rglob('*.html')}

    use_time_zone(second_zone)
    changes = [run(*configured)[0] for run in (sync, full_sync, sync)]

    assert changes == [[], [], []]
    assert {path: path.read_bytes() for path in workdir.rglob('*.html')} == files
    assert len(files) == len(events)
    assert database.changes_to_notify() == []


@pytest.mark.parametrize('run', [sync, full_sync])
def test_edited_event_replaces_its_version_from_another_time_zone(workdir, events, configured, use_time_zone, run):
    events += [event(1), event(2, start=WINTER + HOUR, changed=6), event(3, start=WINTER + 2 * HOUR, changed=7)]
    use_time_zone('Europe/Berlin')
    sync(*configured)
    events[1].update(description='text 2, room 5', timemodified=9)

    use_time_zone('UTC')
    changes, _ = run(*configured)
    again, _ = run(*configured)

    assert [file.modified for file in changed_files(changes)] == [True]
    assert again == []
    assert saved_texts(workdir) == ['text 1', 'text 2', 'text 2, room 5', 'text 3']
    assert saved_texts(workdir, '*_old*') == ['text 2']


def test_new_event_with_the_file_name_of_another_one_arrives(workdir, events, configured, use_time_zone):
    events.append(event(1))
    use_time_zone('Europe/Berlin')
    sync(*configured)
    # 10:00 in UTC, like the first one in Berlin
    events.append(event(2, start=WINTER + HOUR, changed=9))

    use_time_zone('UTC')
    changes, _ = sync(*configured)
    again, _ = full_sync(*configured)

    assert [file.modified for file in changed_files(changes)] == [False]
    assert again == []
    assert saved_texts(workdir) == ['text 1', 'text 2']


@pytest.mark.parametrize('is_edited', [True, False])
def test_older_archive_gets_each_event_once_more_if_the_first_sync_is_in_another_time_zone(
    workdir, events, configured, use_time_zone, is_edited
):
    events += [event(1), event(2, start=SUMMER, changed=6)]
    use_time_zone('Europe/Berlin')
    make_older_archive(configured)
    files = {path: path.read_bytes() for path in workdir.rglob('*.html')}
    if is_edited:
        events[1].update(description='text 2, room 5', timemodified=8)

    use_time_zone('UTC')
    changes, _ = full_sync(*configured)
    again, _ = full_sync(*configured)

    assert [file.modified for file in changed_files(changes)] == [False, False]
    assert again == []
    assert {path: path.read_bytes() for path in files} == files
    assert saved_texts(workdir) == ['text 1', 'text 1', 'text 2', 'text 2, room 5' if is_edited else 'text 2']


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('is_edited', [True, False])
def test_event_of_an_older_archive_gets_only_one_second_copy(
    workdir, events, configured, use_time_zone, run, is_edited
):
    # In New York, the name of the last event is the one that the first event has in Berlin.
    events += [event(1), event(2, start=WINTER + 6 * HOUR, changed=6), event(3, 'Quiz', SUMMER, changed=7)]
    use_time_zone('Europe/Berlin')
    make_older_archive(configured)
    use_time_zone('UTC')
    full_sync(*configured)
    twice = ['text 1', 'text 1', 'text 2', 'text 2', 'text 3', 'text 3']
    assert saved_texts(workdir) == twice
    if is_edited:
        events[1].update(description='text 2, room 5', timemodified=8)

    changes = []
    for zone in ('America/New_York', 'Europe/Berlin', 'Asia/Kolkata', 'UTC'):
        use_time_zone(zone)
        changes += [*changed_files(run(*configured)[0]), *changed_files(full_sync(*configured)[0])]

    assert [file.modified for file in changes] == [True] * is_edited
    assert saved_texts(workdir) == sorted([*twice, 'text 2, room 5'] if is_edited else twice)


@pytest.mark.parametrize('is_new_event_first', [True, False])
def test_new_event_arrives_beside_one_that_has_a_copy_from_another_time_zone(
    workdir, events, configured, use_time_zone, is_new_event_first
):
    events.append(event(1))
    use_time_zone('Europe/Berlin')
    make_older_archive(configured)
    use_time_zone('UTC')
    full_sync(*configured)
    # In the same second and with the same length
    events.insert(0 if is_new_event_first else 1, event(2))

    use_time_zone('Europe/Berlin')
    full_sync(*configured)

    assert saved_texts(workdir) == ['text 1', 'text 1', 'text 2']


@pytest.mark.parametrize(
    ('is_older_archive', 'listed_links'),
    [(False, ['rooms/33']), (False, ['rooms/33', 'rooms/444']), (True, ['rooms/33', 'rooms/444'])],
)
def test_new_event_that_differs_only_in_its_link_arrives(workdir, events, configured, is_older_archive, listed_links):
    def tutorial(number, link):
        return {**event(number), 'description': f'<a href="https://zoom.example/{link}">Join</a>'}

    saved_links = ['1', 'rooms/22'][: 3 - len(listed_links)]
    events += [tutorial(number, link) for number, link in enumerate(saved_links)]
    if is_older_archive:
        make_older_archive(configured)
    else:
        sync(*configured)
    events[:] = [tutorial(number, link) for number, link in enumerate(listed_links, 10)]

    full_sync(*configured)

    pages = ' '.join(path.read_text('utf-8') for path in workdir.rglob('*.html'))
    assert all(f'/{link}"' in pages for link in [*saved_links, *listed_links])


def test_only_an_entry_of_an_older_version_can_stand_for_an_event_with_another_id(workdir, events, configured):
    events.append(event(1))
    make_older_archive(configured)
    events.append(event(2, changed=6))
    sync(*configured)
    # The student changes the group.
    events[:] = [event(3), event(4, changed=6)]

    full_sync(*configured)

    assert saved_texts(workdir) == ['text 1', 'text 2', 'text 4']


def test_new_event_does_not_replace_a_deleted_one_beside_an_edited_one(workdir, events, configured):
    events += [event(1), event(2)]
    sync(*configured)
    del events[0]
    events[0].update(description='text 2, room 5', timemodified=9)
    events.append(event(3, changed=10))

    full_sync(*configured)

    assert saved_texts(workdir) == ['text 1', 'text 2', 'text 2, room 5', 'text 3']
    assert saved_texts(workdir, '*_old*') == ['text 2']


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('unchanged_lectures', [0, 1, 3])
def test_events_of_another_hour_from_the_same_second_arrive_in_an_older_archive(
    workdir, events, configured, run, unchanged_lectures
):
    "The student changes the group, and the events of both groups were imported in one second."
    week = 7 * 24 * HOUR
    old_group = [{**event(number, 'Tutorial', WINTER + number * week), 'description': ''} for number in range(4)]
    new_group = [{**old, 'id': old['id'] + 10, 'timestart': old['timestart'] + 2 * HOUR} for old in old_group]
    lectures = [
        event(number, f'Lecture {number}', WINTER + number * HOUR) for number in range(20, 20 + unchanged_lectures)
    ]
    exam = event(30, start=SUMMER)
    events += [*old_group, *lectures, exam]
    make_older_archive(configured)
    files = {path: path.read_bytes() for path in workdir.rglob('*.html')}
    events[:] = [*new_group, *lectures, exam]
    exam.update(description='text 30, room 5', timemodified=9)

    changes, _ = run(*configured)
    again, _ = full_sync(*configured)

    assert again == []
    assert sorted(file.modified for file in changed_files(changes)) == [False] * 4 + [True]
    assert len(list(workdir.rglob('*Tutorial.html'))) == 8
    assert saved_texts(workdir, '*_old*') == ['text 30']
    assert all(path.read_bytes() == page for path, page in files.items() if 'Exam' not in path.name)


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('is_first_exam_deleted', [True, False])
def test_new_event_replaces_none_of_another_hour_in_an_older_archive_that_stays_in_its_time_zone(
    workdir, events, configured, run, is_first_exam_deleted
):
    timetable = [event(number, 'Lecture', WINTER + number * 2 * HOUR) for number in (1, 2)]
    for lecture in timetable:
        lecture['description'] = ''
    # A normal sync asks only for events that begin after the newest change.
    newest = event(3, 'Newest', WINTER + 48 * HOUR, changed=WINTER + HOUR)
    events += [event(4, start=WINTER), *timetable, newest]
    make_older_archive(configured)
    if is_first_exam_deleted:
        del events[0]
    events.append(event(5, start=WINTER + 2 * HOUR, changed=WINTER + HOUR + 60))

    run(*configured)

    exams = {path.name: path.read_text('utf-8') for path in workdir.rglob('* Exam*.html')}
    names = [
        datetime.fromtimestamp(start).strftime('%Y.%m.%d %H_%M Exam.html') for start in (WINTER, WINTER + 2 * HOUR)
    ]
    assert sorted(exams) == names
    assert ['text 4' in exams[names[0]], 'text 5' in exams[names[1]]] == [True, True]


@pytest.mark.parametrize('date_in_page', ['Mon Jan  1 10:00:00 2024', 'Montag, 1. Januar 2024 10:00:00'])
def test_lectures_over_the_end_of_summer_time_give_no_second_copy(events, configured, use_time_zone, date_in_page):
    # Every hour, so that two of them have the same local time.
    events += [event(number, 'Lecture', 1729958400 + number * HOUR) for number in range(1, 24)]
    for lecture in events:
        lecture['description'] = 'text'
    use_time_zone('Europe/Berlin')
    make_older_archive(configured, date_in_page)

    changes, _ = full_sync(*configured)

    assert changes == []


@pytest.mark.parametrize('is_same_second', [True, False])
def test_events_with_the_same_start_and_name_are_told_apart_by_their_id(workdir, events, configured, is_same_second):
    events += [event(1), event(2)]
    sync(*configured)
    for number, edited in enumerate(events, 1):
        edited.update(description=f'text {number} new', timemodified=5 + (0 if is_same_second else number))
    if is_same_second:
        # The id is all that differs, and the text has the same length.
        events[:] = [event(3), event(4)]

    changes, _ = full_sync(*configured)
    again, _ = full_sync(*configured)

    assert again == []
    assert saved_texts(workdir) == sorted(
        ['text 1', 'text 2'] + (['text 3', 'text 4'] if is_same_second else ['text 1 new', 'text 2 new'])
    )
    if not is_same_second:
        assert [file.modified for file in changed_files(changes)] == [True, True]
        for new in workdir.rglob('*.html'):
            if 'new' in new.read_text('utf-8'):
                old = new.with_name(f'{new.stem}_old.html').read_text('utf-8')
                assert re.search(r'text \d', old)[0] in new.read_text('utf-8')


def test_postponed_event_that_an_older_version_saved_arrives_only_once(events, configured):
    events.append(event(1))
    sync(*configured)
    events[0].update(timestart=WINTER + 2 * HOUR, timemodified=6)
    sync(*configured)
    execute(configured, "UPDATE files SET content_fileurl = '' WHERE content_timemodified = 6")

    changes, _ = full_sync(*configured)

    assert changes == []


@pytest.mark.parametrize('answer', [{'events': None}, {'events': 'none'}, []])
def test_damaged_list_of_events_stops_nothing(events, configured, fake_moodle, caplog, answer):
    fake_moodle.ws['core_calendar_get_calendar_events'] = lambda form: answer

    sync(*configured)

    assert 'no list of the events' in caplog.text


@pytest.mark.parametrize('damaged_start', [None, 'soon', [1], {}, 1e30, float('nan')])
def test_event_with_a_damaged_start_stops_no_other(workdir, events, configured, fake_moodle, caplog, damaged_start):
    answer = [{**event(1, 'Broken'), 'timestart': damaged_start}, 'no event', {**event(2), 'courseid': []}, event(3)]
    fake_moodle.ws['core_calendar_get_calendar_events'] = lambda form: {'events': answer}

    sync(*configured)

    assert saved_texts(workdir) == ['text 3']
    assert "damaged event 'Broken'" in caplog.text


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


def test_new_event_of_another_hour_from_the_same_second_arrives(workdir, events, configured):
    events.append(event(1))
    make_older_archive(configured)
    events[:] = [event(2, start=WINTER + 2 * HOUR)]

    sync(*configured)

    assert saved_texts(workdir) == ['text 1', 'text 2']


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


def test_edited_event_replaces_the_note_of_an_older_version(workdir, events, configured):
    events.append(event(2, 'Unchanged'))
    make_older_archive(configured)
    events.append(event(1))
    (missing_event,) = changed_files(_fetch(configured))
    missing_event.content_fileurl = ''
    StateRecorder(*configured).store_pending_files([(101, missing_event)])
    events[1].update(description='text 1, room 5', timemodified=9)

    sync(*configured)
    again, _ = sync(*configured)

    assert again == []
    assert saved_texts(workdir) == ['text 1, room 5', 'text 2']
    assert StateRecorder(*configured).get_pending_files() == []


def _fetch(configured):
    return asyncio.run(MoodleService(*configured).fetch_state(StateRecorder(*configured)))


@pytest.mark.parametrize('zone_of_computer', ['Europe/Berlin', 'UTC', 'America/New_York'])
@pytest.mark.parametrize('settings', [('Europe/Berlin', '99'), ('Asia/Kolkata', 'Europe/Berlin')])
def test_event_has_the_time_of_the_moodle_on_every_computer(
    workdir, events, configured, tell_time_zone, use_time_zone, zone_of_computer, settings
):
    events.append(event(1, start=SUMMER, duration=HOUR))
    tell_time_zone(*settings)
    use_time_zone(zone_of_computer)

    sync(*configured)

    (page,) = workdir.rglob('*.html')
    assert page.name == '2024.06.19 11_00 Exam.html'
    text = page.read_text('utf-8')
    assert 'Start: Wednesday, 19 June 2024, 11:00 (Europe/Berlin, UTC+2)' in text
    assert 'End: Wednesday, 19 June 2024, 12:00 (Europe/Berlin, UTC+2)' in text


@pytest.mark.parametrize(
    'answer',
    [
        *(
            {'settings': [{'name': 'timezone', 'value': value}, {'name': 'forcetimezone', 'value': '99'}]}
            for value in (
                '99',
                99,
                '5.5',
                '',
                None,
                [1],
                'Nowhere/City',
                'Europe',
                '../../etc/passwd',
                'a\0b',
                'x' * 999,
            )
        ),
        {'settings': [{'name': 'timezone', 'value': 'Asia/Kolkata'}, {'name': 'forcetimezone', 'value': '5.5'}]},
        {'settings': [None, {}, {'name': ['timezone'], 'value': 'Asia/Kolkata'}]},
        {'settings': 'none'},
        {},
        [],
        None,
        {'exception': 'dml_missing_record_exception', 'errorcode': 'invalidrecord', 'message': 'Unknown function'},
    ],
)
def test_time_of_the_computer_counts_if_moodle_tells_no_usable_time_zone(
    workdir, events, configured, fake_moodle, answer
):
    events.append(event(1))
    fake_moodle.ws['tool_mobile_get_config'] = lambda form: answer

    _, failed = sync(*configured)

    assert failed == []
    (page,) = workdir.rglob('*.html')
    assert page.name == datetime.fromtimestamp(WINTER).strftime('%Y.%m.%d %H_%M Exam.html')


def test_failed_call_does_not_change_the_time_zone(workdir, events, configured, fake_moodle, tell_time_zone):
    events.append(event(1))
    tell_time_zone('Asia/Kolkata')
    sync(*configured)
    del fake_moodle.ws['tool_mobile_get_config']
    events.append(event(2, 'Second', changed=6))

    sync(*configured)

    assert sorted(path.name for path in workdir.rglob('*.html')) == [
        '2024.01.01 14_30 Exam.html',
        '2024.01.01 14_30 Second.html',
    ]


@pytest.mark.parametrize('note', ['{"name": ["x"]}', '{"name": "Nowhere/City"}', '{"na', '[]'])
def test_damaged_note_of_the_time_zone_is_replaced(workdir, events, configured, fake_moodle, tell_time_zone, note):
    events.append(event(1))
    tell_time_zone('Asia/Kolkata')
    sync(*configured)
    execute(configured, f"UPDATE remembered_answers SET answer = '{note}'")
    answer = fake_moodle.ws.pop('tool_mobile_get_config')

    without_answer, _ = sync(*configured)
    fake_moodle.ws['tool_mobile_get_config'] = answer
    sync(*configured)
    del fake_moodle.ws['tool_mobile_get_config']
    events.append(event(2, 'Second', changed=6))
    sync(*configured)

    assert without_answer == []
    assert [path.name for path in workdir.rglob('*Second.html')] == ['2024.01.01 14_30 Second.html']


def test_new_time_zone_of_the_moodle_counts_for_new_events(workdir, events, configured, tell_time_zone):
    events.append(event(1))
    tell_time_zone('Asia/Kolkata')
    sync(*configured)
    tell_time_zone('Europe/Berlin')
    events.append(event(2, 'Second', changed=6))

    changes, _ = sync(*configured)

    assert [file.content_filename for file in changed_files(changes)] == ['2024.01.01 10_00 Second']
    assert len(list(workdir.rglob('*.html'))) == 2


@pytest.mark.parametrize('run', [sync, full_sync])
def test_older_archive_gets_nothing_again_if_computer_and_moodle_have_the_same_time_zone(
    events, configured, tell_time_zone, use_time_zone, run
):
    events += [event(1), event(2, start=SUMMER, changed=6), event(3, start=SUMMER, changed=7, duration=HOUR)]
    use_time_zone('Europe/Berlin')
    make_older_archive(configured)
    tell_time_zone('Europe/Berlin')

    changes = [run(*configured)[0] for _ in range(2)]

    assert changes == [[], []]


@pytest.mark.parametrize('is_older_archive', [True, False])
def test_archive_from_a_computer_in_another_time_zone_than_the_moodle(
    workdir, events, configured, tell_time_zone, use_time_zone, is_older_archive
):
    events += [event(1), event(2, start=SUMMER, changed=6)]
    use_time_zone('UTC')
    if is_older_archive:
        make_older_archive(configured)
    else:
        sync(*configured)
    tell_time_zone('Europe/Berlin')

    changes = [full_sync(*configured)[0] for _ in range(2)]

    # Only events without an address arrive once more.
    assert [len(changed_files(change)) for change in changes] == [2 if is_older_archive else 0, 0]


def test_event_that_a_teacher_moves_has_the_new_time_of_the_moodle(workdir, events, configured, tell_time_zone):
    events.append(event(1))
    tell_time_zone('Asia/Kolkata')
    sync(*configured)
    events[0].update(timestart=WINTER + 2 * HOUR, timemodified=6)

    sync(*configured)
    again, _ = full_sync(*configured)

    assert again == []
    pages = [path.read_text('utf-8') for path in workdir.rglob('*16_30 Exam.html')]
    assert ['Monday, 1 January 2024, 16:30 (Asia/Kolkata, UTC+5:30)' in page for page in pages] == [True]


def test_moodle_before_3_2_is_not_asked_for_its_time_zone(events, configured, fake_moodle, tell_time_zone):
    events.append(event(1))
    tell_time_zone('Asia/Kolkata')
    fake_moodle.site_version = '2016052300'

    sync(*configured)

    assert fake_moodle.calls_of('tool_mobile_get_config') == []
