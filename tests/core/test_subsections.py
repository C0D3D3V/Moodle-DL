"""A subsection of Moodle 4.5 and later gets a folder inside that of the section above it."""

import gettext
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from moodle_dl.cli import database_manager
from moodle_dl.core.courses import fetch_sections
from moodle_dl.core.session import Session
from moodle_dl.database import StateRecorder
from moodle_dl.file_naming import clean_section_name
from moodle_dl.moodle import moodle_service, result_builder
from moodle_dl.moodle.answer_fields import DamagedAnswerError
from moodle_dl.moodle.course_sections import read_sections
from moodle_dl.moodle.result_builder import ResultBuilder
from moodle_dl.moodle.subsections import find_parent_names
from moodle_dl.notifications.message import Room
from moodle_dl.notifications.message_builder import MessageBuilder
from moodle_dl.notifications.news import State, collect_news
from moodle_dl.types import MoodleURL
from tests.conftest import changed_files, load_configured, sync
from tests.core.test_notification_messages import make_course, make_file
from tests.fake_forum import Forum
from tests.fake_moodle import file_error, resource_module, section


def _builder() -> ResultBuilder:
    return ResultBuilder(MoodleURL(False, 'moodle.invalid', '/'), 2024100700, {})


def _resource(module_id: int, name: str, filename: str) -> dict:
    url = f'https://moodle.invalid/webservice/pluginfile.php/1/mod_resource/content/{module_id}/{filename}'
    return resource_module(module_id, name, url, filename, 10, 1_700_000_000)


def _activity(section_id, instance: int = 718, **changes) -> dict:
    "The activity in the parent that stands for the subsection"
    return {
        'id': 667959,
        'name': 'Exercises',
        'modname': 'subsection',
        'instance': instance,
        'customdata': f'{{"sectionid":"{section_id}"}}',
        **changes,
    }


def _subsection(section_id, name: str, modules: list[dict], instance: int = 718) -> dict:
    "As Moodle sends it to the app"
    return {
        **section(section_id, f'<span class="course-mod_subsection">{name}</span>', modules, 13),
        'component': 'mod_subsection',
        'itemid': instance,
    }


def _normal(section_id, name: str, modules: list[dict]) -> dict:
    return {**section(section_id, name, modules), 'component': None, 'itemid': None}


def test_subsection_strips_html_span_and_groups_under_parent():
    sections = [
        _normal(109450, 'Example name', [_activity(162999)]),
        _subsection(162999, 'Example Subsection', [_resource(700001, 'Slides', 'slides.pdf')]),
    ]

    (file,) = _builder().get_files_in_sections(sections, {})

    assert file.section_path == ('Example name', 'Example Subsection')
    assert file.section_title == 'Example name / Example Subsection'
    assert file.section_id == 162999


def test_section_summary_lies_in_the_subsection_too():
    subsection = {**_subsection(2, 'Unit A', [_resource(30, 'Notes', 'notes.pdf')]), 'summary': '<p>Read this</p>'}

    files = _builder().get_files_in_sections([_normal(1, 'Module 1', [_activity(2)]), subsection], {})

    assert [file.section_path for file in files] == [('Module 1', 'Unit A')] * 2


@pytest.mark.parametrize(
    ('name', 'cleaned'),
    [
        ('<span class="course-mod_subsection">Exercises &amp; more</span>', 'Exercises &amp; more'),
        ('<span class="course-mod_subsection">a &lt; b <b>c</b></span>', 'a &lt; b <b>c</b>'),
        ('<span class="course-mod_subsection"></span>', ''),
        ('Week 3/4 <1\xad2>', 'Week 3/4 <1\xad2>'),
        ('Topic &amp; Subtopic', 'Topic &amp; Subtopic'),
        ('The tag <b> and </b>', 'The tag <b> and </b>'),
        ('<span class="multilang" lang="en">Week 1</span>', '<span class="multilang" lang="en">Week 1</span>'),
        ('&lt;span class="course-x"&gt;Tags&lt;/span&gt;', '&lt;span class="course-x"&gt;Tags&lt;/span&gt;'),
        (None, ''),
        (['Week 1'], ''),
    ],
)
def test_only_the_tag_of_moodle_is_removed_from_a_name(name, cleaned):
    assert clean_section_name(name) == cleaned


