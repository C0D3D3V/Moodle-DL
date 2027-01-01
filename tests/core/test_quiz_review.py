"""The page of a quiz attempt has all pictures and feedback that the student may see, and opens offline."""

import html
import json
import re

import pytest

from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.mods import quiz
from moodle_dl.moodle.offline_page import OfflineHtml, PageSite, build_page
from moodle_dl.moodle.quiz_review import build_question
from moodle_dl.types import MoodleURL
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section
from tests.fake_quiz import REVIEW, add_quiz, attempt
from tests.saved_pages import assert_shows_everything_offline, load_recorded

MOODLE_URL = MoodleURL(use_http=False, domain='moodle.invalid', path='/')
MOODLE = PageSite(MOODLE_URL, FormerAddresses(MOODLE_URL))


@pytest.fixture
def site(fake_moodle):
    fake_moodle.add_course(101, 'Algebra', [section(11, 'Week 1', [{'id': 602, 'name': 'Quiz', 'modname': 'quiz'}])])
    add_quiz(fake_moodle, attempt(4, 'finished'))
    fake_moodle.ws[REVIEW] = load_recorded('quiz_with_feedback', fake_moodle)
    return fake_moodle


@pytest.fixture
def configured(workdir, site):
    return load_configured(workdir, site, download_quizzes=True)


def page_of(workdir):
    return workdir / 'Algebra' / 'Week 1' / 'Quiz' / 'Quiz (attempt 4 finished).html'


def visible_text(path):
    return ' '.join(re.sub(r'<style>.*?</style>|<[^>]*>', ' ', path.read_text(encoding='utf-8'), flags=re.S).split())


def test_all_pictures_and_all_feedback_are_there_offline(workdir, site, configured):
    _, failed = sync(*configured)

    assert failed == []
    assert_shows_everything_offline(page_of(workdir))
    text = visible_text(page_of(workdir))
    for feedback in ('Feedback B.', 'Combined feedback, wrong.', 'General feedback.', 'Read chapter 1 again.'):
        assert feedback in text
    assert 'SESSKEY' not in page_of(workdir).read_text(encoding='utf-8')
    pictures_of_first_question = (page_of(workdir).parent / 'attempt 4' / 'question 1').iterdir()
    assert len({path.read_bytes() for path in pictures_of_first_question}) == 7


def test_feedback_to_a_gap_is_shown_without_a_script(workdir, configured):
    sync(*configured)

    assert 'Wrong, silly!' in visible_text(page_of(workdir))


def test_dragged_words_pictures_and_markers_are_at_their_place(workdir, configured):
    sync(*configured)

    page = page_of(workdir).read_text(encoding='utf-8')
    assert 'The quick brown dog jumped over the lazy dog.' in re.sub(r'\s+', ' ', re.sub(r'<[^>]*>', '', page))
    assert '<span class="placed" style="left: 53px; top: 17px">mountain<br/>belt</span>' in page
    assert '<span class="placed-marker" style="left: 322px; top: 213px">OU</span>' in page
    assert page.count('class="placed-marker"') == 3


def test_second_sync_downloads_nothing(site, configured):
    sync(*configured)
    site.downloads.clear()

    changes, failed = sync(*configured)

    assert (changed_files(changes), failed, site.downloads) == ([], [], [])


def test_hidden_feedback_and_the_hidden_grade_are_not_shown(workdir, site, configured):
    "Moodle sends the grade also if the teacher hides the marks."
    review = load_recorded('quiz_without_feedback', site)
    assert review['grade'] > 0
    site.ws[REVIEW] = {**review, 'grade': 7.654321}

    sync(*configured)

    page = page_of(workdir).read_text(encoding='utf-8')
    assert '7.65' not in page
    assert 'Feedback' not in visible_text(page_of(workdir))
    assert 'Question with a picture.' in page


def test_archive_of_an_older_version_gets_only_the_pictures(workdir, site, configured, monkeypatch):
    site.ws[REVIEW]['questions'] = site.ws[REVIEW]['questions'][:1]
    with monkeypatch.context() as patch:
        patch.setattr(quiz, 'list_files', lambda *_args: [])
        patch.setattr(
            quiz, 'build_attempt_page', lambda _title, questions, _feedback: f'<p>old</p>{questions[0].content.html}'
        )
        sync(*configured)
    assert site.downloads == []

    changes, _ = sync(*configured)

    assert {(file.content_type, file.modified, file.deleted) for file in changed_files(changes)} == {
        ('quiz_file', False, False)
    }
    assert list(workdir.rglob('*_old*')) == []
    assert page_of(workdir).read_text(encoding='utf-8').startswith('<p>old</p>')
    assert_shows_everything_offline(page_of(workdir))


def test_pictures_stay_while_moodle_refuses_the_review(workdir, site, configured):
    sync(*configured)
    site.ws[REVIEW] = moodle_error('attempterror', 'Not now')

    changes, _ = sync(*configured)

    assert changed_files(changes) == []


@pytest.mark.parametrize(
    'text',
    [
        '<input class="placeinput place1 group1" name="a" value="1">',
        '<input class="placeinput" value="1"><div class="draghome choice1"><div>',
        '</div></p><span class="drop place1">',
        '<script>init("question-1-1", true, {"1": [}</script><input class="placeinput place1" name="a" value="x">',
        '<script>init("question-1-1", true, {"1": {"xy": ["1", "2; x"], "fieldname": 3}})</script>'
        '<i class="choices choice1" name="c" value="1,2;;,3"></i><div class="dropzones"></div>',
        '<a class="feedbacktrigger" data-content="<b>x">',
        '<input class="placeinput place1" name="a" value="x"><div class="dropzones" data-place-info="[1]"></div>',
    ],
)
def test_odd_questions_are_saved_as_they_are(text):
    assert isinstance(build_question({'html': text}, MOODLE).content, OfflineHtml)


def test_moodle_5_names_the_places_in_an_attribute():
    "As recorded from Moodle 5.3.2"
    places = html.escape(json.dumps({'1': {'no': '1', 'xy': ['53', '17'], 'fieldname': 'q4:8_p1'}}))
    text = (
        f'<div class="droparea"><div class="dropzones" data-place-info="{places}"></div></div>'
        '<div class="group1 draghome choice7">mountain</div>'
        '<input type="hidden" name="q4:8_p1" value="7" class="placeinput place1 group1" />'
        '<a class="feedbacktrigger" data-bs-content="&lt;b&gt;Wrong, silly!&lt;/b&gt;" href="#">x</a>'
    )

    content = build_question({'html': text}, MOODLE).content.html

    assert '<span class="placed" style="left: 53px; top: 17px">mountain</span>' in content
    assert '<b>Wrong, silly!</b>' in content


def test_place_without_a_known_position_is_named_below_the_picture():
    "Older versions of Moodle give the positions in another way."
    text = (
        '<div class="droparea"><div class="dropzones"></div></div><div class="draghome choice2 group1">island</div>'
        '<input type="hidden" class="placeinput place3 group1" name="p3" value="2">'
    )

    assert '<div>3: island</div>' in build_page('', build_question({'html': text}, MOODLE).content.html)
