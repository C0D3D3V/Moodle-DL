"""Which addresses in the archive are former ones of this Moodle, and which answers are used again."""

import asyncio
import contextlib
import json
import sqlite3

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
from moodle_dl.moodle.saved_addresses import use_saved_addresses
from moodle_dl.types import Course, File
from tests.conftest import load_configured
from tests.fake_moodle import resource_module, section
from tests.moved_moodle import parse
from tests.run_time import check_that_work_grows_with_length

OLD_SITE, NEW_SITE, NEWEST_SITE = 'http://old.example/', 'http://new.example/', 'http://newest.example/'
PAGE_IN_A_POST = 'mod/page/view.php?id=9'


OTHER, HERE, UNKNOWN = OldAddressAnswer.OTHER_MOODLE, OldAddressAnswer.MOVED_HERE, OldAddressAnswer.UNKNOWN


def find(moodle_url, listed, archive, notes, answers=None, asked=None):
    """
    @param answers: By the site, what it answers. Nobody answers at all others.
    @param asked: Gets the sites that were asked
    """

    async def ask(address, _current_addresses):
        if asked is not None:
            asked.append(address.url_base)
        return (answers or {}).get(address.url_base, UNKNOWN)

    return asyncio.run(find_former_addresses(moodle_url, listed, archive, notes, ask))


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
    ],
)
def test_only_evidence_makes_it_the_same_moodle(entries, listed, is_the_same):
    addresses = find(parse(NEW_SITE), listed, [course(entries)], {})

    assert addresses.is_known(OLD_SITE) is is_the_same
    page = f'{OLD_SITE}mod/quiz/view.php?id=9'
    assert (MovedAddresses(addresses).to_current_address(page) == page) is not is_the_same


@pytest.mark.parametrize('damage', [None, 'text', [None], [{'modules': None}], [{'modules': [{'id': None}, 'x']}]])
def test_a_damaged_course_is_no_evidence(damage):
    addresses = find(parse(NEW_SITE), {101: damage}, [course([resource(OLD_SITE)])], {})

    assert addresses.addresses == ()


# --- Copies of answers ---


@pytest.fixture
def stores(tmp_path):
    "Of the same user at the old address, at the new one and at a third one"
    return [AnswerStore(str(tmp_path / 'state.db'), site, 7) for site in (OLD_SITE, NEW_SITE, NEWEST_SITE)]


def set_last_use(store, time):
    with contextlib.closing(sqlite3.connect(store.db_file)) as database, database:
        database.execute(
            'UPDATE remembered_answers SET last_used = ? WHERE site_url = ?', (time, store._owner['site_url'])
        )


def copy_answers(store, *sites, newer=(), skipped=()):
    return store.copy_from_other_sites(sites, newer, skipped, lambda answer: {'copy of': answer})


def test_a_copied_answer_keeps_what_is_known_about_it(stores):
    old, new, _ = stores
    old.save(1, 'a', {'x': 1}, 10, False)
    old.save(2, 'a', {'x': 2}, 20, True)
    old.save(3, 'a', {'x': 3}, 30, False)
    old.save_note_of_site({'x': 4})
    AnswerStore(old.db_file, OLD_SITE, 8).save(4, 'a', {'of': 'another user'}, 40, False)

    assert copy_answers(new, OLD_SITE, skipped={3}) == 2

    assert new.load(1, 'a') == ({'copy of': {'x': 1}}, False)
    assert new.load(2, 'a') == ({'copy of': {'x': 2}}, True)
    assert (new.load(3, 'a'), new.load(4, 'a')) == (None, None)
    assert new.load_times() == {1: 10}
    assert list(new.load_note_of_each_site()) == [OLD_SITE]
    assert old.load(1, 'a') == ({'x': 1}, False)


@pytest.mark.parametrize(
    ('last_use_there', 'counts_if_newer', 'comes_from_there'),
    [(200, False, False), (200, True, True), (50, True, False)],
)
def test_only_after_a_move_back_a_newer_answer_replaces_the_own_one(
    stores, last_use_there, counts_if_newer, comes_from_there
):
    old, new, _ = stores
    for store, last_use in ((old, last_use_there), (new, 100)):
        store.save(1, 'a', {}, 10, False)
        set_last_use(store, last_use)

    copy_answers(new, OLD_SITE, newer=[OLD_SITE] if counts_if_newer else [])

    assert new.load(1, 'a').answer == ({'copy of': {}} if comes_from_there else {})