@pytest.mark.parametrize(
    'changes',
    [
        pytest.param({'instance': None}, id='section as text'),
        pytest.param({'instance': None, 'customdata': '{"sectionid":2}'}, id='section as number'),
        pytest.param({'customdata': ''}, id='empty'),
        pytest.param({'customdata': 'null'}, id='null'),
        pytest.param({'customdata': '{}'}, id='no section'),
        pytest.param({'customdata': '{"sectionid":"99"}'}, id='unknown section'),
        pytest.param({'customdata': '{"sectionid":"1"}'}, id='section of no subsection'),
        pytest.param({'customdata': '', 'instance': '718'}, id='instance as text'),
    ],
)
def test_parent_is_found_by_the_section_or_by_the_instance(changes):
    sections = [_normal(1, 'Week 1', [_activity(2, **changes)]), _subsection(2, 'Exercises', [])]

    assert find_parent_names(read_sections(sections)) == ['', 'Week 1']


def test_ids_of_sections_can_be_texts():
    sections = [_normal('1', 'Week 1', [_activity(2, instance=None)]), _subsection('2', 'Exercises', [])]

    assert find_parent_names(read_sections(sections)) == ['', 'Week 1']


@pytest.mark.parametrize(
    'customdata',
    [
        None,
        [],
        {'sectionid': 2},
        '{not json',
        '[2]',
        '[' * 100_000,
        '{"sectionid":"²"}',
        f'{{"sectionid":"{"9" * 5000}"}}',
    ]
    + [f'{{"sectionid":{value}}}' for value in ('null', 'true', '[2]', '2.5', '9' * 5000)],
    ids=lambda value: str(value)[:20],
)
def test_odd_customdata_means_no_parent(customdata):
    sections = [
        _normal(1, 'Week 1', [_activity(2, instance=None, customdata=customdata)]),
        _subsection(2, 'Exercises', []),
    ]

    assert find_parent_names(read_sections(sections)) == ['', '']


@pytest.mark.parametrize('changes', [{'instance': {}}, {'modname': 'label'}, {'customdata': {}, 'instance': []}])
def test_odd_activity_means_no_parent(changes):
    sections = [_normal(1, 'Week 1', [_activity(99, **changes)]), _subsection(2, 'Exercises', [])]

    assert find_parent_names(read_sections(sections)) == ['', '']


def test_odd_fields_of_a_subsection_mean_no_parent_and_hide_no_other_one():
    odd = {**_subsection(3, 'Solutions', []), 'component': ['mod_subsection'], 'itemid': {}}
    sections = [odd, _normal(1, 'Week 1', [_activity(2)]), _subsection(2, 'Exercises', [])]

    assert find_parent_names(read_sections(sections)) == ['', '', 'Week 1']


def test_normal_section_never_gets_a_parent():
    sections = [_normal(1, 'Week 1', [_activity(2)]), section(2, 'Week 2', [])]

    assert find_parent_names(read_sections(sections)) == ['', '']


def test_sections_that_contain_themselves_or_each_other_get_one_level():
    sections = [
        _subsection(1, 'A', [_activity(1, 1), _activity(2, 2)], instance=1),
        _subsection(2, 'B', [_activity(1, 1)], instance=2),
    ]

    assert find_parent_names(read_sections(sections)) == ['B', 'A']


def test_first_parent_wins():
    sections = [
        _normal(1, 'Week 1', [_activity(3)]),
        _normal(2, 'Week 2', [_activity(3)]),
        _subsection(3, 'Exercises', []),
    ]

    assert find_parent_names(read_sections(sections)) == ['', '', 'Week 1']


class CourseWithSubsection:
    def __init__(self, site):
        self.site = site
        self.parent, self.name = 'Week 1', 'Exercises &amp; more'
        self.is_parent_hidden = False
        self.files_inside = [self.add_resource(502, 'inside.pdf')]
        self.more_sections = []
        self.show()

    def add_resource(self, module_id: int, filename: str) -> dict:
        url = self.site.add_file(f'{module_id}/mod_resource/content/1/{filename}', f'content {module_id}'.encode())
        return resource_module(module_id, filename, url, filename, len(f'content {module_id}'), 1_700_000_000)

    def show(self) -> None:
        self.site.ws['core_enrol_get_users_courses'] = []
        subsection = {**_subsection(12, self.name, self.files_inside), 'summary': '<p>Read this</p>'}
        parent = _normal(11, self.parent, [self.add_resource(501, 'top.pdf'), _activity(12)])
        if self.is_parent_hidden:
            parent['modules'] = []
        self.site.add_course(101, 'Linear Algebra', [parent, *self.more_sections, subsection])


@pytest.fixture
def course(fake_moodle):
    return CourseWithSubsection(fake_moodle)


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_descriptions=True)


def files_on_disk(workdir) -> set[str]:
    root = workdir / 'Linear Algebra'
    return {path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file()}


def sync_without_a_change(configured) -> None:
    changes, failed = sync(*configured)
    assert (changed_files(changes), failed) == ([], [])


