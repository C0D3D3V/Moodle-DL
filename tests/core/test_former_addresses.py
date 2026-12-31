"""Which addresses in the archive are former ones of this Moodle, and what is the same there and here."""

import json

import pytest

from moodle_dl.answer_store import AnswerStore
from moodle_dl.database import StateRecorder
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle import former_addresses
from moodle_dl.moodle.always_skip import always_skip_key
from moodle_dl.moodle.former_addresses import find_former_addresses
from moodle_dl.moodle.hosts import name_of
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.moved_addresses import MovedAddresses
from moodle_dl.moodle.pending_files import add_pending_files, note_files_listed_only_once
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE
from moodle_dl.moodle.quiz_list import NAME_OF_NOTE as NOTE
from moodle_dl.moodle.saved_addresses import use_saved_addresses
from moodle_dl.types import Course, File
from tests.conftest import load_configured
from tests.fake_moodle import resource_module, section
from tests.moved_moodle import parse
from tests.run_time import check_that_work_grows_with_length

OLD_SITE, NEW_SITE, NEWEST_SITE = 'http://old.example/', 'http://new.example/', 'http://newest.example/'
PAGE_IN_A_POST = 'mod/page/view.php?id=9'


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
    addresses = MovedAddresses(
        find_former_addresses(parse(NEW_SITE), contents(NEW_SITE), [course([resource(OLD_SITE)])], {})
    )
    courses = [course([link_of_a_post(NEW_SITE)] if is_listed else [])]

    saved = use_saved_addresses(courses, database, addresses, [])
    changes = add_pending_files(list(courses), courses, database, config, parse(NEW_SITE), addresses)

    assert saved == []
    [file] = changes[0].files
    assert (file.content_fileurl, file.content_filename) == (f'{NEW_SITE}{PAGE_IN_A_POST}',) * 2
    assert file.pending_id is not None


def test_an_external_link_to_the_original_of_a_copy_stays_when_it_is_tried_again(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, download_forums=True, download_links_in_descriptions=True)
    database = StateRecorder(config, opts)
    external_link = link_of_a_post(OLD_SITE)
    external_link.module_modname = 'url-description-forum'
    note_a_link(database, external_link)
    addresses = MovedAddresses(
        find_former_addresses(parse(NEW_SITE), contents(NEW_SITE), [course([resource(OLD_SITE)])], {})
    )

    [change] = add_pending_files([], [course([])], database, config, parse(NEW_SITE), addresses)

    assert [file.content_fileurl for file in change.files] == [f'{OLD_SITE}{PAGE_IN_A_POST}']


def test_a_link_that_needs_cookies_is_not_asked_for_at_another_moodle(workdir, fake_moodle, caplog):
    config, opts = load_configured(
        workdir, fake_moodle, download_forums=True, download_links_in_descriptions=True, download_also_with_cookie=True
    )
    database = StateRecorder(config, opts)
    note_a_link(database, link_of_a_post(OLD_SITE))
    addresses = MovedAddresses(find_former_addresses(parse(NEW_SITE), contents(NEW_SITE), [], {}))
    courses = [course([])]

    assert add_pending_files([], courses, database, config, parse(NEW_SITE), addresses) == []

    assert '1 files of earlier runs are skipped' in caplog.text


@pytest.mark.parametrize(
    ('target', 'is_moved'),
    [
        ('mod/forum/view.php?id=400', True),
        ('mod/forum/view.php?id=700', True),
        ('mod/forum/view.php?id=701', False),
        ('pluginfile.php/10/mod_resource/content/1/a.pdf', True),
        ('pluginfile.php/70/mod_forum/intro/a.pdf', True),
        ('pluginfile.php/71/mod_forum/intro/a.pdf', False),
        ('course/view.php?id=101', True),
    ],
)
def test_a_link_to_what_exists_only_in_the_original_stays(target, is_moved):
    listed = contents(NEW_SITE)
    listed[101][0]['modules'].append({'id': 700, 'name': 'Forum', 'modname': 'forum', 'contextid': 70})
    addresses = MovedAddresses(find_former_addresses(parse(NEW_SITE), listed, [course([resource(OLD_SITE)])], {}))

    base = NEW_SITE if is_moved else OLD_SITE
    assert addresses.to_current_address(f'{OLD_SITE}{target}') == f'{base}{target}'