def test_of_several_answers_the_last_used_one_is_copied(stores):
    old, new, newest = stores
    for store, last_use in ((old, 200), (new, 100)):
        store.save(1, 'a', {'last use': last_use}, 10, False)
        set_last_use(store, last_use)

    copy_answers(newest, OLD_SITE, NEW_SITE)

    assert newest.load(1, 'a').answer == {'copy of': {'last use': 200}}


def test_answers_of_the_same_second_count_in_the_order_of_the_runs(stores, monkeypatch):
    monkeypatch.setattr('moodle_dl.answer_store.time.time', lambda: 100)
    old, new, newest = stores
    for store in (new, old, new):
        store.save(1, 'a', {}, 10, False)
        store.save_note_of_site({})

    assert newest.load_other_sites() == [OLD_SITE, NEW_SITE]
    new.save(1, 'a', {'is': 'newest'}, 10, False)
    copy_answers(newest, *newest.load_other_sites())

    assert newest.load(1, 'a').answer == {'copy of': {'is': 'newest'}}


def test_a_damaged_answer_is_not_copied(stores):
    old, new, _ = stores
    old.save(1, 'a', {}, 10, False)
    with contextlib.closing(sqlite3.connect(old.db_file)) as database, database:
        database.execute("UPDATE remembered_answers SET answer = '{'")

    assert copy_answers(new, OLD_SITE) == 0
    assert new.load(1, 'a') is None


def test_the_note_of_the_last_run_comes_last_although_the_clock_was_wrong(stores):
    old, new, _ = stores
    old.save_note_of_site({})
    set_last_use(old, 9_000_000_000)

    for store, site in ((new, NEW_SITE), (old, OLD_SITE), (new, NEW_SITE)):
        store.save_note_of_site({})
        assert list(store.load_note_of_each_site())[-1] == site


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
    assert found.addresses == ((OLD_SITE.rstrip('/'),) if is_the_same else ())


def test_only_addresses_with_evidence_are_asked():
    asked = []
    unrelated = resource('http://unrelated.example/', 700, '99/mod_resource/content/1/x.pdf')

    find(parse(NEW_SITE), listing(), [course([resource(OLD_SITE), unrelated, resource(NEW_SITE)])], {}, asked=asked)

    assert asked == [OLD_SITE]


@pytest.mark.parametrize('noted_at', [OLD_SITE, NEW_SITE])
def test_two_moodles_that_ran_at_the_same_time_stay_two_and_are_not_asked_again(noted_at):
    archive = [course([resource(OLD_SITE)])]
    other = NEW_SITE if noted_at == OLD_SITE else OLD_SITE
    note = {'moodles': [{'addresses': [other], 'answer': str(OTHER)}]}

    for site in (OLD_SITE, NEW_SITE):
        asked = []
        found = find(parse(site), listing(site=site), archive, {noted_at: note}, asked=asked)
        assert (asked, found.addresses) == ([], ())


@pytest.mark.parametrize('answer', [HERE, UNKNOWN])
def test_an_address_is_asked_once_after_each_change_of_the_address(answer):
    archive, asked = [course([resource(OLD_SITE)])], []
    first = find(parse(NEW_SITE), listing(), archive, {}, {OLD_SITE: answer}, asked)
    note = as_stored(first.note)

    second = find(parse(NEW_SITE), listing(), archive, {OLD_SITE: {}, NEW_SITE: note}, {OLD_SITE: HERE}, asked)
    assert asked == [OLD_SITE]
    assert (second.sources_of_answers, second.addresses) == (set(), first.addresses)

    find(parse(NEW_SITE), listing(), archive, {NEW_SITE: note, OLD_SITE: {}}, asked=asked)
    assert asked == [OLD_SITE] * 2


def test_an_address_is_asked_as_soon_as_a_file_proves_it():
    first = find(parse(NEW_SITE), contents(NEW_SITE, contents=[]), [course([resource(OLD_SITE)])], {})
    assert first.addresses == ()

    notes = {NEW_SITE: as_stored(first.note)}
    later = find(parse(NEW_SITE), listing(), [course([resource(OLD_SITE)])], notes, {OLD_SITE: HERE})

    assert later.sources_of_answers == {name_of_address(OLD_SITE)}


