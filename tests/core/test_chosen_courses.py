"""Saving which courses are downloaded keeps the choice for courses that Moodle does not list at the moment."""

import json

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.failures import ExpiredLoginError
from tests.conftest import load_configured, run_cli, sync, write_config
from tests.fake_moodle import add_course_with_two_files, moodle_error, resource_module, section

HIDDEN = 999


@pytest.fixture
def save(workdir, fake_moodle):
    "Saves the choice of 101 from the offered courses 101 and 102. Gives what stands in the file about courses."

    def save_with(mode: str, **options) -> dict:
        config, _ = load_configured(workdir, fake_moodle, **options)
        config.save_chosen_courses([101, 102], [101], mode)
        saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
        return {key: value for key, value in saved.items() if 'course' in key}

    return save_with


@pytest.mark.parametrize('old_ids', [[HIDDEN, 101], [HIDDEN, 102], [HIDDEN]])
@pytest.mark.parametrize(
    ('mode', 'key', 'listed'),
    [('whitelist', 'download_course_ids', 101), ('blacklist', 'dont_download_course_ids', 102)],
)
def test_a_course_that_was_not_offered_stays_in_the_list(save, mode, key, listed, old_ids):
    saved = save(mode, course_filter_mode=mode, **{key: old_ids})

    assert saved == {'course_filter_mode': mode, key: [HIDDEN, listed]}


@pytest.mark.parametrize(
    ('mode', 'old_mode', 'key', 'listed'),
    [
        ('whitelist', 'blacklist', 'download_course_ids', 101),
        ('blacklist', 'whitelist', 'dont_download_course_ids', 102),
    ],
)
def test_a_change_of_the_mode_does_not_turn_the_old_choice_around(save, mode, old_mode, key, listed):
    both_lists = {'download_course_ids': [HIDDEN], 'dont_download_course_ids': [HIDDEN]}

    saved = save(mode, course_filter_mode=old_mode, **both_lists)

    assert saved == {'course_filter_mode': mode, key: [listed]}


def test_without_a_saved_mode_the_list_of_left_out_courses_counts(configured):
    config, _ = configured
    config.remove_property('course_filter_mode')
    config.set_property('dont_download_course_ids', [HIDDEN])

    config.save_chosen_courses([101], [101], 'blacklist')

    assert config.get_dont_download_course_ids() == [HIDDEN]


@pytest.mark.parametrize(
    ('chosen_ids', 'mode', 'name'), [([101], 'both', 'course_filter_mode'), ([5], 'whitelist', 'chosen_ids')]
)
def test_a_wrong_choice_is_refused_and_changes_nothing(configured, workdir, chosen_ids, mode, name):
    before = (workdir / 'config.json').read_bytes()

    with pytest.raises(ValueError, match=name):
        configured[0].save_chosen_courses([101], chosen_ids, mode)

    assert (workdir / 'config.json').read_bytes() == before


UNREADABLE = ['999', 999, {'999': True}, [999, None], [[999]], [True], ['Analysis']]


@pytest.mark.parametrize('unreadable', UNREADABLE, ids=str)
@pytest.mark.parametrize(
    ('mode', 'key', 'listed'),
    [('whitelist', 'download_course_ids', 101), ('blacklist', 'dont_download_course_ids', 102)],
)
def test_an_unreadable_list_is_named_and_replaced(save, caplog, mode, key, listed, unreadable):
    saved = save(mode, course_filter_mode=mode, **{key: unreadable})

    assert saved == {'course_filter_mode': mode, key: [listed]}
    assert caplog.text.count(f'{key} in config.json must be a list of course ids.') == 1


@pytest.mark.parametrize('unknown_mode', [None, 'Blacklist', 7, ['whitelist']], ids=str)
def test_a_new_choice_replaces_an_unknown_mode_and_keeps_the_courses_that_were_left_out(save, unknown_mode):
    saved = save('blacklist', course_filter_mode=unknown_mode, dont_download_course_ids=[HIDDEN, 102])

    assert saved == {'course_filter_mode': 'blacklist', 'dont_download_course_ids': [HIDDEN, 102]}


def test_an_unknown_mode_is_reported_once_and_refused_as_a_new_one(workdir, fake_moodle, caplog):
    config, _ = load_configured(workdir, fake_moodle, course_filter_mode='Blacklist')

    assert [config.get_course_filter_mode(), config.get_course_filter_mode()] == ['blacklist', 'blacklist']
    assert caplog.text.count('course_filter_mode in config.json must be') == 1
    with pytest.raises(ValueError, match='course_filter_mode'):
        config.get_course_ids_not_offered([101], 'Blacklist')


@pytest.mark.parametrize(
    ('mode', 'key'), [('whitelist', 'download_course_ids'), ('blacklist', 'dont_download_course_ids')]
)
@pytest.mark.parametrize('unreadable', [202, [202, None]], ids=str)
def test_a_run_with_an_unreadable_list_ends_before_any_request(workdir, fake_moodle, messenger, mode, key, unreadable):
    options = {'course_filter_mode': mode, key: unreadable}

    assert_run_ends_before_any_request(
        workdir, fake_moodle, messenger, options, f'{key} in config.json must be a list of course ids'
    )


