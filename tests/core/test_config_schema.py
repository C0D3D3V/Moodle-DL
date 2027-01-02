"""The schema of config.json knows each key that the program uses, and the defaults of the users stay as they are."""

import ast
import json
import logging
import re
from pathlib import Path

import pytest

import moodle_dl
from moodle_dl.config import ConfigHelper, default_options_of_course
from moodle_dl.config_file import ConfigFile, FoundConfig
from moodle_dl.config_kinds import Risk, Switch
from moodle_dl.config_schema import (
    CHANNELS,
    CONFIG,
    COURSE_OPTIONS,
    FORMER_KEYS,
    KEY_OF_AN_OLD_WIZARD,
    RUN_OPTIONS,
    SEEN_BY_TEACHERS,
    keys_of_permissions,
    view_logging_option,
)
from moodle_dl.main import get_parser
from moodle_dl.notifications import get_all_notify_services
from moodle_dl.notifications.notifier import notify_about_error
from moodle_dl.notifications.ntfy.ntfy_shooter import NtfyShooter
from moodle_dl.switched_off import name_keys_of, note_losses, read_note, without_permissions
from moodle_dl.types import VIEW_LOGGING_MODS, VIEW_LOGGING_WARNING
from tests.conftest import load_configured, make_opts, sync
from tests.fake_moodle import resource_module, section

SOURCE = Path(moodle_dl.__file__).parent
OLD_CONFIGS = sorted((Path(__file__).parent.parent / 'fixtures' / 'configs').glob('*.json'))
ACCESSORS = {
    'get_property',
    'get_property_or',
    'get_option',
    'set_property',
    'remove_property',
    '_get_course_ids',
    '_read_course_ids',
    '_is_switched_on',
    '_ask_and_save',
}


@pytest.fixture
def load_config(workdir):
    def load(**settings) -> ConfigHelper:
        (workdir / 'config.json').write_text(json.dumps(settings), encoding='utf-8')
        config = ConfigHelper(make_opts(workdir))
        config.load()
        return config

    return load


def parsed_source():
    for path in SOURCE.rglob('*.py'):
        yield path, ast.parse(path.read_text(encoding='utf-8'))


def test_each_key_in_the_source_is_in_the_schema():
    unknown = [
        f'{path.name}:{node.lineno} {node.args[0].value}'
        for path, tree in parsed_source()
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ACCESSORS
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value not in CONFIG
    ]

    assert unknown == []


@pytest.mark.parametrize(
    ('use', 'noted'),
    [
        (lambda config: config.get_property_or('download_bokks'), ['download_bokks']),
        (lambda config: config.get_properties(('token', 'tokn')), ['tokn']),
        (lambda config: config.get_options_of_course(course_id=5).pop('exluded', None), ['a course: exluded']),
        (lambda config: config.get_notification_config('ntfy').setdefault('sever', ''), ['ntfy: sever']),
        (lambda config: config.set_property('download_bokks', True), ['download_bokks']),
        (lambda config: config.get_options_of_course(5).get('exluded'), ['a course: exluded']),
        (lambda config: config.get_options_of_courses()['5'].get('exluded'), ['a course: exluded']),
        (lambda config: config.update_options_of_course(5, {'exluded': []}), ['a course: exluded']),
        (lambda config: config.get_notification_config('ntfy').get('sever'), ['ntfy: sever']),
        (lambda config: config.update_notification_config('ntfy', {'sever': ''}), ['ntfy: sever']),
        (lambda config: config.get_options_of_course(5).get('excluded_sections'), []),
    ],
)
def test_the_tests_note_each_key_that_the_schema_lacks(load_config, unknown_config_keys, use, noted):
    use(load_config(options_of_courses={'5': {'excluded_sections': [1]}}, ntfy={'topic': 'a topic'}))

    found = list(unknown_config_keys)
    unknown_config_keys.clear()
    assert found == noted


def test_the_watched_accessors_work_as_in_the_program(load_config):
    config = load_config(token='t', options_of_courses={'5': {'excluded_sections': [1]}})

    config.update_options_of_course(course_id=5, changes={'excluded_sections': [2]})

    assert config.get_properties(key for key in ('token',)) == {'token': 't'}
    assert config.get_options_of_course(course_id=5) == {'excluded_sections': [2]}


