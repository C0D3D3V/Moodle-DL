"""After a login at the new address of a Moodle, nothing known arrives again, and no view is logged again."""

import pytest
from werkzeug import Response

from moodle_dl.answer_store import AnswerStore
from moodle_dl.database import StateRecorder
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle.always_skip import always_skip_key
from moodle_dl.moodle.former_addresses import find_former_addresses
from moodle_dl.moodle.quiz_list import NAME_OF_NOTE as NOTE
from moodle_dl.moodle.saved_addresses import use_saved_addresses
from moodle_dl.types import Course, File
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import resource_module, section
from tests.moved_moodle import many_names, parse
from tests.run_time import check_that_work_grows_with_length

HTTP, HTTPS = 'http://moodle.uni.example:{http_port}', 'https://moodle.uni.example:{https_port}'
NEW = 'http://learn.uni.example:{http_port}'
MOVES = {
    'another name': (HTTP, NEW),
    'a much longer name': (HTTP, 'http://learning.management.new-uni.example:{http_port}'),
    'www': (HTTP, 'http://www.moodle.uni.example:{http_port}'),
    'encryption': (HTTP, HTTPS),
}
LOGGING_FUNCTIONS = (
    'mod_assign_get_submission_status',
    'mod_lesson_get_page_data',
    'mod_quiz_get_quizzes_by_courses',
)
CHANGED_AT = 1_700_000_000
ESSAY = '60/assignsubmission_file/submission_files/1/essay.pdf'
OPTIONS = {
    'download_submissions': True,
    'download_lessons': True,
    'download_descriptions': True,
    'download_links_in_descriptions': True,
    'download_calendars': True,
    'download_forums': True,
    'userid': 7,
}


@pytest.fixture
def names(monkeypatch):
    with many_names(monkeypatch) as names:
        yield names


def text_with_addresses(site, base=None):
    "@param base: The address that somebody has typed into the text, that of the site if it is None"
    base = base or site.base_url
    picture = site.add_file('50/mod_label/intro/pic.png', b'picture').replace(site.base_url, base)
    quoted = base.replace(':', '%3A').replace('/', '%2F')
    return (
        f'<p>Welcome</p><img src="{picture}"><a href="{base}mod/quiz/view.php?id=9">Quiz</a>'
        f'<a href="https://other.example/x">Other</a>'
        f'<iframe src="{base}h5p/embed.php?url={quoted}pluginfile.php"></iframe>'
    )


def fill(site, essay='Essay', text=None, notes_time=1):
    "One activity of each kind whose texts, links or files have the address of the Moodle"
    text = text or text_with_addresses(site)
    essay_file = {'filename': 'essay.pdf', 'filepath': '/', 'filesize': 5, 'timemodified': 1}
    essay_file['fileurl'] = site.add_file(ESSAY, b'essay')
    plugins = [{'type': 'file', 'fileareas': [{'area': 'submission_files', 'files': [essay_file]}]}]
    notes = site.add_file('11/mod_resource/content/1/notes.pdf', b'%PDF-1.4 notes')
    site.add_course(
        101,
        'Algebra',
        [
            section(
                11,
                'Week 1',
                [
                    resource_module(501, 'Notes', notes, 'notes.pdf', 14, notes_time),
                    {'id': 502, 'name': 'Hint', 'modname': 'label', 'description': text},
                    {'id': 503, 'name': essay, 'modname': 'assign'},
                    {'id': 504, 'name': 'Vectors', 'modname': 'lesson'},
                    {'id': 505, 'name': 'Reading', 'modname': 'page'},
                    {'id': 506, 'name': 'Questions', 'modname': 'forum'},
                    {'id': 507, 'name': 'Exam', 'modname': 'quiz'},
                ],
            )
            | {'summary': f'<a href="{site.base_url}course/view.php?id=101">All</a>'}
        ],
    )
    site.ws['mod_assign_get_assignments'] = {
        'courses': [{'id': 101, 'assignments': [{'id': 3, 'cmid': 503, 'name': essay, 'intro': text}]}]
    }
    site.ws['mod_assign_get_submissions'] = {'assignments': []}
    site.ws['mod_assign_get_submission_status'] = {
        'lastattempt': {'submission': {'plugins': plugins}, 'gradingstatus': 'graded'},
        'feedback': {
            'gradefordisplay': f'<img src="{site.base_url}pix/x.png">9',
            'gradeddate': CHANGED_AT,
            'plugins': [],
        },
    }
    site.ws['mod_lesson_get_lessons_by_courses'] = {
        'lessons': [{'id': 4, 'course': 101, 'coursemodule': 504, 'name': 'Vectors', 'intro': ''}]
    }
    site.ws['mod_lesson_get_lesson_access_information'] = {'attemptscount': 0}
    site.ws['mod_lesson_get_content_pages_viewed'] = {'pages': []}
    site.ws['mod_lesson_get_questions_attempts'] = {'attempts': [{'pageid': 1}]}
    page = {'id': 1, 'lessonid': 4, 'qtype': 20, 'timemodified': CHANGED_AT}
    site.ws['mod_lesson_get_user_attempt'] = {
        'answerpages': [{'page': page}],
        'userstats': {'completed': CHANGED_AT, 'gradeinfo': {'earned': 5, 'total': 10}},
    }
    site.ws['mod_lesson_get_page_data'] = {'page': page, 'contentfiles': [], 'pagecontent': text}
    site.ws['mod_page_get_pages_by_courses'] = {
        'pages': [{'id': 5, 'course': 101, 'coursemodule': 505, 'name': 'Reading', 'content': text, 'timemodified': 1}]
    }
    site.ws['mod_forum_get_forums_by_courses'] = [
        {'id': 6, 'course': 101, 'cmid': 506, 'name': 'Questions', 'intro': text}
    ]
    site.ws['mod_forum_get_forum_discussions'] = {'discussions': []}
    # Without `hasquestions`, like a quiz that needs the Safe Exam Browser
    site.ws['mod_quiz_get_quizzes_by_courses'] = {
        'quizzes': [{'id': 8, 'course': 101, 'coursemodule': 507, 'name': 'Exam', 'intro': text}]
    }
    site.ws['mod_quiz_get_user_attempts'] = site.ws['mod_quiz_get_user_quiz_attempts'] = {'attempts': []}
    event = {
        'id': 1,
        'name': 'Exam',
        'courseid': 101,
        'timestart': CHANGED_AT,
        'timemodified': 1,
        'description': text,
    }
    site.ws['core_calendar_get_calendar_events'] = {'events': [event]}
    return site