INSIDE = 'Week 1/Exercises & more/inside.pdf'
SUMMARY = 'Week 1/Exercises & more/Section summary.md'


def test_sync_puts_the_folder_of_a_subsection_into_that_of_its_parent(course, configured, fake_moodle, workdir):
    _, failed = sync(*configured)

    assert failed == []
    assert files_on_disk(workdir) == {'Week 1/top.pdf', INSIDE, SUMMARY}
    (stored,) = StateRecorder(*configured).get_stored_files()
    assert {file.section_title for file in stored.files} == {'Week 1', 'Week 1 / Exercises &amp; more'}
    assert not any('span' in f'{file}' for file in stored.files)
    sync_without_a_change(configured)


def test_slash_in_a_name_makes_no_further_folder(course, configured, workdir):
    course.parent, course.name = 'Theory 1/2', 'Part 3/4'
    course.show()

    sync(*configured)

    (path,) = workdir.rglob('inside.pdf')
    assert len(path.relative_to(workdir / 'Linear Algebra').parts) == 3


def test_subsections_and_sections_of_the_same_name_have_folders_of_their_own(course, configured, workdir):
    course.name = 'Exercises'
    course.more_sections = [
        _normal(13, 'Exercises', [course.add_resource(503, 'inside.pdf')]),
        _normal(14, 'Week 2', [_activity(15, 719)]),
        _subsection(15, 'Exercises', [course.add_resource(504, 'inside.pdf')], instance=719),
    ]
    course.show()

    sync(*configured)

    assert {path for path in files_on_disk(workdir) if path.endswith('inside.pdf')} == {
        'Week 1/Exercises/inside.pdf',
        'Exercises/inside.pdf',
        'Week 2/Exercises/inside.pdf',
    }


@pytest.mark.parametrize(
    ('options', 'path'),
    [
        ({'options_of_courses': {'101': {'create_directory_structure': False}}}, 'inside.pdf'),
        ({'restricted_filenames': True}, 'Week_1/Exercises_more/inside.pdf'),
    ],
)
def test_options_for_folders_hold_for_subsections(course, fake_moodle, workdir, options, path):
    sync(*load_configured(workdir, fake_moodle, **options))

    (found,) = workdir.rglob('inside.pdf')
    assert found.relative_to(workdir).as_posix().partition('/')[2] == path


@pytest.mark.parametrize(
    ('excluded_id', 'files'), [(11, {INSIDE, SUMMARY}), (12, {'Week 1/top.pdf'})], ids=['parent', 'subsection']
)
def test_only_the_excluded_section_itself_is_left_out(course, fake_moodle, workdir, excluded_id, files):
    options = {'options_of_courses': {'101': {'excluded_sections': [excluded_id]}}}

    sync(*load_configured(workdir, fake_moodle, download_descriptions=True, **options))

    assert files_on_disk(workdir) == files


def test_subsection_of_a_hidden_parent_lies_in_the_course(course, configured, workdir):
    course.is_parent_hidden = True
    course.show()

    sync(*configured)

    assert 'Exercises & more/inside.pdf' in files_on_disk(workdir)


def test_choice_of_sections_shows_the_cleaned_name(course, configured):
    config, opts = configured

    assert fetch_sections(Session(opts, config), 101) == [
        {'id': 11, 'name': 'Week 1'},
        {'id': 12, 'name': 'Exercises &amp; more'},
    ]


def test_section_with_its_id_as_text_can_be_chosen(course, configured, fake_moodle):
    config, opts = configured
    fake_moodle.course_contents[101][1]['id'] = '12'
    fake_moodle.course_contents[101] += [None, {'id': [], 'name': 'odd'}]

    assert [section['id'] for section in fetch_sections(Session(opts, config), 101)] == [11, 12]


def sync_with_older_version(monkeypatch, configured, failures: int = 0) -> None:
    "It knows no parents and no column for them."
    with monkeypatch.context() as patch:
        patch.setattr(result_builder, 'clean_section_name', lambda name: name)
        patch.setattr(result_builder, 'find_parent_names', lambda sections: [''] * len(sections))
        _, failed = sync(*configured)
    assert len(failed) == failures
    with closing(sqlite3.connect(StateRecorder(*configured).db_file)) as connection:
        connection.execute('UPDATE files SET notified = 1')
        connection.execute('ALTER TABLE files DROP COLUMN parent_section_name')
        connection.execute('PRAGMA user_version = 5')
        connection.commit()