def test_new_activities_of_a_copy_do_not_count_for_the_original_after_a_change_by_turns():
    "What a run at the copy has saved does not come from the original."
    archive = [resource(OLD_SITE)]
    listed = contents(NEW_SITE)
    note = find_former_addresses(parse(NEW_SITE), listed, [course(archive)], {}).to_note()
    listed[101][0]['modules'].append({'id': 700, 'name': 'Hint', 'modname': 'label'})

    addresses = find_former_addresses(
        parse(NEW_SITE), listed, [course([*archive, description(700, 'x', 1)])], {NEW_SITE: note}
    )

    assert not addresses.is_same_activity(OLD_SITE, 700)


@pytest.mark.parametrize(
    'damage',
    [
        {'moodles': None},
        {'moodles': [None, 'x', {'addresses': None}]},
        {'moodles': [{'addresses': ['http://[', 5, 'x', None], 'last_module_id': 9}]},
        {'moodles': [{'addresses': [OLD_SITE], 'last_module_id': 'x', 'not_listed': 5}]},
        {'moodles': [{'addresses': [OLD_SITE], 'last_module_id': float('inf'), 'last_context_id': {}}]},
    ],
)
@pytest.mark.parametrize('site', [NEW_SITE, OLD_SITE, 'http://[', ''])
def test_a_damaged_note_changes_nothing(damage, site):
    listed = contents(NEW_SITE)
    listed[101][0]['modules'].append({'id': 600, 'name': 'Hint', 'modname': 'label'})
    archive = [course([resource(OLD_SITE), description(600, 'x', 1)])]

    with_note, without_note = (
        find_former_addresses(parse(NEW_SITE), listed, archive, notes) for notes in ({site: damage}, {})
    )

    assert with_note.to_note() == without_note.to_note()
    assert with_note.is_same_activity(OLD_SITE, 600)


def test_damaged_activities_in_a_note_are_ignored():
    damaged = {
        'addresses': [OLD_SITE],
        'last_module_id': 9,
        'not_listed': [None, [700], [600, 101, None, 5, None], [600, 101, 'label', 'Hint', 5]]
        + [[600, 101, 'label', 'Hint', context_id] for context_id in ([], {}, 0, False)]
        + [[600, 101, 'label', [], None], [[], 101, 'label', 'Hint', None], [600, {}, 'label', 'Hint', None]],
    }

    addresses = find_former_addresses(
        parse(NEW_SITE), listing(activity(600)), [course([resource(OLD_SITE)])], {NEW_SITE: {'moodles': [damaged]}}
    )

    assert addresses.to_note()['moodles'][0]['last_module_id'] == 501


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

    addresses = find_former_addresses(parse(NEW_SITE), listed, [course([*there, *here])], {})

    assert not addresses.is_known(OLD_SITE)
    assert addresses.is_known(NEWEST_SITE) is has_evidence_of_a_third_one


@pytest.mark.parametrize(
    ('modname', 'course_id', 'context_id'), [('label', 101, 12), ('resource', 102, 12), ('resource', 101, 13)]
)
def test_a_new_file_of_the_original_ends_what_is_shared_with_the_copy_and_refutes_nothing(
    modname, course_id, context_id
):
    new_file = resource(OLD_SITE, 600, '12/mod_resource/content/1/b.pdf', name='B')
    listed = listing() | {102: [section(12, 'Week 1', [])]}
    module = {'id': 600, 'name': 'B', 'modname': modname, 'contextid': context_id}
    listed[course_id][0]['modules'].append(module)
    listed[101][0]['modules'].append({'id': 610, 'name': 'Hint', 'modname': 'label'})

    addresses = find_former_addresses(
        parse(NEW_SITE), listed, [course([resource(OLD_SITE), new_file, activity(610)])], {}
    )

    known = [id_ for id_ in (501, 600, 610) if addresses.is_same_activity(OLD_SITE, id_)]
    assert known == [501]