@pytest.mark.parametrize('unknown_mode', ['Whitelist', '', 7, ['whitelist']], ids=str)
def test_a_run_with_an_unknown_mode_ends_before_any_request(workdir, fake_moodle, messenger, unknown_mode):
    options = {'course_filter_mode': unknown_mode, 'download_course_ids': [101]}

    assert_run_ends_before_any_request(
        workdir, fake_moodle, messenger, options, 'course_filter_mode in config.json must be "whitelist" or "blacklist"'
    )


def assert_run_ends_before_any_request(workdir, fake_moodle, messenger, options, problem):
    add_course_with_two_files(fake_moodle, b'notes')
    telegram = {'token': '1:fake', 'chat_id': '42', 'send_error_msg': True}
    write_config(workdir, fake_moodle, telegram=telegram, language='en', **options)

    result = run_cli('--path', str(workdir), prepare=messenger.redirect_telegram)

    shown = result.stdout + result.stderr
    assert result.returncode == 1
    assert f'Exception: {problem}' in shown
    assert 'It is ignored' not in shown
    assert '"blacklist" is used' not in shown
    assert 'choose your courses again' in shown
    assert fake_moodle.requests == []
    [(_path, body)] = messenger.received
    assert problem.split()[0] in body['text']


@pytest.mark.parametrize('mode', [None, 'missing'])
def test_a_run_without_a_mode_leaves_out_the_courses_of_the_blacklist(workdir, fake_moodle, mode):
    add_course_with_two_files(fake_moodle, b'notes')
    config, opts = load_configured(workdir, fake_moodle, course_filter_mode=None, dont_download_course_ids=[202])
    if mode == 'missing':
        config.remove_property('course_filter_mode')

    config.check_choice_of_courses()
    sync(config, opts)

    assert not (workdir / 'Analysis').exists()


def test_ids_can_be_written_as_text(workdir, fake_moodle):
    add_course_with_two_files(fake_moodle, b'notes')
    config, opts = load_configured(workdir, fake_moodle, dont_download_course_ids=['202'])

    config.check_choice_of_courses()
    sync(config, opts)

    assert not (workdir / 'Analysis').exists()


@pytest.mark.parametrize(
    'options',
    [
        {'download_public_course_ids': 999},
        {'download_public_course_ids': [None]},
        {'download_course_ids': 999},
    ],
    ids=str,
)
def test_a_run_ignores_an_unreadable_list_that_leaves_out_no_course(workdir, fake_moodle, caplog, options):
    add_course_with_two_files(fake_moodle, b'notes')
    config, opts = load_configured(workdir, fake_moodle, **options)

    config.check_choice_of_courses()
    sync(config, opts)

    assert (workdir / 'Analysis' / 'Week 1' / 'done.pdf').is_file()
    assert f'{next(iter(options))} in config.json must be a list of course ids.' in caplog.text


@pytest.mark.parametrize(
    'answer',
    [None, {'courses': None}, moodle_error('broken', 'It broke'), moodle_error('accessexception', 'No')],
    ids=str,
)
def test_public_courses_that_can_not_be_listed_cost_only_themselves(workdir, fake_moodle, caplog, answer):
    add_course_with_two_files(fake_moodle, b'notes')
    public_file = resource_module(
        700, 'Rules', fake_moodle.add_file('7/mod_resource/content/1/rules.pdf', b'rules'), 'rules.pdf', 5, 1
    )
    fake_moodle.course_contents[103] = [section(31, 'Week 1', [public_file])]
    listed = {'courses': [{'id': 103, 'fullname': 'Public', 'visible': 1}]}
    fake_moodle.ws['core_course_get_courses_by_field'] = listed
    config, opts = load_configured(workdir, fake_moodle, download_public_course_ids=[103])
    sync(config, opts)
    new_url = fake_moodle.add_file('8/mod_resource/content/1/new.pdf', b'new')
    fake_moodle.course_contents[202][0]['modules'].append(resource_module(701, 'new.pdf', new_url, 'new.pdf', 3, 1))
    fake_moodle.ws['core_course_get_courses_by_field'] = answer

    changes, _ = sync(config, opts)

    assert [course.id for course in changes] == [202]
    assert (workdir / 'Analysis' / 'Week 1' / 'new.pdf').is_file()
    assert 'The public courses are left out of this run' in caplog.text
    assert 'no longer available' not in caplog.text
    assert (workdir / 'Public' / 'Week 1' / 'rules.pdf').read_bytes() == b'rules'
    stored = {course.id: course.files for course in StateRecorder(config, opts).get_stored_files()}
    assert [file.content_filename for file in stored[103]] == ['rules.pdf']

    fake_moodle.ws['core_course_get_courses_by_field'] = listed
    changes, _ = sync(config, opts)
    assert changes == []


def test_an_expired_login_at_the_public_courses_ends_the_run(workdir, fake_moodle, caplog):
    config, opts = load_configured(workdir, fake_moodle, download_public_course_ids=[103])
    fake_moodle.expires_before = 'core_course_get_courses_by_field'

    with pytest.raises(ExpiredLoginError):
        sync(config, opts)

    assert 'left out of this run' not in caplog.text
    assert 'mod_' not in ''.join(fake_moodle.requests)