def test_archive_of_an_older_version_moves_without_a_download(course, configured, fake_moodle, workdir, monkeypatch):
    sync_with_older_version(monkeypatch, configured)
    (old_path,) = workdir.rglob('inside.pdf')
    assert 'span' in old_path.parent.name
    old_path.write_bytes(b'with notes of the student')
    fake_moodle.files.clear()

    _, failed = sync(*configured)

    assert failed == []
    assert not old_path.exists()
    assert (workdir / 'Linear Algebra' / INSIDE).read_bytes() == b'with notes of the student'
    # The text is written once more, and the old one stays.
    assert files_on_disk(workdir) == {'Week 1/top.pdf', INSIDE, SUMMARY, f'{old_path.parent.name}/Section summary.md'}
    sync_without_a_change(configured)
    sync_without_a_change(configured)


def test_message_about_the_move_contains_no_tag(course, configured, monkeypatch):
    sync_with_older_version(monkeypatch, configured)
    sync(*configured)

    (news,) = collect_news(StateRecorder(*configured).changes_to_notify(), configured[0])

    (moved,) = [change for change in news.changes if change.old_place]
    assert (moved.old_place, moved.section) == ('Exercises &amp; more', 'Week 1 / Exercises &amp; more')
    assert not any('span' in change.section for change in news.changes)


@pytest.mark.parametrize(('attribute', 'folder'), [('parent', 'Intro/Exercises & more'), ('name', 'Week 1/Intro')])
def test_new_name_of_a_section_moves_its_files(course, configured, fake_moodle, workdir, attribute, folder):
    sync(*configured)
    setattr(course, attribute, 'Intro')
    course.show()
    fake_moodle.files.clear()

    _, failed = sync(*configured)

    assert failed == []
    (path,) = workdir.rglob('inside.pdf')
    assert path.parent == workdir / 'Linear Algebra' / Path(folder)
    sync_without_a_change(configured)


@pytest.fixture
def forum(fake_moodle):
    "In a subsection"
    forum = Forum(fake_moodle, 2)
    (week,) = fake_moodle.course_contents[101]
    fake_moodle.course_contents[101] = [
        _normal(10, 'Week 1', [_activity(12)]),
        _subsection(12, 'Exercises', week['modules']),
    ]
    return forum


@pytest.fixture
def configured_with_forums(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_forums=True)


def full_sync(config, opts):
    return sync(config, replace(opts, full_sync=True))


def folders_of_posts(workdir) -> set[str]:
    root = workdir / 'Linear Algebra'
    return {path.relative_to(root).as_posix().partition('/Questions/')[0] for path in root.rglob('*.md')}


def test_full_sync_finds_the_saved_posts_of_a_subsection(forum, configured_with_forums, workdir):
    sync(*configured_with_forums)

    changes, failed = full_sync(*configured_with_forums)

    assert (changed_files(changes), failed) == ([], [])
    assert folders_of_posts(workdir) == {'Week 1/Exercises'}


def test_saved_posts_of_an_older_version_stay_and_get_no_second_copy(
    forum, configured_with_forums, workdir, monkeypatch
):
    sync_with_older_version(monkeypatch, configured_with_forums)
    (old_folder,) = folders_of_posts(workdir)

    changes, failed = full_sync(*configured_with_forums)

    assert (changed_files(changes), failed) == ([], [])
    assert folders_of_posts(workdir) == {old_folder}


def test_reply_after_the_update_leaves_the_saved_discussion_together(
    forum, configured_with_forums, workdir, monkeypatch
):
    sync_with_older_version(monkeypatch, configured_with_forums)
    saved_before = files_on_disk(workdir)
    forum.add_reply(1, 50, 1_700_001_000)

    changes, failed = sync(*configured_with_forums)

    assert failed == []
    (reply,) = changed_files(changes)
    assert reply.section_path == ('Week 1', 'Exercises')
    assert '50' in reply.content_filename
    # The text, attachment and picture of both discussions
    assert len(saved_before) == 6
    assert files_on_disk(workdir) - saved_before == {
        Path(reply.saved_to).relative_to(workdir / 'Linear Algebra').as_posix()
    }
    assert saved_before < files_on_disk(workdir)
    changes, failed = full_sync(*configured_with_forums)
    assert (changed_files(changes), failed) == ([], [])
    sync_without_a_change(configured_with_forums)
    sync_without_a_change(configured_with_forums)