def test_an_activity_of_another_course_ends_what_is_shared_whatever_its_type_is():
    archive = [course([resource(OLD_SITE), activity(610)]), course([activity(600, 'X', 'other')], 102)]

    addresses = find_former_addresses(parse(NEW_SITE), listing(activity(600), activity(610)), archive, {})

    assert not addresses.is_same_activity(OLD_SITE, 610)


def test_a_run_that_finds_no_former_address_still_knows_its_own_texts():
    archive = [course([activity(600), resource(OLD_SITE)])]
    first = find_former_addresses(parse(NEW_SITE), {101: []}, archive, {})

    second = find_former_addresses(
        parse(NEW_SITE), listing(activity(600)), archive, {NEW_SITE: as_stored(first.to_note())}
    )

    assert first.addresses == []
    assert not second.is_first_run_here
    assert [second.is_same_activity(OLD_SITE, id_) for id_ in (501, 600)] == [True, False]


@pytest.mark.parametrize('damage', [None, 5, 'x', {}, [None, 'x', [], {}, 1.5]])
def test_damaged_ids_of_courses_in_a_note_are_ignored(damage):
    note = {'moodles': [], 'courses': damage}

    addresses = find_former_addresses(
        parse(NEW_SITE), listing(), [course([resource(OLD_SITE)])], {OLD_SITE: note, NEW_SITE: note}
    )

    assert addresses.to_note()['courses'] == [101]


@pytest.mark.parametrize(
    ('sites', 'site_of_texts'),
    [
        # Not listed at the second address: they still come from the first one, which has no note.
        ([(NEW_SITE, [101])], OLD_SITE),
        # Not listed in the last run there
        ([(NEW_SITE, [101, 102]), (NEW_SITE, [101])], NEW_SITE),
        ([(NEW_SITE, [101, 102]), (NEW_SITE, [])], NEW_SITE),
        # Read again at the first address, and not at the second one since then
        ([(NEW_SITE, [101, 102]), (OLD_SITE, [101, 102]), (NEW_SITE, [101])], OLD_SITE),
    ],
)
def test_the_texts_of_a_course_come_from_the_moodle_that_listed_it_last(sites, site_of_texts):
    proof = [course([resource(OLD_SITE), resource(NEW_SITE, 502, '12/mod_resource/content/1/b.pdf', name='B')])]
    notes = {}
    for site, course_ids in sites:
        found = find_former_addresses(parse(site), {id_: [] for id_ in course_ids}, proof, notes)
        notes.pop(site, None)
        notes[site] = as_stored(found.to_note())
    listed = listing(site=NEWEST_SITE)
    second_file = resource_module(
        502, 'B', f'{NEWEST_SITE}pluginfile.php/12/mod_resource/content/1/b.pdf', 'b.pdf', 14, 5
    )
    listed[101][0]['modules'].append(second_file)
    listed[102] = [section(21, 'Week 1', [{'id': 600, 'name': 'Hint', 'modname': 'label'}])]

    addresses = find_former_addresses(parse(NEWEST_SITE), listed, [*proof, course([activity(600)], 102)], notes)

    assert [site for site in (OLD_SITE, NEW_SITE) if addresses.is_same_activity(site, 600)] == [site_of_texts]


