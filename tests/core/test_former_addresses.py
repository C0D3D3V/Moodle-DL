"""Which addresses in the archive are former ones of this Moodle, and what is the same there and here."""

import asyncio
import json

import pytest

from moodle_dl.answer_store import AnswerStore
from moodle_dl.database import StateRecorder
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle import hosts
from moodle_dl.moodle.always_skip import always_skip_key
from moodle_dl.moodle.former_addresses import find_former_addresses
from moodle_dl.moodle.hosts import name_of, name_of_address
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.moved_addresses import MovedAddresses
from moodle_dl.moodle.pending_files import add_pending_files, note_files_listed_only_once
from moodle_dl.moodle.question_to_old_address import OldAddressAnswer
from moodle_dl.moodle.quiz_list import NAME_OF_NOTE as NOTE
from moodle_dl.moodle.saved_addresses import use_saved_addresses
from moodle_dl.types import Course, File
from tests.conftest import load_configured
from tests.fake_moodle import resource_module, section
from tests.moved_moodle import parse
from tests.run_time import check_that_work_grows_with_length

OLD_SITE, NEW_SITE, NEWEST_SITE = 'http://old.example/', 'http://new.example/', 'http://newest.example/'
PAGE_IN_A_POST = 'mod/page/view.php?id=9'


NOW = 1_800_000_000
OTHER, HERE, UNKNOWN = OldAddressAnswer.OTHER_MOODLE, OldAddressAnswer.MOVED_HERE, OldAddressAnswer.UNKNOWN


def find(moodle_url, listed, archive, notes, answers=None, asked=None, now=NOW):
    """
    @param answers: By the site, what it answers. Nobody answers at all others.
    @param asked: Gets the sites that were asked
    """

    async def ask(address, _current_addresses):
        if asked is not None:
            asked.append(address.url_base)
        return (answers or {}).get(address.url_base, UNKNOWN)

    return asyncio.run(find_former_addresses(moodle_url, listed, archive, notes, ask, now))


def note_a_link(database, link_of_post):
    note_files_listed_only_once([(101, link_of_post)], database)


def link_of_a_post(base):
    link_of_post = link(f'{base}{PAGE_IN_A_POST}', module_id=450)
    link_of_post.module_modname = 'cookie_mod-description-forum'
    return link_of_post


def resource(base, module_id=501, path='11/mod_resource/content/1/notes.pdf', time=5, name='Notes', course_id=101):
    return File(
        module_id=module_id,
        section_name='Week 1',
        section_id=11,
        module_name=name,
        content_filepath='/',
        content_filename='notes.pdf',
        content_fileurl=f'{base}webservice/pluginfile.php/{path}?forcedownload=1',
        content_filesize=14,
        content_timemodified=time,
        module_modname='resource',
        content_type='file',
        content_isexternalfile=False,
    )


def link(address, module_id=502):
    return File(
        module_id=module_id,
        section_name='Week 1',
        section_id=11,
        module_name='Hint',
        content_filepath='/',
        content_filename=address,
        content_fileurl=address,
        content_filesize=0,
        content_timemodified=0,
        module_modname='cookie_mod-description-label',
        content_type='description-url',
        content_isexternalfile=True,
    )


def description(module_id, text_hash, size):
    return File(
        module_id=module_id,
        section_name='Week 1',
        section_id=11,
        module_name='Hint',
        content_filepath='/',
        content_filename='Hint',
        content_fileurl='',
        content_filesize=size,
        content_timemodified=0,
        module_modname='label',
        content_type='description',
        content_isexternalfile=False,
        file_hash=text_hash,
    )


def activity(module_id, name='Hint', modname='label'):
    "An entry without an address"
    file = description(module_id, 'x', 1)
    file.module_name, file.module_modname = name, modname
    return file


def listing(*activities, site=NEW_SITE):
    "What the Moodle lists: the resource that proves that it is the same, and these activities"
    listed = contents(site)
    listed[101][0]['modules'] += [
        {'id': file.module_id, 'name': file.module_name, 'modname': file.module_modname} for file in activities
    ]
    return listed


def as_stored(note):
    return json.loads(json.dumps(note))


def course(files, course_id=101):
    return Course(course_id, 'Algebra', files, naming=FileNaming(restricted=False))