def test_link_of_a_saved_post_stays_beside_it(forum, workdir, fake_moodle, monkeypatch):
    read_posts = fake_moodle.ws['mod_forum_get_discussion_posts']

    def add_link(form):
        answer = read_posts(form)
        answer['posts'][0]['message'] += f'<a href="{fake_moodle.base_url}elsewhere.html">notes</a>'
        return answer

    fake_moodle.ws['mod_forum_get_discussion_posts'] = add_link
    configured = load_configured(workdir, fake_moodle, download_forums=True, download_links_in_descriptions=True)
    sync_with_older_version(monkeypatch, configured)
    (stored,) = StateRecorder(*configured).get_stored_files()
    assert 'description-url' in {file.content_type for file in stored.files}
    forum.add_reply(1, 50, 1_700_001_000)

    changes, _ = sync(*configured)

    (reply,) = changed_files(changes)
    assert '50' in reply.content_filename
    sync_without_a_change(configured)


def test_file_of_a_post_that_an_older_version_noted_arrives_beside_its_post(
    forum, configured_with_forums, fake_moodle, workdir, monkeypatch
):
    fake_moodle.file_errors[forum.attachment(1)] = file_error('filenotfound')
    sync_with_older_version(monkeypatch, configured_with_forums, failures=1)
    (old_folder,) = folders_of_posts(workdir)
    with closing(sqlite3.connect(StateRecorder(*configured_with_forums).db_file)) as connection:
        ((content,),) = connection.execute('SELECT content FROM pending_files').fetchall()
        note = json.loads(content)
        assert 'span' in note['section_name']
        del note['parent_section_name']
        connection.execute('UPDATE pending_files SET content = ?, next_try = 0', (json.dumps(note),))
        connection.commit()
    fake_moodle.file_errors.clear()

    _, failed = sync(*configured_with_forums)

    assert failed == []
    (attachment,) = workdir.rglob('1.pdf')
    assert attachment.parent == next(workdir.rglob('1.png')).parent
    assert attachment.relative_to(workdir / 'Linear Algebra').parts[0] == old_folder


@pytest.fixture
def configured_flat(workdir, fake_moodle):
    options = {'options_of_courses': {'101': {'create_directory_structure': False}}}
    return load_configured(workdir, fake_moodle, download_descriptions=True, **options)


def test_flat_archive_of_an_older_version_gets_no_second_text(course, configured_flat, workdir, monkeypatch):
    sync_with_older_version(monkeypatch, configured_flat)
    saved_before = files_on_disk(workdir)

    changes, failed = sync(*configured_flat)

    assert failed == []
    assert [file.content_filename for file in changed_files(changes)] == ['inside.pdf']
    assert files_on_disk(workdir) == saved_before == {'top.pdf', 'inside.pdf', 'Section summary.md'}
    (stored,) = StateRecorder(*configured_flat).get_stored_files()
    assert {file.section_path for file in stored.files} == {('Week 1',), ('Week 1', 'Exercises &amp; more')}
    sync_without_a_change(configured_flat)


def test_flat_text_that_changes_with_the_name_of_its_section_replaces_the_old_one(
    course, configured_flat, fake_moodle, workdir
):
    sync(*configured_flat)
    course.name = 'Intro'
    course.show()
    fake_moodle.course_contents[101][-1]['summary'] = '<p>Read that</p>'

    _, failed = sync(*configured_flat)

    assert failed == []
    assert files_on_disk(workdir) == {'top.pdf', 'inside.pdf', 'Section summary.md', 'Section summary_old.md'}
    assert 'Read that' in (workdir / 'Linear Algebra' / 'Section summary.md').read_text()
    sync_without_a_change(configured_flat)


@pytest.mark.parametrize('order', [1, -1])
def test_summaries_of_two_flat_sections_are_not_mixed_up(course, configured_flat, fake_moodle, workdir, order):
    fake_moodle.course_contents[101][0]['summary'] = '<p>The first week</p>'
    sync(*configured_flat)
    texts = {path: path.read_text() for path in workdir.rglob('*.md')}
    sections = fake_moodle.course_contents[101]
    sections[0]['name'], sections[1]['name'] = 'Exercises', 'Week 1'
    fake_moodle.course_contents[101] = sections[::order]

    sync(*configured_flat)

    assert len(texts) == 2
    assert {path: path.read_text() for path in workdir.rglob('*.md')} == texts
    sync_without_a_change(configured_flat)


def configure_with_all_readers(workdir, fake_moodle, **options):
    "Forums and quizzes look for their activities in the sections too."
    return load_configured(
        workdir, fake_moodle, download_forums=True, download_quizzes=True, download_descriptions=True, **options
    )


def add_other_course(course, *more_files: str) -> None:
    files = [course.add_resource(900 + number, name) for number, name in enumerate(['other.pdf', *more_files])]
    course.site.add_course(202, 'Analysis', [section(21, 'Week 1', files)])


