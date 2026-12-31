"""The page of a calendar event: its words, its dates, and that neither of them counts as a change."""

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from moodle_dl.moodle.event_pages import EventPageBuilder, measure_event_page
from tests.conftest import load_configured, run_cli, sync, write_config
from tests.fake_moodle import section

HOUR = timedelta(hours=1)
SUMMER_TIME = timezone(2 * HOUR)
WINTER_TIME = timezone(HOUR)
EXAM = datetime(2026, 10, 14, 14, 15, tzinfo=SUMMER_TIME)
CHANGE_OF_CLOCK = datetime(2026, 10, 25, tzinfo=SUMMER_TIME)


def full_sync(config, opts):
    return sync(config, replace(opts, full_sync=True))


def texts_of(page):
    return re.findall(r'<div class="attribute"><span[^>]*>[^<]*</span>(.*?)</div>', page)


@pytest.fixture
def moodle_with_events(fake_moodle):
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    start = int(EXAM.timestamp())
    fake_moodle.ws['core_calendar_get_calendar_events'] = {
        'events': [
            {'id': 1, 'name': 'Exam', 'courseid': 101, 'timestart': start, 'timeduration': 5400, 'timemodified': 5},
            # Two with one file name
            {'id': 2, 'name': 'Tutorial', 'courseid': 101, 'timestart': start, 'timemodified': 5},
            {'id': 3, 'name': 'Tutorial', 'courseid': 101, 'timestart': start, 'timemodified': 6},
        ]
    }
    return fake_moodle


@pytest.mark.parametrize(
    ('language', 'title', 'texts'),
    [
        (
            'en',
            'Calendar event',
            [
                'Start: Wednesday, 14 October 2026, 14:15 (UTC+2)',
                'End: Wednesday, 14 October 2026, 15:45 (UTC+2)',
                'Room 5',
                'Activity: quiz',
            ],
        ),
        (
            'de',
            'Termin',
            [
                'Beginn: Mittwoch, 14. Oktober 2026, 14:15 (UTC+2)',
                'Ende: Mittwoch, 14. Oktober 2026, 15:45 (UTC+2)',
                'Room 5',
                'Aktivität: quiz',
            ],
        ),
    ],
)
def test_page_has_words_and_dates_in_one_language(language, title, texts):
    page = EventPageBuilder(language).build('Exam', EXAM, EXAM + 1.5 * HOUR, 'Room 5', 'quiz')

    assert texts_of(page) == texts
    assert f'<title>{title}</title>' in page


def test_german_names_of_all_months_and_days():
    pages = EventPageBuilder('de')
    days = [datetime(2026, month, month, tzinfo=UTC) for month in range(1, 13)]

    dates = [texts_of(pages.build('Exam', day, day, None, None))[0] for day in days]

    months = 'Januar Februar März April Mai Juni Juli August September Oktober November Dezember'.split()
    assert [date.split()[3] for date in dates] == months
    weekdays = {'Montag,', 'Dienstag,', 'Mittwoch,', 'Donnerstag,', 'Freitag,', 'Samstag,', 'Sonntag,'}
    assert {date.split()[1] for date in dates} <= weekdays