@pytest.mark.parametrize('is_listed', [True, False])
def test_a_file_tells_more_about_an_activity_than_its_description(is_listed):
    file = resource(OLD_SITE, 600, '12/mod_resource/content/1/b.pdf', name='B')
    archive = [course([resource(OLD_SITE), file, activity(600, 'B', 'resource')])]
    listed = listing(activity(600, 'B', 'resource')) if is_listed else listing()
    listed[101][0]['modules'][-1]['contextid'] = 13 if is_listed else None

    addresses = find_former_addresses(parse(NEW_SITE), listed, archive, {})

    assert not addresses.is_same_activity(OLD_SITE, 600)
    assert len(addresses.to_note()['moodles'][0]['not_listed']) == (0 if is_listed else 2)


def test_the_note_has_only_what_is_not_listed_yet():
    archive = [resource(OLD_SITE), *(activity(id_) for id_ in (400, 600, 700))]

    addresses = find_former_addresses(parse(NEW_SITE), listing(activity(600)), [course(archive)], {})

    [noted] = addresses.to_note()['moodles']
    assert (noted['last_module_id'], noted['not_listed']) == (600, [[700, 101, 'label', 'Hint', None]])


def test_an_archive_that_never_moved_is_not_read_for_it(workdir, fake_moodle, monkeypatch):
    database = StateRecorder(*load_configured(workdir, fake_moodle))
    database.new_file(resource(NEW_SITE.upper()), 101, 'Algebra')
    database.new_file(link('https://other.example/x'), 101, 'Algebra')
    monkeypatch.setattr(database, 'get_stored_files', lambda: pytest.fail('All entries were read'))

    found = MoodleService._find_former_addresses(contents(NEW_SITE), database, parse(NEW_SITE), 7)

    assert found.addresses == []
    assert database.has_moodle_files_outside_of(OLD_SITE)


def test_the_name_of_an_address_is_found_once_for_all_files(monkeypatch):
    asked = []
    monkeypatch.setattr(former_addresses, 'name_of', lambda url: (asked.append(url), name_of(url))[1])
    former_addresses.name_of_address.cache_clear()
    entries = [resource(OLD_SITE, 501 + position) for position in range(500)]

    find_former_addresses(parse(NEW_SITE), contents(NEW_SITE), [course(entries)], {})

    assert len(asked) < 10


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

    addresses = find_former_addresses(parse(NEW_SITE), listed, [course(entries)], {})

    assert addresses.has_same_answer(OLD_SITE, 501, 'x') is is_the_same
    page = f'{OLD_SITE}mod/quiz/view.php?id=9'
    assert (MovedAddresses(addresses).to_current_address(page) == page) is not is_the_same


@pytest.mark.parametrize('damage', [None, 'text', [None], [{'modules': None}], [{'modules': [{'id': None}, 'x']}]])
def test_a_damaged_course_is_no_evidence(damage):
    addresses = find_former_addresses(parse(NEW_SITE), {101: damage}, [course([resource(OLD_SITE)])], {})

    assert addresses.addresses == []


@pytest.mark.parametrize(
    ('archive', 'listed', 'last_shared_id'),
    [
        ([activity(600)], [activity(600)], 600),
        ([activity(600)], [activity(600, 'Other')], 501),
        # The later one proves that the first one has only got another name.
        ([activity(600), activity(610)], [activity(600, 'Other'), activity(610)], 610),
        ([activity(600), activity(610)], [activity(600, 'Hint', 'forum'), activity(610)], 501),
        ([activity(600), activity(610), activity(620)], [activity(600), activity(610, modname='quiz')], 600),
        ([activity(600), activity(610)], [activity(610)], 610),
        # A type that this Moodle does not list
        ([activity(600, 'Exam', 'other'), activity(610)], [activity(600), activity(610)], 610),
        ([activity(600, 'Old', 'url_description'), activity(610)], [activity(600), activity(610)], 610),
    ],
)
def test_everything_up_to_the_last_activity_that_is_the_same_counts(archive, listed, last_shared_id):
    addresses = find_former_addresses(parse(NEW_SITE), listing(*listed), [course([resource(OLD_SITE), *archive])], {})

    known = [id_ for id_ in range(1, 700) if addresses.has_same_answer(OLD_SITE, id_, 'x')]
    assert known == list(range(1, last_shared_id + 1))