@pytest.fixture(params=MOVES)
def move(request, names):
    "The old site with its content, and the same Moodle at its new address"
    old, new = (names.address(template) for template in MOVES[request.param])
    return fill(names.add_moodle(old)), names.add_moodle(new)


@pytest.fixture
def renamed(names):
    return fill(names.add_moodle(names.address(HTTP))), names.add_moodle(names.address(NEW))


def configure(workdir, site, **changes):
    is_http = site.base_url.startswith('http://')
    config, opts = load_configured(workdir, site, **OPTIONS | {'use_http': is_http} | changes)
    opts.skip_cert_verify = True
    return config, opts


def views(site):
    return [call['wsfunction'] for call in site.calls if call['wsfunction'] in LOGGING_FUNCTIONS]


def describe(changes):
    return [(file.content_type, file.content_filename, file.deleted, file.modified) for file in changed_files(changes)]


def test_nothing_that_is_known_arrives_again(workdir, move):
    old, new = move
    first, _ = sync(*configure(workdir, old))
    files = [path for path in workdir.rglob('*') if path.is_file() and path.suffix not in ('.db', '.json')]
    before = {path: path.read_bytes() for path in files}
    assert len(describe(first)) > 10
    assert sorted(views(old)) == sorted(LOGGING_FUNCTIONS)
    fill(new)

    for _run in range(2):
        changes, failed = sync(*configure(workdir, new))

        assert (describe(changes), failed) == ([], [])
    assert new.downloads == []
    assert views(new) == []
    assert {path: path.read_bytes() for path in files} == before


def test_texts_that_keep_the_old_address_bring_nothing(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new, text=text_with_addresses(new, base=old.base_url))

    changes, failed = sync(*configure(workdir, new))

    assert (describe(changes), failed) == ([], [])


@pytest.mark.parametrize(('before', 'after'), [('/moodle', ''), ('', '/moodle'), ('/a', '/b')])
def test_another_folder_brings_nothing(names, before, after):
    "The fake site has no folders, so only the comparison is asked."
    old, new = (f'http://uni.example{folder}/' for folder in (before, after))
    entries = [resource(old), link(f'{old}mod/quiz/view.php?id=9'), link('http://uni.example/wiki/x')]
    addresses = find_former_addresses(parse_with_folder(new), contents(new), [course(entries)], {})

    for entry in entries[1:]:
        moved = addresses.to_current_address(entry.content_fileurl)
        assert entry.content_fileurl in {moved, *addresses.with_other_addresses(moved)}
    assert addresses.to_current_address('http://uni.example/wiki/x') == 'http://uni.example/wiki/x'
    assert addresses.to_current_address(f'{old}mod/quiz/view.php?id=9#a') == f'{new}mod/quiz/view.php?id=9#a'