# --- Whose answers are used ---


def sources_of(found, *sites):
    return [site for site in sites if name_of_address(site) in found.sources_of_answers]


@pytest.mark.parametrize('answer', list(OldAddressAnswer))
def test_answers_are_used_only_if_the_old_address_leads_here(answer):
    found = find(parse(NEW_SITE), listing(), [course([resource(OLD_SITE)])], {}, {OLD_SITE: answer})

    assert sources_of(found, OLD_SITE, NEW_SITE) == ([OLD_SITE, NEW_SITE] if answer is HERE else [NEW_SITE])


def test_an_address_that_leads_here_needs_a_file_too():
    found = find(parse(NEW_SITE), listing(), [course([resource(OLD_SITE, time=6)])], {OLD_SITE: {}}, {OLD_SITE: HERE})

    assert sources_of(found, OLD_SITE) == []


NEW_FILE = resource(OLD_SITE, 600, '12/mod_resource/content/1/b.pdf', name='B')


@pytest.mark.parametrize(
    ('entry', 'listed', 'course_id', 'is_used'),
    [
        (NEW_FILE, {'modname': 'resource', 'contextid': 12}, 101, True),
        (NEW_FILE, {'modname': 'label', 'contextid': 12}, 101, False),
        (NEW_FILE, {'modname': 'resource', 'contextid': 13}, 101, False),
        (NEW_FILE, {'modname': 'resource', 'contextid': 12}, 102, False),
        (activity(600), {'modname': 'label'}, 101, True),
        (activity(600), {'modname': 'quiz'}, 101, False),
        # Older versions had names for types that Moodle does not have.
        (activity(600, modname='url_description'), {'modname': 'url'}, 101, True),
        # Of an unrelated Moodle
        (resource(NEWEST_SITE, 600, '99/mod_resource/content/1/b.pdf'), {'modname': 'quiz'}, 102, True),
        (activity('x'), {'modname': 'quiz'}, 101, True),
    ],
)
def test_nothing_is_used_if_an_activity_there_is_another_one_here(entry, listed, course_id, is_used):
    here = listing(activity(9999)) | {102: [section(12, 'Week 1', [])]}
    here[course_id][0]['modules'].append({'id': 600, 'name': 'B'} | listed)

    found = find(parse(NEW_SITE), here, [course([resource(OLD_SITE), entry])], {}, {OLD_SITE: HERE})

    assert bool(sources_of(found, OLD_SITE)) is is_used
    assert found.is_known(OLD_SITE)


def test_an_activity_that_the_archive_has_only_with_another_name_is_asked_again():
    archive = [course([resource(OLD_SITE), activity(600), activity(601), activity(602), activity(602, 'New')])]
    listed = listing(activity(600, 'New'), activity(601), activity(602, 'New'), activity(603))

    assert find(parse(NEW_SITE), listed, archive, {}, {OLD_SITE: HERE}).renamed_ids == {600}


def test_an_older_activity_than_a_file_that_is_still_listed_was_only_renamed():
    archive = [course([resource(OLD_SITE), activity(500), activity(502)])]
    listed = listing(activity(500, 'New'), activity(502, 'New'))

    assert find(parse(NEW_SITE), listed, archive, {}, {OLD_SITE: HERE}).renamed_ids == {502}


def test_a_file_of_today_does_not_prove_that_an_older_activity_was_only_renamed():
    archive = [course([resource(OLD_SITE), activity(600), resource(NEW_SITE, 650)])]
    listed = listing(activity(600, 'New'))
    listed[101][0]['modules'] += contents(NEW_SITE, 650)[101][0]['modules']

    assert find(parse(NEW_SITE), listed, archive, {}, {OLD_SITE: HERE}).renamed_ids == {600}


def test_the_quizzes_of_a_course_are_asked_for_again_if_one_got_another_name():
    archive = [course([resource(OLD_SITE), activity(600, 'Exam', 'quiz')])]

    found = find(parse(NEW_SITE), listing(activity(600, 'Test', 'quiz')), archive, {}, {OLD_SITE: HERE})

    assert found.renamed_ids == {600, 101}


