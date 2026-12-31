from moodle_dl.moodle.result_builder import ResultBuilder
from moodle_dl.types import MoodleURL


def _builder() -> ResultBuilder:
    return ResultBuilder(MoodleURL(False, 'moodle.invalid', '/'), 2024100700, {})


def _resource(module_id: int, name: str, filename: str) -> dict:
    return {
        'id': module_id,
        'name': name,
        'modname': 'resource',
        'contents': [
            {
                'type': 'file',
                'filename': filename,
                'filepath': '/',
                'filesize': 10,
                'fileurl': f'https://moodle.invalid/webservice/pluginfile.php/1/mod_resource/content/{module_id}/{filename}',
                'timemodified': 1700000000,
            }
        ],
    }


def test_subsection_strips_html_span_and_groups_under_parent():
    sections = [
        {
            'id': 109450,
            'name': 'Example name',
            'section': 6,
            'uservisible': True,
            'modules': [
                {
                    'id': 667959,
                    'name': 'Example Subsection',
                    'modname': 'subsection',
                    'customdata': '{"sectionid":"162999"}',
                }
            ],
        },
        {
            'id': 162999,
            'name': '<span class="course-mod_subsection">Example Subsection</span>',
            'section': 13,
            'component': 'mod_subsection',
            'itemid': 718,
            'modules': [_resource(700001, 'Slides', 'slides.pdf')],
        },
    ]

    files = _builder().get_files_in_sections(sections, {})

    assert len(files) == 1
    assert files[0].section_name == 'Example name_Example Subsection'
    assert files[0].section_id == 162999


def test_subsection_strips_escaped_html_span():
    sections = [
        {
            'id': 1,
            'name': 'Week 1',
            'modules': [
                {
                    'id': 10,
                    'name': 'Sub',
                    'modname': 'subsection',
                    'customdata': '{"sectionid": 2}',
                }
            ],
        },
        {
            'id': 2,
            'name': '&lt;span class="course-mod_subsection"&gt;Lab Notes&lt;/span&gt;',
            'component': 'mod_subsection',
            'modules': [_resource(20, 'Sheet', 'sheet.pdf')],
        },
    ]

    files = _builder().get_files_in_sections(sections, {})

    assert [file.section_name for file in files] == ['Week 1_Lab Notes']


def test_nested_subsections_and_section_summary():
    sections = [
        {
            'id': 1,
            'name': 'Module 1',
            'modules': [{'id': 10, 'name': 'Unit A', 'modname': 'subsection', 'customdata': '{"sectionid":"2"}'}],
        },
        {
            'id': 2,
            'name': '<span class="course-mod_subsection">Unit A</span>',
            'component': 'mod_subsection',
            'modules': [{'id': 20, 'name': 'Deep', 'modname': 'subsection', 'customdata': '{"sectionid":"3"}'}],
        },
        {
            'id': 3,
            'name': '<span>Deep</span>',
            'component': 'mod_subsection',
            'summary': '<p>Read this first</p>',
            'modules': [_resource(30, 'Notes', 'notes.pdf')],
        },
    ]

    files = _builder().get_files_in_sections(sections, {})

    assert len(files) == 2
    assert {file.section_name for file in files} == {'Module 1_Unit A_Deep'}


def test_subsection_cycle_and_malformed_customdata_do_not_crash():
    sections = [
        {
            'id': 1,
            'name': 'Cycle A',
            'modules': [
                {'id': 10, 'name': 'Broken', 'modname': 'subsection', 'customdata': '{not json'},
                {'id': 11, 'name': 'Null', 'modname': 'subsection', 'customdata': None},
                {'id': 12, 'name': 'B', 'modname': 'subsection', 'customdata': '{"sectionid":"2"}'},
            ],
        },
        {
            'id': 2,
            'name': 'Cycle B',
            'modules': [
                {'id': 20, 'name': 'A', 'modname': 'subsection', 'customdata': '{"sectionid":"1"}'},
                _resource(21, 'File', 'file.pdf'),
            ],
        },
        {
            'id': 3,
            'name': '<span>Orphan</span>',
            'component': 'mod_subsection',
            'modules': [_resource(31, 'Orphan File', 'orphan.pdf')],
        },
    ]

    files = _builder().get_files_in_sections(sections, {})

    by_section = {file.section_id: file.section_name for file in files}
    assert by_section[2] == 'Cycle A_Cycle B'
    assert by_section[3] == 'Orphan'


def test_normal_section_with_non_html_brackets_is_unchanged():
    sections = [
        {
            'id': 1,
            'name': 'Week 3/4 <1\xad2>',
            'modules': [_resource(10, 'Lecture', 'lecture.pdf')],
        },
        {
            'id': 2,
            'name': 'Topic &amp; Subtopic',
            'modules': [_resource(20, 'Exercise', 'exercise.pdf')],
        },
    ]

    files = _builder().get_files_in_sections(sections, {})

    assert [file.section_name for file in files] == ['Week 3/4 <1\xad2>', 'Topic &amp; Subtopic']