@pytest.mark.parametrize(
    ('start', 'end', 'english', 'german'),
    [
        (
            EXAM.replace(hour=0, minute=0),
            EXAM.replace(day=15, hour=0, minute=0),
            ['All day: Wednesday, 14 October 2026'],
            ['Ganztägig: Mittwoch, 14. Oktober 2026'],
        ),
        # This day has 25 hours.
        (
            CHANGE_OF_CLOCK,
            datetime(2026, 10, 26, tzinfo=WINTER_TIME),
            ['All day: Sunday, 25 October 2026'],
            ['Ganztägig: Sonntag, 25. Oktober 2026'],
        ),
        # A deadline at midnight
        (
            EXAM.replace(hour=0, minute=0),
            EXAM.replace(hour=0, minute=0),
            ['Start: Wednesday, 14 October 2026, 00:00 (UTC+2)'],
            ['Beginn: Mittwoch, 14. Oktober 2026, 00:00 (UTC+2)'],
        ),
        # Half an hour that ends before it starts on the clock
        (
            CHANGE_OF_CLOCK.replace(hour=2, minute=45),
            CHANGE_OF_CLOCK.replace(hour=2, minute=15, tzinfo=WINTER_TIME),
            ['Start: Sunday, 25 October 2026, 02:45 (UTC+2)', 'End: Sunday, 25 October 2026, 02:15 (UTC+1)'],
            ['Beginn: Sonntag, 25. Oktober 2026, 02:45 (UTC+2)', 'Ende: Sonntag, 25. Oktober 2026, 02:15 (UTC+1)'],
        ),
    ],
)
def test_times_that_are_easy_to_misread(start, end, english, german):
    pages = [EventPageBuilder(language).build('Exam', start, end, None, None) for language in ('en', 'de')]

    assert [texts_of(page) for page in pages] == [english, german]


@pytest.mark.parametrize(
    ('offset', 'text'), [(0, 'UTC'), (330, 'UTC+5:30'), (-210, 'UTC-3:30'), (-300, 'UTC-5'), (825, 'UTC+13:45')]
)
def test_offset_of_every_time_zone_is_readable(offset, text):
    start = datetime(2026, 10, 14, 14, 15, tzinfo=timezone(timedelta(minutes=offset)))

    page = EventPageBuilder('en').build('Exam', start, start, None, None)

    assert texts_of(page) == [f'Start: Wednesday, 14 October 2026, 14:15 ({text})']


def test_end_in_the_hour_that_the_clock_repeats_is_not_lost():
    start, end = (datetime.fromtimestamp(time, ZoneInfo('Europe/Berlin')) for time in (1792888200, 1792891800))

    page = EventPageBuilder('en').build('Exam', start, end, None, None)

    assert texts_of(page) == [
        'Start: Sunday, 25 October 2026, 02:30 (Europe/Berlin, UTC+2)',
        'End: Sunday, 25 October 2026, 02:30 (Europe/Berlin, UTC+1)',
    ]


def test_size_of_an_event_is_the_one_that_archives_have():
    "Another size reports every saved event as changed. The numbers come from version 2.3.13."
    assert measure_event_page('Exam', 1704099600, 1704103200, '<p>text</p>', 'quiz') == 1297
    assert measure_event_page('Exam', 1704099600, 1704099600, None, None) == 1045


@pytest.mark.parametrize('run', [sync, full_sync])
def test_another_language_loads_and_reports_nothing_again(workdir, moodle_with_events, run):
    config, opts = load_configured(workdir, moodle_with_events, download_calendars=True, language='de')
    sync(config, opts)
    pages = {path: path.read_bytes() for path in workdir.rglob('*.html')}

    changes = []
    for language in ('en', 'de'):
        config.set_property('language', language)
        changes += run(config, opts)[0]

    assert changes == []
    assert {path: path.read_bytes() for path in workdir.rglob('*.html')} == pages
    assert len(pages) == 3


@pytest.mark.parametrize(
    ('options', 'word'),
    [
        ({'language': 'de'}, 'Beginn: '),
        ({'language': 'en'}, 'Start: '),
        # As in cron, after the window or the wizard saved the language of the system
        ({'language': 'system', 'system_language': 'de'}, 'Beginn: '),
    ],
)
def test_command_line_without_a_locale_uses_the_language_of_the_config(
    workdir, moodle_with_events, monkeypatch, options, word
):
    monkeypatch.setenv('LC_ALL', 'C')
    write_config(workdir, moodle_with_events, download_calendars=True, **options)

    result = run_cli('--path', str(workdir))

    assert result.returncode == 0, result.stderr
    (exam,) = workdir.rglob('*Exam.html')
    assert word in exam.read_text('utf-8')