def contents(base, module_id=501, course_id=101, **changes):
    address = f'{base}webservice/pluginfile.php/11/mod_resource/content/3/notes.pdf?forcedownload=1'
    return {
        course_id: [section(11, 'Week 1', [resource_module(module_id, 'Notes', address, 'notes.pdf', 14, 5) | changes])]
    }


def parse_with_folder(address):
    host, _, folder = address.removeprefix('http://').partition('/')
    site = parse(f'http://{host}')
    return type(site)(True, host, f'/{folder}')


@pytest.mark.parametrize('is_listed', [True, False], ids=['full sync', 'normal sync'])
def test_a_link_of_a_post_that_failed_before_the_move_is_asked_for_at_the_new_address(workdir, fake_moodle, is_listed):
    config, opts = load_configured(
        workdir, fake_moodle, download_forums=True, download_links_in_descriptions=True, download_also_with_cookie=True
    )
    database = StateRecorder(config, opts)
    note_a_link(database, link_of_a_post(OLD_SITE))
    addresses = MovedAddresses(find(parse(NEW_SITE), contents(NEW_SITE), [course([resource(OLD_SITE)])], {}))
    courses = [course([link_of_a_post(NEW_SITE)] if is_listed else [])]

    saved = use_saved_addresses(courses, database, addresses, [])
    changes = add_pending_files(list(courses), courses, database, config, parse(NEW_SITE), addresses)

    assert saved == []
    [file] = changes[0].files
    assert (file.content_fileurl, file.content_filename) == (f'{NEW_SITE}{PAGE_IN_A_POST}',) * 2
    assert file.pending_id is not None


def test_a_link_that_needs_cookies_is_not_asked_for_at_another_moodle(workdir, fake_moodle, caplog):
    config, opts = load_configured(
        workdir, fake_moodle, download_forums=True, download_links_in_descriptions=True, download_also_with_cookie=True
    )
    database = StateRecorder(config, opts)
    note_a_link(database, link_of_a_post(OLD_SITE))
    addresses = MovedAddresses(find(parse(NEW_SITE), contents(NEW_SITE), [], {}))
    courses = [course([])]

    assert add_pending_files([], courses, database, config, parse(NEW_SITE), addresses) == []

    assert '1 files of earlier runs are skipped' in caplog.text


@pytest.mark.parametrize('has_evidence_of_a_third_one', [False, True])
def test_two_moodles_with_the_same_small_ids_and_usual_names_have_nothing_to_do_with_each_other(
    has_evidence_of_a_third_one,
):
    kinds = [('Announcements', 'forum'), ('Notes', 'resource'), ('Exercise 1', 'assign'), ('Exam', 'quiz')]
    there = [resource(OLD_SITE, 6, '16/mod_resource/content/1/notes.pdf', time=9)]
    here = [activity(2 + position, *kind) for position, kind in enumerate(kinds * 3)]
    listed = listing(*here)
    if has_evidence_of_a_third_one:
        there.append(resource(NEWEST_SITE))

    addresses = find(parse(NEW_SITE), listed, [course([*there, *here])], {})

    assert not addresses.is_known(OLD_SITE)
    assert addresses.is_known(NEWEST_SITE) is has_evidence_of_a_third_one


@pytest.mark.parametrize(
    ('entries', 'listed', 'is_the_same'),
    [
        ([resource(OLD_SITE)], contents(NEW_SITE), True),
        ([], contents(NEW_SITE), False),
        ([resource(OLD_SITE, time=6)], contents(NEW_SITE), False),
        ([resource(OLD_SITE, time=0)], contents(NEW_SITE, contents=[]), False),
        ([resource(OLD_SITE, path='12/mod_resource/content/1/notes.pdf')], contents(NEW_SITE), False),
        ([resource(OLD_SITE)], contents(NEW_SITE, course_id=102), False),
        ([resource(OLD_SITE)], contents(NEW_SITE, contextid=11), True),
        # One file is the same, but an older activity has the same id and another type, course or context.
        ([resource(OLD_SITE), resource(OLD_SITE, 400, '12/mod_resource/content/1/b.pdf', name='B')], 'label', False),
        (
            [resource(OLD_SITE), resource(OLD_SITE, 400, '12/mod_resource/content/1/b.pdf', name='B')],
            'other course',
            False,
        ),
        (
            [resource(OLD_SITE), resource(OLD_SITE, 400, '12/mod_resource/content/1/b.pdf', name='B')],
            'other context',
            False,
        ),
        ([resource(OLD_SITE), resource(OLD_SITE, 400, '12/mod_resource/content/1/b.pdf', name='B')], 'same', True),
    ],
)
def test_only_evidence_makes_it_the_same_moodle(entries, listed, is_the_same):
    if isinstance(listed, str):
        second = {
            'label': {'id': 400, 'name': 'B', 'modname': 'label', 'contextid': 12},
            'other course': {'id': 400, 'name': 'B', 'modname': 'resource', 'contextid': 12},
            'other context': {'id': 400, 'name': 'B', 'modname': 'resource', 'contextid': 13},
            'same': {'id': 400, 'name': 'B', 'modname': 'resource', 'contextid': 12},
        }[listed]
        is_in_other_course = listed == 'other course'
        listed = contents(NEW_SITE) | {102: [section(12, 'Week 1', [])]}
        listed[102 if is_in_other_course else 101][0]['modules'].append(second)

    addresses = find(parse(NEW_SITE), listed, [course(entries)], {})

    assert addresses.has_same_answer(OLD_SITE, 501, 'x') is is_the_same
    page = f'{OLD_SITE}mod/quiz/view.php?id=9'
    assert (MovedAddresses(addresses).to_current_address(page) == page) is not is_the_same