@pytest.mark.parametrize(
    ('listed_later', 'is_the_same'),
    [(activity(600), True), (activity(600, 'Other'), False), (activity(600, modname='quiz'), False)],
)
def test_an_activity_that_is_not_listed_after_the_move_is_compared_when_it_appears(listed_later, is_the_same):
    first = find_former_addresses(
        parse(NEW_SITE), listing(), [course([resource(OLD_SITE)]), course([activity(600)], 101)], {}
    )
    assert not first.is_same_activity(OLD_SITE, 600)
    notes = {NEW_SITE: as_stored(first.to_note())}

    # Its entry is marked as deleted meanwhile.
    later = find_former_addresses(parse(NEW_SITE), listing(listed_later), [course([resource(OLD_SITE)])], notes)

    assert later.is_same_activity(OLD_SITE, 600) is is_the_same
    assert later.to_note()['moodles'][0]['not_listed'] == []


def test_an_activity_that_is_not_listed_until_the_second_move_is_compared_then():
    archive = [course([resource(OLD_SITE)])]
    first = find_former_addresses(parse(NEW_SITE), listing(), [course([resource(OLD_SITE), activity(600)])], {})

    second = find_former_addresses(
        parse(NEWEST_SITE), listing(activity(600), site=NEWEST_SITE), archive, {NEW_SITE: as_stored(first.to_note())}
    )

    assert second.is_same_activity(OLD_SITE, 600)


def test_what_the_original_does_not_have_is_no_proof_at_the_copy():
    "After a change by turns, the copy lists its own new activity, which the original has never had."
    archive = [course([resource(OLD_SITE), activity(600)])]
    at_copy = find_former_addresses(parse(NEW_SITE), listing(activity(600)), [course([resource(OLD_SITE)])], {})
    notes = {NEW_SITE: as_stored(at_copy.to_note())}
    at_original = find_former_addresses(parse(OLD_SITE), listing(site=OLD_SITE), archive, notes)
    notes[OLD_SITE] = as_stored(at_original.to_note())

    again = find_former_addresses(parse(NEW_SITE), listing(activity(600)), [course([resource(OLD_SITE)])], notes)

    assert at_original.to_note()['moodles'][0]['not_listed'] != []
    assert not again.is_same_activity(OLD_SITE, 600)


def test_a_copy_of_a_moved_moodle_shares_with_its_first_address_only_what_is_older():
    archive = [course([resource(OLD_SITE), activity(600)])]
    note = find_former_addresses(parse(NEW_SITE), listing(activity(600)), archive, {}).to_note()

    copied = find_former_addresses(
        parse(NEWEST_SITE),
        listing(activity(600, modname='quiz'), site=NEWEST_SITE),
        archive,
        {NEW_SITE: as_stored(note)},
    )

    assert note['moodles'][0]['last_module_id'] == 600
    for site in (OLD_SITE, NEW_SITE):
        assert (copied.is_same_activity(site, 501), copied.is_same_activity(site, 600)) == (True, False)


def test_a_file_of_the_original_in_a_text_of_the_copy_is_no_proof():
    picture = resource(OLD_SITE, 600, '11/mod_resource/content/1/other.png', name='Hint')
    picture.module_modname, picture.content_type = 'embedded-label', EMBEDDED_FILE_TYPE
    note = find_former_addresses(parse(NEW_SITE), listing(), [course([resource(OLD_SITE)])], {}).to_note()

    addresses = find_former_addresses(
        parse(NEW_SITE), listing(activity(600)), [course([resource(OLD_SITE), picture])], {NEW_SITE: as_stored(note)}
    )

    assert not addresses.is_same_activity(OLD_SITE, 600)