@pytest.mark.parametrize(
    ('getter', 'argument', 'key'),
    [
        ('get_notification_config', ['ntfy'], 'topic'),
        ('get_paused_notification_config', ['telegram'], 'token'),
        ('get_options_of_courses', [], '5'),
    ],
)
def test_nobody_changes_the_config_by_changing_what_a_getter_gave(load_config, getter, argument, key):
    settings = {
        'ntfy': {'topic': 'a topic'},
        'paused_notifications': {'telegram': {'token': '1:fake'}},
        'options_of_courses': {'5': {'excluded_sections': [1]}},
    }
    config = load_config(**settings)
    # The watch of the tests gives copies itself, so this asks the getter of the program.
    given = getattr(ConfigHelper, getter).__wrapped__(config, *argument)

    if isinstance(given[key], dict):
        given[key].clear()
    del given[key]

    assert config.get_properties(settings) == settings


def test_each_key_of_the_schema_is_used():
    texts = {
        node.value
        for path, tree in parsed_source()
        if path.name != 'config_schema.py'
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    made_from_names = {view_logging_option(mod) for mod in VIEW_LOGGING_MODS} | {option.key for option in RUN_OPTIONS}
    for_editors = {'$schema'}

    keys = {option.key for option in (*CONFIG.options, *COURSE_OPTIONS.options)}
    assert keys - texts == (made_from_names | for_editors) - texts


class RecordingDict(dict):
    def __init__(self, settings, asked_keys):
        super().__init__(settings)
        self.asked_keys = asked_keys

    def __getitem__(self, key):
        self.asked_keys.add(key)
        return super().__getitem__(key)

    def __contains__(self, key):
        self.asked_keys.add(key)
        return super().__contains__(key)

    def get(self, key, default=None):
        self.asked_keys.add(key)
        return super().get(key, default)


def test_a_run_asks_only_for_keys_of_the_schema(workdir, fake_moodle, monkeypatch):
    asked_keys = set()
    read = ConfigFile.read

    def read_and_record(config_file) -> FoundConfig:
        found = read(config_file)
        return FoundConfig(found.content, RecordingDict(found.settings, asked_keys), problems=found.problems)

    monkeypatch.setattr(ConfigFile, 'read', read_and_record)
    switches = {
        option.key: True
        for option in CONFIG.options
        if option.key.startswith('download_') and isinstance(option.kind, Switch)
    }
    config, opts = load_configured(workdir, fake_moodle, **switches)
    url = fake_moodle.add_file('42/mod_resource/content/1/slides01.pdf', b'%PDF-1.4 slides\n')
    fake_moodle.add_course(
        101, 'Linear Algebra', [section(11, 'Week 1', [resource_module(501, 'Slides', url, 'slides01.pdf', 16, 5)])]
    )

    sync(config, opts)
    notify_about_error(get_all_notify_services(config), 'Something failed')

    assert asked_keys - {option.key for option in CONFIG.options} - {*FORMER_KEYS} == set()
    only_with_a_lesson = {'download_all_lesson_pages'}
    assert asked_keys >= {*switches, *CHANNELS, 'max_file_size', 'write_link'} - only_with_a_lesson


def test_the_defaults_of_the_users_stay():
    assert {option.key: option.default for option in CONFIG.options if option.default is not None} == {
        'use_http': False,
        'course_filter_mode': 'blacklist',
        'download_course_ids': [],
        'dont_download_course_ids': [],
        'download_public_course_ids': [],
        'options_of_courses': {},
        'download_descriptions': False,
        'download_links_in_descriptions': False,
        'download_books': False,
        'download_ims_packages': True,
        'download_forums': False,
        'download_databases': False,
        'download_workshops': False,
        'download_calendars': False,
        'download_quizzes': False,
        'download_open_quiz_attempts': False,
        'download_submissions': False,
        'download_lessons': False,
        'download_all_lesson_pages': False,
        'download_lti_and_log_view': False,
        'download_kalvidres_and_log_view': False,
        'download_helixmedia_and_log_view': False,
        'download_linked_files': False,
        'download_domains_whitelist': [],
        'download_domains_blacklist': [],
        'download_also_with_cookie': False,
        'yt_dlp_options': {},
        'video_passwords': {},
        'external_file_downloaders': {},
        'exclude_file_extensions': [],
        'max_file_size': 0,
        'always_skip_files': [],
        'restricted_filenames': False,
        'write_link': True,
        'write_url_link': False,
        'write_webloc_link': False,
        'write_desktop_link': False,
        'max_parallel_api_calls': 10,
        'max_parallel_downloads': 10,
        'max_parallel_yt_dlp': 5,
        'download_chunk_size': 102400,
        'allow_insecure_ssl': False,
        'use_all_ciphers': False,
        'skip_cert_verify': False,
        'verbose': False,
        'send_token_unencrypted_to': [],
        'language': 'system',
        'complete_lists_in_notifications': False,
        'complete_texts_in_notifications': False,
        'paused_notifications': {},
    }
    assert {name: channel.default_of('send_error_msg') for name, channel in CHANNELS.items()} == {
        'telegram': True,
        'discord': False,
        'mail': True,
        'ntfy': False,
        'xmpp': True,
    }
    assert default_options_of_course('Databases') == {
        'original_name': 'Databases',
        'overwrite_name_with': None,
        'create_directory_structure': True,
        'excluded_sections': [],
    }


def test_each_default_is_a_value_that_its_option_accepts():
    channels = [option for channel in CHANNELS.values() for option in channel.options]

    for option in (*CONFIG.options, *COURSE_OPTIONS.options, *channels):
        assert option.default is None or option.kind.accepts(option.default), option.key


@pytest.mark.parametrize(
    ('settings', 'getter', 'value'),
    [
        ({'download_forums': 'false'}, 'get_download_forums', False),
        ({'download_forums': None}, 'get_download_forums', False),
        ({'download_open_quiz_attempts': 'true'}, 'get_download_open_quiz_attempts', False),
        ({'download_all_lesson_pages': 1}, 'get_download_all_lesson_pages', False),
        ({'download_lti_and_log_view': 'true'}, 'get_view_logging_mods', []),
        ({'max_file_size': '10'}, 'get_max_file_size', 10),
        ({'max_file_size': 10.0}, 'get_max_file_size', 10),
        ({'max_file_size': None}, 'get_max_file_size', 0),
        ({'course_filter_mode': ' Whitelist '}, 'get_course_filter_mode', 'whitelist'),
        ({'course_filter_mode': 'both'}, 'get_course_filter_mode', 'blacklist'),
        ({'course_filter_mode': None}, 'get_course_filter_mode', 'blacklist'),
        ({'download_public_course_ids': ['12', 7]}, 'get_download_public_course_ids', [12, 7]),
        ({'download_public_course_ids': None}, 'get_download_public_course_ids', []),
        ({'download_domains_blacklist': 'files.invalid'}, 'get_download_domains_blacklist', ['files.invalid']),
        (
            {'download_domains_blacklist': 'a.invalid, b.invalid'},
            'get_download_domains_blacklist',
            ['a.invalid', 'b.invalid'],
        ),
        ({'send_token_unencrypted_to': 'files.invalid'}, 'get_servers_allowed_without_encryption', []),
        ({'exclude_file_extensions': '.PNG, jpg'}, 'get_exclude_file_extensions', ['png', 'jpg']),
        ({'yt_dlp_options': None}, 'get_yt_dlp_options', {}),
        ({'video_passwords': []}, 'get_video_passwords', {}),
        ({'video_passwords': {'a': 5, 'b': {}}}, 'get_video_passwords', {'a': '5', 'b': []}),
        ({'options_of_courses': []}, 'get_options_of_courses', {}),
        ({'complete_lists_in_notifications': 'true'}, 'has_complete_lists_in_notifications', True),
        ({'download_submissions': 1}, 'get_download_submissions', False),
        ({'download_lessons': 'true'}, 'get_download_lessons', False),
        ({'language': 'de-AT'}, 'get_language_choice', 'de'),
        ({'language': None}, 'get_language_choice', 'en'),
    ],
)
def test_what_a_getter_makes_of_an_odd_value(load_config, settings, getter, value):
    found = getattr(load_config(**settings), getter)()

    assert repr(found) == repr(value)


def test_a_wrong_mode_of_the_course_list_names_the_allowed_ones(load_config, caplog):
    load_config(course_filter_mode='both').get_course_filter_mode()

    assert 'course_filter_mode in config.json must be "whitelist" or "blacklist"' in caplog.text


def test_each_option_says_since_when_it_exists():
    for option in (*CONFIG.options, *COURSE_OPTIONS.options):
        assert re.fullmatch(r'\d+(\.\d+)+', option.since), option.key


def test_each_run_option_has_its_flag():
    flags = {flag for action in get_parser()._actions for flag in action.option_strings}

    assert {f'--{option.key.replace("_", "-")}' for option in RUN_OPTIONS} <= flags


def test_each_option_that_teachers_can_notice_needs_a_permission():
    for option in SEEN_BY_TEACHERS.options:
        assert option.needs_permission is Risk.SEEN_BY_TEACHERS, option.key


def test_an_option_of_a_course_has_the_marks_of_the_one_for_all_courses():
    for option in COURSE_OPTIONS.options:
        if option.key in CONFIG:
            for_all = CONFIG[option.key]
            assert option.needs_permission is for_all.needs_permission, option.key
            assert option.only_with == for_all.only_with, option.key


WARNINGS = {
    Risk.SEEN_BY_TEACHERS: (VIEW_LOGGING_WARNING, 'Teachers then also see views'),
    Risk.HANDED_IN: ('Moodle can hand it in',),
    Risk.WEAKER_CHECK: ('Dangerous', 'less safe', 'insecure'),
    Risk.TOKEN_READABLE: ('Dangerous',),
}


def test_an_option_has_a_warning_exactly_if_it_needs_a_permission():
    for option in (*CONFIG.options, *COURSE_OPTIONS.options):
        warnings = WARNINGS.get(option.needs_permission, sum(WARNINGS.values(), ()))
        has_warning = any(warning in option.text for warning in warnings)
        assert has_warning is (option.needs_permission is not None), option.key


def test_every_permission_is_off_by_default():
    for option in (*CONFIG.options, *COURSE_OPTIONS.options):
        assert option.needs_permission is None or not option.default, option.key


def test_an_option_that_needs_another_one_says_so():
    for option in (*CONFIG.options, *COURSE_OPTIONS.options):
        if option.only_with:
            assert option.only_with in CONFIG
            assert f'Only has an effect if `{option.only_with}` is `true`' in option.text


@pytest.mark.parametrize('key', keys_of_permissions(COURSE_OPTIONS))
def test_a_permission_for_one_course_is_withdrawn_after_a_damage(key):
    only_with = COURSE_OPTIONS[key].only_with
    others = {only_with: True} if only_with else {}
    settings = {**others, 'options_of_courses': {'5': {key: True, 'excluded_sections': [1]}}}

    kept = without_permissions(settings)

    assert kept.pop(only_with, True)
    assert kept == {'options_of_courses': {'5': {'excluded_sections': [1]}}}
    assert name_keys_of(read_note(note_losses({}, settings, copy=''))) == [f'{key} of the course 5']


def test_the_default_server_of_ntfy_stays():
    assert NtfyShooter('a topic').server == NtfyShooter('a topic', '').server == 'https://ntfy.sh/'


@pytest.mark.parametrize('path', OLD_CONFIGS, ids=lambda path: path.stem)
def test_an_old_config_loses_nothing(path, workdir):
    content = path.read_bytes()
    (workdir / 'config.json').write_bytes(content)
    config = ConfigHelper(make_opts(workdir))

    config.load()

    assert (workdir / 'config.json').read_bytes() == content
    config.set_property('download_books', True)
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved == {**json.loads(content), 'download_books': True}


@pytest.mark.parametrize('path', OLD_CONFIGS, ids=lambda path: path.stem)
def test_the_schema_fits_to_old_configs(path):
    settings = json.loads(path.read_text(encoding='utf-8'))

    assert CONFIG.find_problems(settings) == []
    assert set(CONFIG.find_unknown_keys(settings)) <= {*FORMER_KEYS, KEY_OF_AN_OLD_WIZARD, 'key_of_another_program'}


def test_the_log_names_former_options_once_and_without_their_value(load_config, caplog):
    with caplog.at_level(logging.DEBUG):
        config = load_config(
            videopasswords={'cloud.example.org': 'my secret'},
            youtube_dl_options={'noplaylist': True},
            filename_character_map={},
            do_not_ask_to_save_userid_and_version=True,
        )
        config.load()

    assert [(record.levelname, record.message) for record in caplog.records] == [
        ('WARNING', 'videopasswords in config.json has no effect any more. Its name is video_passwords now.'),
        ('WARNING', 'youtube_dl_options in config.json has no effect any more. Its name is yt_dlp_options now.'),
        ('WARNING', 'filename_character_map in config.json has no effect any more.'),
    ]


def test_former_options_have_a_new_name_that_exists():
    assert not any(key in CONFIG for key in FORMER_KEYS)
    assert all(name is None or name in CONFIG for name in FORMER_KEYS.values())