@pytest.mark.parametrize('damage', [None, 'text', [None], [{'modules': None}], [{'modules': [{'id': None}, 'x']}]])
def test_a_damaged_course_is_no_evidence(damage):
    addresses = find(parse(NEW_SITE), {101: damage}, [course([resource(OLD_SITE)])], {})

    assert addresses.addresses == []


def test_only_answers_that_are_the_same_come_from_another_address(tmp_path):
    database = str(tmp_path / 'state.db')
    there = AnswerStore(database, OLD_SITE, 7)
    there.save(1, 'a', {'from': 'there'}, 10, False)
    there.save(2, 'a', {'from': 'there'}, 20, False)

    here = AnswerStore(database, NEW_SITE, 7, lambda _site, module_id, _request: module_id == 1)

    assert here.load(1, 'a').answer == {'from': 'there'}
    assert here.load(1, 'a').other_site_url == OLD_SITE
    assert here.load(2, 'a') is None
    assert here.load_times() == {1: 10}
    assert AnswerStore(database, NEW_SITE, 8, lambda *_: True).load(1, 'a') is None


def test_an_answer_of_the_old_address_that_is_used_is_not_deleted(tmp_path):
    database = str(tmp_path / 'state.db')
    AnswerStore(database, OLD_SITE, 7).save(1, 'a', {}, 10, False)
    store = AnswerStore(database, NEW_SITE, 7, lambda *_: True)
    with store._transaction() as cursor:
        cursor.execute('UPDATE remembered_answers SET last_used = 0')

    store.mark_as_used([(1, 'a')])
    store.delete_unused_for(days=1)

    assert store.load(1, 'a') is not None


def test_a_new_answer_counts_although_the_clock_was_wrong_before(tmp_path):
    database = str(tmp_path / 'state.db')
    there = AnswerStore(database, OLD_SITE, 7)
    there.save(1, 'a', {'from': 'there'}, 10, False)
    with there._transaction() as cursor:
        cursor.execute('UPDATE remembered_answers SET last_used = 9000000000')
    here = AnswerStore(database, NEW_SITE, 7, lambda *_: True)

    here.save(1, 'a', {'from': 'here'}, 20, False)
    here.mark_as_used([(1, 'a')])

    assert here.load(1, 'a').answer == {'from': 'here'}


@pytest.mark.parametrize(
    ('new', 'text', 'expected'),
    [
        ('http://b.example/', 'see http://b.example/x', 'see https://a.example/m/x'),
        ('http://b.example/', 'see http://b.example.', 'see https://a.example/m.'),
        ('http://b.example/', 'http%3A%2F%2Fb.example%2Fx', 'https%3A%2F%2Fa.example%2Fm%2Fx'),
        ('http://b.example/', 'http://b.example.org/x', None),
        ('http://b.example/', 'http://b.example:81/x', None),
        ('http://b.example/', 'http://a-b.example/x', None),
    ],
)
def test_only_the_whole_address_is_replaced(new, text, expected):
    old = 'https://a.example/m/'
    addresses = find(parse(new), contents(new), [course([resource(old)])], {})

    assert (
        (expected in MovedAddresses(addresses).with_other_addresses(text))
        if expected
        else not [*MovedAddresses(addresses).with_other_addresses(text)]
    )