def test_what_changes_after_the_move_arrives_once(workdir, move):
    old, new = move
    sync(*configure(workdir, old))
    fill(new)
    sync(*configure(workdir, new))
    label = new.course_contents[101][0]['modules'][1]
    label['description'] = label['description'].replace('Welcome', 'Hello')
    new.report_change(503, 'submissions')

    changes, _ = sync(*configure(workdir, new))
    seen = views(new)
    new.changes.clear()
    again, _ = sync(*configure(workdir, new))

    assert describe(changes) == [('description', 'Hint', False, True)]
    assert seen == ['mod_assign_get_submission_status']
    assert describe(again) == []
    assert views(new) == seen


def test_after_a_move_back_the_newest_answers_count(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)
    new.report_change(503, 'submissions')
    sync(*configure(workdir, new))
    assert views(new) == ['mod_assign_get_submission_status']
    old.calls.clear()
    # The answer of the new address includes this change, the one of the old address does not.
    old.changes = {503: {'submissions': 1}}
    age_answers_of(workdir, old)

    changes, _ = sync(*configure(workdir, old))

    assert describe(changes) == []
    assert views(old) == []


def test_what_was_proven_once_stays_known_without_the_files(workdir, renamed):
    old, new = renamed
    sync(*configure(workdir, old))
    fill(new)
    sync(*configure(workdir, new))
    # The teacher replaces the only file that proves it.
    changed = new.add_file('11/mod_resource/content/2/notes.pdf', b'%PDF-1.4 other')
    modules = new.course_contents[101][0]['modules']
    modules[0] = resource_module(501, 'Notes', changed, 'notes.pdf', 14, 2)
    sync(*configure(workdir, new))

    changes, _ = sync(*configure(workdir, new))

    assert describe(changes) == []
    assert views(new) == []


def age_answers_of(workdir, site):
    database = StateRecorder(*configure(workdir, site))
    with database._transaction() as cursor:
        cursor.execute(
            'UPDATE remembered_answers SET includes_changes_until = 0 WHERE site_url = ? AND request LIKE ?;',
            (site.base_url, '%assign%'),
        )


def test_a_file_of_a_remembered_answer_comes_from_the_new_address(workdir, move, names):
    old, new = move
    old.file_errors[ESSAY] = Response('Broken', status=500)
    _, failed = sync(*configure(workdir, old))
    assert len(failed) == 1
    fill(new)
    names.received.clear()

    _, failed = sync(*configure(workdir, new))

    assert failed == []
    assert new.downloads == [f'/webservice/pluginfile.php/{ESSAY}']
    assert names.received_at(old.base_url.rstrip('/')) == []
    assert views(new) == []


# --- What failed before the move ---


ATTACHMENT = '70/mod_forum/attachment/21/plan.pdf'


def add_post(site):
    attachment = {
        'filename': 'plan.pdf',
        'filepath': '/',
        'filesize': 4,
        'timemodified': CHANGED_AT,
        'url': site.add_file(ATTACHMENT, b'plan'),
    }
    post = {
        'id': 21,
        'subject': 'Plan',
        'message': 'See the plan',
        'author': {'id': 9, 'fullname': 'Kim'},
        'timecreated': CHANGED_AT,
        'attachments': [attachment],
    }
    discussion = {'id': 1, 'discussion': 20, 'name': 'Plan', 'subject': 'Plan', 'created': CHANGED_AT}
    discussion |= {'timemodified': CHANGED_AT, 'numreplies': 0, 'timestart': 0}
    site.ws['mod_forum_get_forum_discussions'] = {'discussions': [discussion]}
    site.ws['mod_forum_get_discussion_posts'] = {'posts': [post]}


def test_a_file_of_a_forum_that_failed_before_the_move_arrives_after_it(workdir, renamed, names, caplog):
    old, new = renamed
    add_post(old)
    old.file_errors[ATTACHMENT] = Response('Broken', status=500)
    _, failed = sync(*configure(workdir, old))
    assert [task.file.content_filename for task in failed] == ['plan.pdf']
    fill(new)
    new.add_file(ATTACHMENT, b'plan')
    names.received.clear()

    _, failed = sync(*configure(workdir, new))

    assert failed == []
    assert new.downloads == [f'/webservice/pluginfile.php/{ATTACHMENT}']
    assert names.received_at(old.base_url.rstrip('/')) == []
    assert 'on another site' not in caplog.text


def test_a_file_that_failed_at_another_moodle_is_not_asked_for(workdir, renamed, caplog):
    old, other = renamed
    add_post(old)
    old.file_errors[ATTACHMENT] = Response('Broken', status=500)
    sync(*configure(workdir, old))
    fill(other, notes_time=2)
    other.add_file(ATTACHMENT, b'of somebody else')

    sync(*configure(workdir, other))

    assert not any(ATTACHMENT in path for path in other.downloads)
    assert '1 files of earlier runs are skipped' in caplog.text
    assert '--full-sync' in caplog.text