@pytest.mark.parametrize(
    ('address', 'course_id', 'module_id', 'is_the_same'),
    [
        (OLD_SITE, 101, 0, True),
        (OLD_SITE, 99, 0, True),
        # Only the original has the course or the activity of the text.
        (OLD_SITE, 102, 0, False),
        (OLD_SITE, 101, 700, False),
        # Found here after the move
        (NEW_SITE, 102, 0, True),
        ('http://third.example/', 101, 0, False),
    ],
)
def test_a_file_in_a_text_is_the_same_here_only_if_its_course_and_activity_are(
    address, course_id, module_id, is_the_same
):
    path = '9000/course/section/21/pic.png'
    picture = resource(address, module_id, path, course_id=course_id)
    picture.module_modname, picture.content_type = 'embedded-section_summary', EMBEDDED_FILE_TYPE
    archive = [course([resource(OLD_SITE)]), course([picture], course_id)]
    listed = listing(activity(610)) | {id_: [section(21, 'Week 1', [])] for id_ in (99, 102)}

    addresses = MovedAddresses(find_former_addresses(parse(NEW_SITE), listed, archive, {}))

    moved_to = NEW_SITE if is_the_same else OLD_SITE
    assert addresses.to_current_address(f'{OLD_SITE}pluginfile.php/{path}') == f'{moved_to}pluginfile.php/{path}'


def test_after_a_copy_a_move_of_the_copy_is_a_plain_move():
    archive = [course([resource(OLD_SITE), activity(600, 'Of the original')])]
    of_copy = activity(600, 'Of the copy', 'quiz')
    note = find_former_addresses(parse(NEW_SITE), listing(of_copy), archive, {}).to_note()

    addresses = find_former_addresses(
        parse(NEWEST_SITE),
        listing(of_copy, site=NEWEST_SITE),
        [course([resource(OLD_SITE), of_copy])],
        {NEW_SITE: as_stored(note)},
    )

    assert addresses.is_same_activity(NEW_SITE, 600)
    assert not addresses.is_same_activity(OLD_SITE, 600)


@pytest.mark.parametrize(
    ('module_id', 'name', 'is_the_same'),
    [(400, 'Any', True), (600, 'Exam', True), (600, 'Exam of the original', False), ('x', 'Exam', False)],
)
def test_the_note_of_quizzes_counts_only_with_the_same_quizzes(module_id, name, is_the_same):
    listed = contents(NEW_SITE)
    listed[101][0]['modules'].append({'id': 600, 'name': 'Exam', 'modname': 'quiz'})
    addresses = MovedAddresses(find_former_addresses(parse(NEW_SITE), listed, [course([resource(OLD_SITE)])], {}))
    note = {'quizzes': [{'coursemodule': module_id, 'name': name, 'introfiles': []}]}

    assert addresses.to_current_answer(OLD_SITE, 101, NOTE, note) == (note if is_the_same else None)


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
    addresses = find_former_addresses(parse(new), contents(new), [course([resource(old)])], {})

    assert (
        (expected in MovedAddresses(addresses).with_other_addresses(text))
        if expected
        else not [*MovedAddresses(addresses).with_other_addresses(text)]
    )


def test_a_skipped_link_stays_skipped(workdir, fake_moodle):
    addresses = find_former_addresses(parse(NEW_SITE), contents(NEW_SITE), [course([resource(OLD_SITE)])], {})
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
    addresses = find_former_addresses(parse(NEW_SITE), contents(NEW_SITE), [course([resource(OLD_SITE)])], {})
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
    addresses = find_former_addresses(parse_with_folder(new), contents(new), [course(entries)], {})

    for entry in entries[1:]:
        moved = MovedAddresses(addresses).to_current_address(entry.content_fileurl)
        assert entry.content_fileurl in {moved, *MovedAddresses(addresses).with_other_addresses(moved)}
    assert MovedAddresses(addresses).to_current_address('http://uni.example/wiki/x') == 'http://uni.example/wiki/x'
    assert (
        MovedAddresses(addresses).to_current_address(f'{old}mod/quiz/view.php?id=9#a')
        == f'{new}mod/quiz/view.php?id=9#a'
    )