def test_a_skipped_link_stays_skipped(workdir, fake_moodle):
    addresses = find(parse(NEW_SITE), contents(NEW_SITE), [course([resource(OLD_SITE)])], {})
    skipped, other = (link(f'{NEW_SITE}mod/quiz/view.php?id={id_}') for id_ in (9, 10))
    skipped_before = link(f'{OLD_SITE}mod/quiz/view.php?id=9')
    database = StateRecorder(*load_configured(workdir, fake_moodle))

    saved = use_saved_addresses(
        [course([skipped, other])], database, MovedAddresses(addresses), [always_skip_key(101, skipped_before)]
    )

    assert (skipped.content_fileurl, skipped.content_filename) == (skipped_before.content_fileurl,) * 2
    assert saved == [(skipped, f'{NEW_SITE}mod/quiz/view.php?id=9')]
    assert other.content_fileurl.startswith(NEW_SITE)


def test_the_comparison_grows_with_the_number_of_texts(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle)
    addresses = find(parse(NEW_SITE), contents(NEW_SITE), [course([resource(OLD_SITE)])], {})
    database = StateRecorder(config, opts)
    database.get_pending_files = list

    def compare(length):
        count = length // 20
        database.get_stored_files = lambda: [course([description(502, f'hash {i}', i) for i in range(count)])]
        listed = [description(502, f'other hash {i}', i) for i in range(count)]
        for file in listed:
            file.text_content = file.hash_input = f'<a href="{NEW_SITE}">{file.hash}</a>'
        use_saved_addresses([course(listed)], database, MovedAddresses(addresses), [])

    check_that_work_grows_with_length(compare)


@pytest.mark.parametrize(('before', 'after'), [('/moodle', ''), ('', '/moodle'), ('/a', '/b')])
def test_another_folder_brings_nothing(before, after):
    "The fake site has no folders, so only the comparison is asked."
    old, new = (f'http://uni.example{folder}/' for folder in (before, after))
    entries = [resource(old), link(f'{old}mod/quiz/view.php?id=9'), link('http://uni.example/wiki/x')]
    addresses = find(parse_with_folder(new), contents(new), [course(entries)], {})

    for entry in entries[1:]:
        moved = MovedAddresses(addresses).to_current_address(entry.content_fileurl)
        assert entry.content_fileurl in {moved, *MovedAddresses(addresses).with_other_addresses(moved)}
    assert MovedAddresses(addresses).to_current_address('http://uni.example/wiki/x') == 'http://uni.example/wiki/x'
    assert (
        MovedAddresses(addresses).to_current_address(f'{old}mod/quiz/view.php?id=9#a')
        == f'{new}mod/quiz/view.php?id=9#a'
    )


# --- What the old address answers ---


@pytest.mark.parametrize(('answer', 'is_the_same'), [(HERE, True), (UNKNOWN, True), (OTHER, False)])
def test_an_address_where_another_moodle_answers_is_no_former_one(answer, is_the_same):
    found = find(parse(NEW_SITE), listing(), [course([resource(OLD_SITE)])], {}, {OLD_SITE: answer})

    assert found.is_known(OLD_SITE) is is_the_same
    assert found.addresses == ([OLD_SITE.rstrip('/')] if is_the_same else [])
    assert found.has_just_moved is is_the_same


def test_only_addresses_with_evidence_are_asked():
    asked = []
    unrelated = resource('http://unrelated.example/', 700, '99/mod_resource/content/1/x.pdf')

    find(parse(NEW_SITE), listing(), [course([resource(OLD_SITE), unrelated, resource(NEW_SITE)])], {}, asked=asked)

    assert asked == [OLD_SITE]


@pytest.mark.parametrize('noted_at', [OLD_SITE, NEW_SITE])
def test_two_moodles_that_ran_at_the_same_time_stay_two_and_are_not_asked_again(noted_at):
    archive = [course([resource(OLD_SITE)])]
    other = NEW_SITE if noted_at == OLD_SITE else OLD_SITE
    note = as_stored(find(parse(noted_at), listing(site=noted_at), archive, {}, {other: OTHER}).note)
    # The file of the original is no sign of the copy.
    note = note if note['moodles'] else {'moodles': [{'addresses': [other], 'answer': str(OTHER)}]}

    for site in (OLD_SITE, NEW_SITE):
        asked = []
        found = find(parse(site), listing(site=site), archive, {noted_at: note}, asked=asked)
        assert (asked, found.addresses) == ([], [])