# --- Another Moodle in the same folder ---


def test_another_moodle_with_the_same_ids_gets_its_own_answers(workdir, renamed):
    old, other = renamed
    sync(*configure(workdir, old))
    fill(other, notes_time=2)

    sync(*configure(workdir, other))

    assert sorted(views(other)) == sorted(LOGGING_FUNCTIONS)


def test_a_copy_of_a_moodle_gets_its_own_answers_for_new_activities(workdir, renamed):
    "Both have the notes of the time before the copy. After it, each got an assignment with the next id."
    old, copied = renamed
    sync(*configure(workdir, old))
    fill(copied, essay='Something else')

    sync(*configure(workdir, copied))

    assert views(copied) == ['mod_assign_get_submission_status']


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
        ([resource(OLD_SITE), resource(OLD_SITE, 502, '12/mod_resource/content/1/b.pdf')], 'label', False),
        ([resource(OLD_SITE), resource(OLD_SITE, 502, '12/mod_resource/content/1/b.pdf')], 'other course', False),
        ([resource(OLD_SITE), resource(OLD_SITE, 502, '12/mod_resource/content/1/b.pdf')], 'other context', False),
        ([resource(OLD_SITE), resource(OLD_SITE, 502, '12/mod_resource/content/1/b.pdf')], 'same', True),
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
    assert (addresses.to_current_address(page) == page) is not is_the_same


@pytest.mark.parametrize('damage', [None, 'text', [None], [{'modules': None}], [{'modules': [{'id': None}, 'x']}]])
def test_a_damaged_course_is_no_evidence(damage):
    addresses = find_former_addresses(parse(NEW_SITE), {101: damage}, [course([resource(OLD_SITE)])], {})

    assert not addresses.has_any


def test_activities_after_the_last_shared_file_need_the_same_name():
    entries = [resource(OLD_SITE), description(600, 'x', 1), description(601, 'x', 1)]
    listed = contents(NEW_SITE)
    listed[101][0]['modules'] += [
        {'id': 600, 'name': 'Hint', 'modname': 'label'},
        {'id': 601, 'name': 'Other', 'modname': 'label'},
    ]

    addresses = find_former_addresses(parse(NEW_SITE), listed, [course(entries)], {})

    known = {id_ for id_ in (400, 501, 600, 601, 602) if addresses.has_same_answer(OLD_SITE, id_, 'x')}
    assert known == {400, 501, 600}


def test_a_course_is_known_by_an_activity_and_not_by_its_number():
    addresses = find_former_addresses(
        parse(NEW_SITE), contents(NEW_SITE, course_id=900), [course([resource(OLD_SITE)], 900)], {}
    )

    known = {
        (id_, name) for id_ in (900, 901) for name in ('x', NOTE) if addresses.has_same_answer(OLD_SITE, id_, name)
    }
    assert known == {(900, NOTE)}


# --- Answers ---


def test_only_answers_that_are_the_same_come_from_another_address(tmp_path):
    database = str(tmp_path / 'state.db')
    there = AnswerStore(database, OLD_SITE, 7)
    there.save(1, 'a', {'from': 'there'}, 10, False)
    there.save(2, 'a', {'from': 'there'}, 20, False)

    here = AnswerStore(database, NEW_SITE, 7, lambda _site, module_id, _request: module_id == 1)

    assert here.load(1, 'a').answer == {'from': 'there'}
    assert here.load(1, 'a').is_from_another_address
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


# --- Texts ---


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
        (expected in addresses.with_other_addresses(text)) if expected else not [*addresses.with_other_addresses(text)]
    )


def test_a_skipped_link_stays_skipped(workdir, fake_moodle):
    addresses = find_former_addresses(parse(NEW_SITE), contents(NEW_SITE), [course([resource(OLD_SITE)])], {})
    skipped, other = (link(f'{NEW_SITE}mod/quiz/view.php?id={id_}') for id_ in (9, 10))
    skipped_before = link(f'{OLD_SITE}mod/quiz/view.php?id=9')
    database = StateRecorder(*load_configured(workdir, fake_moodle))

    use_saved_addresses([course([skipped, other])], database, addresses, [always_skip_key(101, skipped_before)])

    assert (skipped.content_fileurl, skipped.content_filename) == (skipped_before.content_fileurl,) * 2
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
        use_saved_addresses([course(listed)], database, addresses, [])

    check_that_work_grows_with_length(compare)
