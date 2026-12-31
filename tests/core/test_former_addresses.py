"""Which addresses in the archive are former ones of this Moodle, and what is the same there and here."""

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
from moodle_dl.moodle.quiz_list import NAME_OF_NOTE as NOTE
from moodle_dl.moodle.saved_addresses import use_saved_addresses
from moodle_dl.types import Course, File
from tests.conftest import load_configured
from tests.fake_moodle import resource_module, section
from tests.moved_moodle import parse
from tests.run_time import check_that_work_grows_with_length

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


OLD_SITE, NEW_SITE = 'http://old.example/', 'http://new.example/'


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


def test_a_link_in_a_copy_is_not_taken_for_the_one_in_the_original():
    "Both have a new forum with the same id, and an old text got a link to it."
    listed = contents(NEW_SITE)
    listed[101][0]['modules'].append({'id': 700, 'name': 'Forum of B', 'modname': 'label'})
    forum = description(700, 'x', 1)
    addresses = MovedAddresses(
        find_former_addresses(parse(NEW_SITE), listed, [course([resource(OLD_SITE), forum])], {})
    )

    assert list(addresses.with_saved_addresses(f'{NEW_SITE}mod/label/view.php?id=700')) == []
    assert list(addresses.with_saved_addresses(f'{NEW_SITE}mod/label/view.php?id=400')) != []
    assert addresses.to_current_address(f'{OLD_SITE}mod/label/view.php?id=700').startswith(OLD_SITE)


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
        {'moodles': [{'addresses': [OLD_SITE], 'last_module_id': 'x', 'later_module_ids': [None, 'x', [1]]}]},
        {'moodles': [{'addresses': [OLD_SITE], 'last_module_id': float('inf'), 'last_context_id': {}}]},
        {'compared_course_ids': [None, [101]]},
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


def test_the_note_has_only_the_ids_that_need_it():
    ids = [501, 502, 503, 600]
    listed = contents(NEW_SITE)
    listed[101][0]['modules'] += [{'id': id_, 'name': 'Hint', 'modname': 'label'} for id_ in ids[1:]]
    listed[101][0]['modules'].append(contents(NEW_SITE, 550)[101][0]['modules'][0])
    entries = [resource(OLD_SITE), resource(OLD_SITE, 550), *(description(id_, 'x', 1) for id_ in ids[1:])]

    [noted] = find_former_addresses(parse(NEW_SITE), listed, [course(entries)], {}).to_note()['moodles']

    assert (noted['last_module_id'], noted['later_module_ids']) == (550, [600])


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
        # One file is the same, but another activity has the same id and another type, course or context.
        ([resource(OLD_SITE), resource(OLD_SITE, 502, '12/mod_resource/content/1/b.pdf', name='B')], 'label', False),
        (
            [resource(OLD_SITE), resource(OLD_SITE, 502, '12/mod_resource/content/1/b.pdf', name='B')],
            'other course',
            False,
        ),
        (
            [resource(OLD_SITE), resource(OLD_SITE, 502, '12/mod_resource/content/1/b.pdf', name='B')],
            'other context',
            False,
        ),
        ([resource(OLD_SITE), resource(OLD_SITE, 502, '12/mod_resource/content/1/b.pdf', name='B')], 'same', True),
    ],
)
def test_only_evidence_makes_it_the_same_moodle(entries, listed, is_the_same):
    if isinstance(listed, str):
        second = {
            'label': {'id': 502, 'name': 'B', 'modname': 'label', 'contextid': 12},
            'other course': {'id': 502, 'name': 'B', 'modname': 'resource', 'contextid': 12},
            'other context': {'id': 502, 'name': 'B', 'modname': 'resource', 'contextid': 13},
            'same': {'id': 502, 'name': 'B', 'modname': 'resource', 'contextid': 12},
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


def test_activities_after_the_last_shared_file_need_the_same_name():
    entries = [resource(OLD_SITE), description(600, 'x', 1), description(601, 'x', 1)]
    listed = contents(NEW_SITE)
    listed[101][0]['modules'] += [
        {'id': 600, 'name': 'Hint', 'modname': 'label'},
        {'id': 601, 'name': 'Other', 'modname': 'label'},
    ]

    addresses = find_former_addresses(parse(NEW_SITE), listed, [course(entries)], {})

    known = {id_ for id_ in (400, 501, 600, 601, 602) if addresses.is_same_activity(OLD_SITE, id_)}
    assert known == {400, 501, 600}
    # The other one looks like that of a copy.
    assert not addresses.has_same_answer(OLD_SITE, 600, 'x')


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