DAMAGE_THAT_HIDES_A_PLACE = [
    pytest.param(lambda sections: sections.append(None), id='section is null'),
    pytest.param(lambda sections: sections.insert(0, 'text'), id='section is a text'),
    pytest.param(lambda sections: sections[-1].update(id=[]), id='id of a section is a list'),
    pytest.param(lambda sections: sections[-1].update(id=None), id='id of a section is null'),
    pytest.param(lambda sections: sections[0].update(name=['x']), id='name of a section is a list'),
    pytest.param(lambda sections: sections[0].update(name=None), id='name of a section is null'),
    pytest.param(lambda sections: sections[0].update(modules=None), id='modules are null'),
    pytest.param(lambda sections: sections[0].update(modules={'1': {}}), id='modules are an object'),
    pytest.param(lambda sections: sections[-1].pop('modules'), id='no modules'),
    pytest.param(lambda sections: sections[0]['modules'].append(None), id='module is null'),
    pytest.param(lambda sections: sections[0]['modules'][0].update(id={}), id='id of a module is an object'),
    pytest.param(lambda sections: sections[0]['modules'][0].update(name=None), id='name of a module is null'),
    pytest.param(lambda sections: sections[0]['modules'][0].update(modname=None), id='modname is null'),
]


@pytest.mark.parametrize('damage', DAMAGE_THAT_HIDES_A_PLACE)
def test_damage_that_hides_a_place_leaves_out_the_course_in_this_run(course, fake_moodle, workdir, damage):
    add_other_course(course)
    configured = configure_with_all_readers(workdir, fake_moodle)
    sync(*configured)
    saved_before = files_on_disk(workdir)
    course.files_inside.append(course.add_resource(510, 'new.pdf'))
    course.show()
    add_other_course(course, 'other new.pdf')
    damage(fake_moodle.course_contents[101])

    changes, failed = sync(*configured)

    assert failed == []
    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('other new.pdf', False)]
    assert files_on_disk(workdir) == saved_before

    course.show()
    add_other_course(course, 'other new.pdf')
    changes, failed = sync(*configured)
    assert ([file.content_filename for file in changed_files(changes)], failed) == (['new.pdf'], [])
    sync_without_a_change(configured)


@pytest.mark.parametrize(
    'damage',
    [
        pytest.param(lambda sections: sections[0].update(summary=['text']), id='summary is a list'),
        pytest.param(lambda sections: sections[-1].update(summary=7), id='summary with a file is a number'),
        pytest.param(lambda sections: sections[0]['modules'][-1].update(description={}), id='description is an object'),
        pytest.param(lambda sections: sections[0]['modules'][0].update(url=[]), id='url is a list'),
        pytest.param(lambda sections: sections[0]['modules'][0].update(contents=None), id='contents are null'),
        pytest.param(lambda sections: sections[0]['modules'][0].update(contents=[None]), id='content is null'),
    ]
    + [
        pytest.param(
            lambda sections, name=name, value=value: sections[0]['modules'][0]['contents'][0].update({name: value}),
            id=f'{name} is {value}',
        )
        for name, value in [
            ('filename', None),
            ('filename', ['x']),
            ('filepath', ['x']),
        ]
    ],
)
def test_damaged_text_or_file_is_left_out_alone(course, fake_moodle, workdir, damage, caplog):
    configured = configure_with_all_readers(workdir, fake_moodle)
    sync(*configured)
    saved_before = files_on_disk(workdir)
    course.files_inside.append(course.add_resource(510, 'new.pdf'))
    course.show()
    damage(fake_moodle.course_contents[101])

    changes, failed = sync(*configured)

    assert failed == []
    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('new.pdf', False)]
    assert saved_before <= files_on_disk(workdir)
    assert len(files_on_disk(workdir)) == len(saved_before) + 1
    assert 'can not be read' in caplog.text

    course.show()
    sync_without_a_change(configured)


@pytest.mark.parametrize(
    ('field', 'value'),
    [('fileurl', None), ('fileurl', 7), ('fileurl', ['x']), ('type', None), ('type', ['file'])],
)
def test_new_file_with_an_odd_address_or_type_counts_as_failed(
    course, fake_moodle, workdir, field, value, caplog, monkeypatch
):
    caplog.set_level('DEBUG')  # The log lines of the run must take such a file.
    configured = configure_with_all_readers(workdir, fake_moodle)
    # With one, the comparison also compares the texts.
    former = [MoodleURL(False, 'old.invalid', '/')]
    monkeypatch.setattr(moodle_service, 'load_former_addresses', lambda _db_file: former)
    sync(*configured)
    saved_before = files_on_disk(workdir)
    odd = course.add_resource(509, 'odd.pdf')
    odd['contents'][0][field] = value
    course.files_inside += [odd, course.add_resource(510, 'new.pdf')]
    course.show()

    changes, failed = sync(*configured)

    assert [task.file.content_filename for task in failed] == ['odd.pdf']
    assert 'has no len' not in caplog.text
    assert sorted((file.content_filename, file.deleted) for file in changed_files(changes)) == [
        ('new.pdf', False),
        ('odd.pdf', False),
    ]
    assert len(files_on_disk(workdir)) == len(saved_before) + 1
    assert saved_before < files_on_disk(workdir)

    changes, failed = sync(*configured)

    assert [task.file.content_filename for task in failed] == ['odd.pdf']
    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('odd.pdf', False)]