@pytest.mark.parametrize(
    ('answer', 'days', 'last_site', 'is_asked'),
    [
        (UNKNOWN, 0, NEW_SITE, False),
        (UNKNOWN, 1, NEW_SITE, True),
        # The clock was wrong.
        (UNKNOWN, -9, NEW_SITE, True),
        (HERE, 99, NEW_SITE, False),
        (HERE, 0, OLD_SITE, True),
        (UNKNOWN, 0, OLD_SITE, True),
    ],
)
def test_when_an_address_is_asked_again(answer, days, last_site, is_asked):
    archive = [course([resource(OLD_SITE)])]
    note = as_stored(find(parse(NEW_SITE), listing(), archive, {}, {OLD_SITE: answer}).note)
    notes = {OLD_SITE: {}, NEW_SITE: note} if last_site == NEW_SITE else {NEW_SITE: note, OLD_SITE: {}}
    asked = []

    find(parse(NEW_SITE), listing(), archive, notes, asked=asked, now=NOW + days * 24 * 60 * 60)

    assert bool(asked) is is_asked


def test_an_address_is_asked_several_times_again_after_the_student_was_elsewhere():
    archive = [course([resource(OLD_SITE)])]
    note = as_stored(find(parse(NEW_SITE), listing(), archive, {}).note)
    note['moodles'][0]['questions'] = 5

    back = find(parse(NEW_SITE), listing(), archive, {NEW_SITE: note, OLD_SITE: {}})

    assert back.note['moodles'][0]['questions'] == 1


def test_after_a_copy_has_moved_only_the_copy_counts_there():
    "Nobody answers at the old addresses any more. The original and its copy were seen at the same time before."
    archive = [course([resource(OLD_SITE)])]
    at_copy = as_stored(find(parse(NEW_SITE), listing(), archive, {}, {OLD_SITE: OTHER}).note)

    found = find(parse(NEWEST_SITE), listing(site=NEWEST_SITE), archive, {NEW_SITE: at_copy})

    assert found.addresses == [NEW_SITE.rstrip('/')]


# --- What is the same there and here ---


@pytest.mark.parametrize(
    ('archive', 'listed', 'same_ids'),
    [
        ([activity(600)], [activity(600)], [501, 600, 700]),
        ([activity(600)], [activity(600, 'Other name')], [501, 700]),
        # A later file with the same name proves that the first one has only got another name.
        (
            [activity(600), resource(OLD_SITE, 650, '12/mod_resource/content/1/b.pdf')],
            [activity(600, 'Other name'), activity(650, 'Notes', 'resource')],
            [501, 600, 700],
        ),
        # A text does not, because it can come from here.
        ([activity(600), activity(650)], [activity(600, 'Other name'), activity(650)], [501, 700]),
        ([activity(600)], [], [501, 600, 700]),
        ([activity(600)], [activity(600, modname='quiz'), activity(601)], [501]),
        ([activity(600, 'Exam', 'other')], [activity(600, 'Exam')], [501, 600, 700]),
        ([activity(600, 'Hint', 'url_description')], [activity(600)], [501, 600, 700]),
        ([activity(400, 'Hint', 'label')], [activity(400, 'Hint', 'quiz')], []),
        ([activity('x')], [activity(600)], [501, 600, 700]),
    ],
)
def test_nothing_after_an_activity_that_became_another_one_counts(archive, listed, same_ids):
    listed = listing(*listed, activity(9999, modname='label'))

    found = find(parse(NEW_SITE), listed, [course([resource(OLD_SITE), *archive])], {})

    assert [id_ for id_ in (501, 600, 700) if found.has_same_answer(OLD_SITE, id_, 'x')] == same_ids
    assert not found.has_same_answer(OLD_SITE, 'x', 'x')