def note(**answers):
    sites = {'old': OLD_SITE, 'new': NEW_SITE, 'newest': NEWEST_SITE}
    return {'moodles': [{'addresses': [sites[name]], 'answer': str(answer)} for name, answer in answers.items()]}


@pytest.mark.parametrize(
    ('notes', 'expected'),
    [
        ({OLD_SITE: {}, NEW_SITE: note(old=HERE)}, [OLD_SITE, NEW_SITE]),
        # An original and its copy both lead to one of them now, and nobody knows to which.
        ({OLD_SITE: {}, NEW_SITE: note(old=OTHER)}, []),
        ({OLD_SITE: note(new=OTHER), NEW_SITE: note(old=UNKNOWN)}, []),
        # The old address was given to another Moodle after the move.
        ({NEW_SITE: note(old=HERE), OLD_SITE: note(new=OTHER)}, []),
        ({OLD_SITE: note(newest=OTHER), NEW_SITE: note(old=HERE)}, []),
    ],
)
def test_two_moodles_never_become_one_by_a_third_address(notes, expected):
    leading = {OLD_SITE: HERE, NEW_SITE: HERE}

    found = find(parse(NEWEST_SITE), listing(site=NEWEST_SITE), [course([resource(OLD_SITE)])], notes, leading)

    assert sources_of(found, OLD_SITE, NEW_SITE) == expected


@pytest.mark.parametrize(('answer_there', 'is_a_move_back'), [(HERE, True), (UNKNOWN, False)])
def test_newer_answers_count_only_after_a_move_back(answer_there, is_a_move_back):
    notes = {OLD_SITE: {}, NEW_SITE: note(old=answer_there)}

    found = find(parse(OLD_SITE), listing(site=OLD_SITE), [course([resource(OLD_SITE)])], notes, {NEW_SITE: HERE})

    assert sources_of(found, NEW_SITE) == [NEW_SITE]
    assert (name_of_address(NEW_SITE) in found.sources_of_newer_answers) is is_a_move_back


# --- Notes ---


@pytest.mark.parametrize(
    'damage',
    [
        {},
        {'moodles': None},
        {'moodles': [None, 'x', {'addresses': None}]},
        {'moodles': [{'addresses': ['http://[', 5, 'x', None], 'answer': 'other moodle'}]},
        {'moodles': [{'addresses': [OLD_SITE], 'answer': []}]},
        {'moodles': [{'addresses': [OLD_SITE], 'answer': 'x'}]},
    ],
)
@pytest.mark.parametrize('site', [NEW_SITE, OLD_SITE, 'http://[', ''])
def test_a_damaged_note_changes_nothing(damage, site):
    archive = [course([resource(OLD_SITE), activity(600)])]

    with_note, without_note = (
        find(parse(NEW_SITE), listing(activity(600)), archive, notes) for notes in ({site: damage}, {})
    )

    assert with_note.note == without_note.note
    assert with_note.is_known(OLD_SITE)


def test_an_archive_that_never_moved_is_not_read_for_it(workdir, fake_moodle, monkeypatch):
    config, opts = load_configured(workdir, fake_moodle)
    database = StateRecorder(config, opts)
    database.new_file(resource(NEW_SITE.upper()), 101, 'Algebra')
    database.new_file(link('https://other.example/x'), 101, 'Algebra')
    monkeypatch.setattr(database, 'get_stored_files', lambda: pytest.fail('All entries were read'))

    answers = AnswerStore(database.db_file, NEW_SITE, 7)
    found = asyncio.run(
        MoodleService(config, opts)._follow_a_move(contents(NEW_SITE), database, parse(NEW_SITE), answers)
    )

    assert not found.has_any
    assert answers.load_note_of_each_site() == {}
    assert database.has_moodle_files_outside_of(OLD_SITE)


def test_the_name_of_an_address_is_found_once_for_all_files(monkeypatch):
    asked = []
    monkeypatch.setattr(hosts, 'name_of', lambda url: (asked.append(url), name_of(url))[1])
    name_of_address.cache_clear()
    entries = [resource(OLD_SITE, 501 + position) for position in range(500)]

    find(parse(NEW_SITE), contents(NEW_SITE), [course(entries)], {})

    assert len(asked) < 10