@pytest.mark.parametrize('title', ['One', '2024', '[]'])
@pytest.mark.parametrize(
    ('damage', 'warning'),
    [
        pytest.param(lambda contents: contents.__setitem__(0, None), 'of the course 101', id='structure is null'),
        pytest.param(lambda contents: contents[0].update(filename=None), 'of the course 101', id='filename is null'),
        pytest.param(lambda contents: contents[0].update(filepath=['/']), 'of the course 101', id='odd filepath'),
        pytest.param(lambda contents: contents[0].update(filepath=None), None, id='filepath is null'),
        pytest.param(lambda contents: contents[0].update(type=['content']), None, id='odd type'),
    ]
    + [
        pytest.param(
            lambda contents, content=content: contents[0].update(content=content),
            'of the book 700 in the course 101',
            id=f'content is {content}',
        )
        for content in [None, '', '{', 'null', '2024', '["x"]', '[{"title": 5}]', '[{"subitems": null}]']
    ],
)
def test_damaged_structure_of_a_book_keeps_its_chapters_and_its_table(
    course, fake_moodle, workdir, damage, warning, title, caplog
):
    chapter = {**course.add_resource(701, 'index.html')['contents'][0], 'filepath': '/701/', 'content': title}
    structure = {
        'type': 'content',
        'filename': 'structure',
        'filepath': '/',
        'fileurl': None,
        'content': json.dumps([{'title': title, 'href': '701/index.html', 'level': 0, 'subitems': []}]),
    }
    contents = [structure, chapter]
    course.files_inside.append({'id': 700, 'name': 'Script', 'modname': 'book', 'contents': contents})
    course.show()
    fake_moodle.ws['mod_book_get_books_by_courses'] = {
        'books': [{'id': 7, 'course': 101, 'coursemodule': 700, 'name': 'Script', 'intro': ''}]
    }
    configured = configure_with_all_readers(workdir, fake_moodle, download_books=True)
    sync(*configured)
    saved_before = files_on_disk(workdir)
    assert len([path for path in saved_before if '/Script/' in path]) == 2

    damage(contents)
    sync_without_a_change(configured)

    assert files_on_disk(workdir) == saved_before
    warnings = [record.getMessage() for record in caplog.records if 'can not be read' in record.getMessage()]
    assert [warning in text for text in warnings] == ([True] if warning else [])


@pytest.mark.parametrize('damage', [{'url': None}, {'url': ''}, {'url': ['x']}, {}], ids=str)
def test_external_tool_without_an_address_deletes_nothing(damage):
    tool = {'id': 3, 'name': 'Video', 'modname': 'lti'}

    def is_damaged(module: dict) -> bool:
        (read,) = read_sections([{'id': 11, 'name': 'Week 1', 'modules': [module]}])
        return read['is_damaged']

    assert is_damaged({**tool, **damage})
    assert not is_damaged({**tool, 'url': 'https://moodle.invalid/mod/lti/view.php?id=3'})


@pytest.mark.parametrize(
    ('change_section', 'change_module', 'message'),
    [
        ({'id': 'secret'}, {}, 'Moodle sent a section without a usable id.'),
        ({'name': ['secret']}, {}, 'Moodle sent a section without a usable name. Its id is 11.'),
        ({'modules': 'secret'}, {}, 'Moodle did not answer with a list of activities of section 11.'),
        ({'modules': ['secret']}, {}, 'Moodle sent something else than an object for an activity of section 11.'),
        ({}, {'id': 'secret'}, 'Moodle sent an activity of section 11 without a usable id.'),
        ({}, {'modname': None}, 'Moodle sent an activity of section 11 without a usable modname. Its id is 3.'),
    ],
)
def test_error_tells_where_the_damage_is_without_a_text_of_moodle(change_section, change_module, message):
    module = {'id': 3, 'name': 'secret', 'modname': 'label', **change_module}

    with pytest.raises(DamagedAnswerError) as error:
        read_sections([{'id': 11, 'name': 'secret', 'modules': [module], **change_section}])

    assert str(error.value) == message