def test_the_first_other_activity_stays_known_after_its_entry_was_replaced():
    archive = [resource(OLD_SITE), activity(600)]
    listed = listing(activity(600, modname='quiz'), activity(1, modname='label'))
    note = as_stored(find(parse(NEW_SITE), listed, [course(archive)], {}).note)
    replaced = [course([archive[0], activity(600, modname='quiz')])]

    later = find(parse(NEW_SITE), listed, replaced, {NEW_SITE: note})
    back = find(parse(OLD_SITE), listing(site=OLD_SITE), replaced, {NEW_SITE: note})
    after_a_move = find(parse(NEWEST_SITE), listing(site=NEWEST_SITE), replaced, {NEW_SITE: note})

    for found, site in ((later, NEW_SITE), (after_a_move, NEWEST_SITE)):
        assert (found.is_same_activity(OLD_SITE, 599), found.is_same_activity(OLD_SITE, 600)) == (True, False)
        assert found.is_same_activity(site, 600)
    assert after_a_move.is_same_activity(NEW_SITE, 600)
    assert (back.is_same_activity(NEW_SITE, 599), back.is_same_activity(NEW_SITE, 600)) == (True, False)


@pytest.mark.parametrize(
    ('modname', 'course_id', 'context_id'), [('label', 101, 12), ('resource', 102, 12), ('resource', 101, 13)]
)
def test_a_new_file_with_another_type_course_or_context_is_another_activity(modname, course_id, context_id):
    new_file = resource(OLD_SITE, 600, '12/mod_resource/content/1/b.pdf', name='B')
    listed = listing() | {102: [section(12, 'Week 1', [])]}
    listed[course_id][0]['modules'].append({'id': 600, 'name': 'B', 'modname': modname, 'contextid': context_id})

    found = find(parse(NEW_SITE), listed, [course([resource(OLD_SITE), new_file])], {})

    assert [id_ for id_ in (501, 600) if found.is_same_activity(OLD_SITE, id_)] == [501]


@pytest.mark.parametrize(
    ('module_id', 'name', 'is_the_same'),
    [(400, 'Any', True), (600, 'Exam', True), (600, 'Exam of the original', False), ('x', 'Exam', False)],
)
def test_the_note_of_quizzes_counts_only_with_the_same_quizzes(module_id, name, is_the_same):
    listed = listing(activity(600, 'Exam', 'quiz'))
    addresses = MovedAddresses(find(parse(NEW_SITE), listed, [course([resource(OLD_SITE)])], {}))
    note = {'quizzes': [{'coursemodule': module_id, 'name': name, 'introfiles': []}]}

    assert addresses.to_current_answer(OLD_SITE, 101, NOTE, note) == (note if is_the_same else None)


# --- Notes ---


@pytest.mark.parametrize(
    'damage',
    [
        {},
        {'moodles': None},
        {'moodles': [None, 'x', {'addresses': None}]},
        {'moodles': [{'addresses': ['http://[', 5, 'x', None], 'answer': 'other moodle'}]},
        {'moodles': [{'addresses': [OLD_SITE], 'answer': [], 'asked_at': 'x', 'questions': {}, 'first_other_id': -1}]},
        {'moodles': [{'addresses': [OLD_SITE], 'answer': 'x', 'asked_at': None, 'first_other_id': float('inf')}]},
    ],
)
@pytest.mark.parametrize('site', [NEW_SITE, OLD_SITE, 'http://[', ''])
def test_a_damaged_note_changes_nothing(damage, site):
    archive = [course([resource(OLD_SITE), activity(600)])]

    with_note, without_note = (
        find(parse(NEW_SITE), listing(activity(600)), archive, notes) for notes in ({site: damage}, {})
    )

    assert with_note.note == without_note.note
    assert with_note.is_same_activity(OLD_SITE, 600)


def test_an_archive_that_never_moved_is_not_read_for_it(workdir, fake_moodle, monkeypatch):
    config, opts = load_configured(workdir, fake_moodle)
    database = StateRecorder(config, opts)
    database.new_file(resource(NEW_SITE.upper()), 101, 'Algebra')
    database.new_file(link('https://other.example/x'), 101, 'Algebra')
    monkeypatch.setattr(database, 'get_stored_files', lambda: pytest.fail('All entries were read'))

    found = asyncio.run(
        MoodleService(config, opts)._find_former_addresses(contents(NEW_SITE), database, parse(NEW_SITE), 7)
    )

    assert found.addresses == []
    assert database.has_moodle_files_outside_of(OLD_SITE)


def test_the_name_of_an_address_is_found_once_for_all_files(monkeypatch):
    asked = []
    monkeypatch.setattr(hosts, 'name_of', lambda url: (asked.append(url), name_of(url))[1])
    name_of_address.cache_clear()
    entries = [resource(OLD_SITE, 501 + position) for position in range(500)]

    find(parse(NEW_SITE), contents(NEW_SITE), [course(entries)], {})

    assert len(asked) < 10
