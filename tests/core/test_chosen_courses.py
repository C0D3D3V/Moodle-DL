"""Saving which courses are downloaded keeps the choice for courses that Moodle does not list at the moment."""

import json

import pytest

from tests.conftest import load_configured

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