@pytest.mark.parametrize(
    'damage',
    [
        pytest.param(lambda sections: sections.__setitem__(-1, None), id='section is null'),
        pytest.param(lambda sections: sections[-1].update(id=[]), id='odd id'),
        pytest.param(lambda sections: sections[-1].update(modules=None), id='modules are null'),
        pytest.param(lambda sections: sections[-1].update(summary=[]), id='odd summary'),
    ],
)
def test_damaged_section_that_is_excluded_stays_out(forum, fake_moodle, workdir, damage):
    fake_moodle.add_course(202, 'Analysis', [section(21, 'Week 1', [])])
    options = {'options_of_courses': {'101': {'excluded_sections': [12]}}}
    configured = configure_with_all_readers(workdir, fake_moodle, **options)
    damage(fake_moodle.course_contents[101])

    sync_without_a_change(configured)

    assert files_on_disk(workdir) == set()


@pytest.mark.parametrize('position', [0, 1], ids=['parent', 'section of the forum'])
def test_reply_in_a_damaged_section_arrives_once_with_the_next_healthy_answer(
    forum, configured_with_forums, fake_moodle, workdir, position
):
    fake_moodle.add_course(202, 'Analysis', [section(21, 'Week 1', [])])
    sync(*configured_with_forums)
    saved_before = files_on_disk(workdir)
    forum.add_reply(1, 50, 1_700_001_000)
    damaged_section = fake_moodle.course_contents[101][position]
    modules, damaged_section['modules'] = damaged_section['modules'], None

    sync_without_a_change(configured_with_forums)

    assert files_on_disk(workdir) == saved_before
    damaged_section['modules'] = modules
    changes, _ = sync(*configured_with_forums)
    (reply,) = changed_files(changes)
    assert reply.section_path == ('Week 1', 'Exercises')
    sync_without_a_change(configured_with_forums)


def test_odd_answers_of_a_healthy_moodle_are_no_damage():
    address = {'type': 'url', 'filename': 'Link', 'filepath': None, 'fileurl': 'https://example.org'}
    structure = {'type': 'content', 'filename': 'structure', 'filepath': '/', 'fileurl': None, 'content': '[]'}
    label = {'id': '2', 'name': '', 'modname': 'label', 'description': None}
    modules = [label, {'id': 3, 'name': 'Book', 'modname': 'book', 'contents': [address, structure]}]

    (read,) = read_sections([{'id': -1, 'name': '', 'summary': None, 'modules': modules}])

    assert not read['is_damaged']
    assert 'summary' not in read
    assert read['modules'][0] == {'id': 2, 'name': '', 'modname': 'label', 'is_damaged': False}
    assert read['modules'][1]['contents'] == [address, structure]


def test_move_to_a_place_with_the_same_title_names_no_old_place(course, configured, fake_moodle, monkeypatch):
    sync_with_older_version(monkeypatch, configured)
    course.is_parent_hidden = True
    course.show()
    sync(*configured)

    (news,) = collect_news(StateRecorder(*configured).changes_to_notify(), configured[0])

    (moved,) = [change for change in news.changes if change.name == 'inside.pdf']
    assert (moved.state, moved.section, moved.old_place) == (State.MOVED, 'Exercises &amp; more', '')


def test_wizard_keeps_sections_with_the_same_title_apart(monkeypatch):
    files = [
        make_file('of the section.pdf', section='Exercises'),
        make_file('of the subsection.pdf', section='<span class="course-mod_subsection">Exercises</span>'),
    ]
    offered = []

    def select(options, **_):
        offered.append(options)
        return [2] if len(offered) == 1 else [0]

    monkeypatch.setattr(database_manager.Cutie, 'select', lambda **_: 0)
    monkeypatch.setattr(database_manager.Cutie, 'select_multiple', select)

    selected = database_manager.DatabaseManager._select_files([make_course(files=files)], '', '')

    assert selected == files[1:]
    assert not any('span' in option for option in offered[0])


def test_subsections_of_a_section_with_a_long_name_look_different_in_a_message(configured):
    files = [
        make_file(f'{name[:5]}.pdf', section=name, parent_section_name='A very long name ' * 8)
        for name in ('Exercises', 'Solutions', 'Notes ' * 30)
    ]
    news = collect_news([make_course(files=files)], configured[0])
    message = MessageBuilder(gettext.NullTranslations()).build_changes(news, Room(None, None, None, None, None))

    places = [entry.place for group in message.groups for entry in group.entries]
    assert [place.partition(' / ')[2] for place in places[:2]] == ['Exercises', 'Solutions']
    assert all(len(place) <= 80 and place.startswith('A very long name') for place in places)
    assert 'Notes' in places[2]
