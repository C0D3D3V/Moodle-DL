"""The page of a quiz attempt has all pictures and feedback that the student may see, and opens offline."""

import asyncio
import copy
import html
import json
import re
from urllib.parse import unquote

import pytest

from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.mods import quiz
from moodle_dl.moodle.offline_page import OfflineHtml, PageSite, build_page
from moodle_dl.moodle.quiz_review import build_question, describe_parts, find_shown_parts, has_all_parts
from moodle_dl.types import MoodleURL, hash_text
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section
from tests.fake_quiz import REVIEW, add_quiz, answered_question, attempt
from tests.run_time import UNFINISHED_MARKUP, check_that_work_grows_with_length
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
    assert '<span class="placed" style="left: 53px; top: 17px">mountain<br>belt</span>' in page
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
        patch.setattr(quiz, 'describe_parts', lambda _parts: '')
        patch.setattr(quiz, 'list_files', lambda *_args: [])
        patch.setattr(
            quiz, 'build_attempt_page', lambda _title, questions, _feedback: f'<p>old</p>{questions[0].content.html}'
        )
        sync(*configured)
    assert site.downloads == []
    calls_of_older_version = site.take_names_of_calls()

    changes, _ = sync(*configured)

    assert site.take_names_of_calls() == calls_of_older_version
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


def without(review, *parts):
    "As Moodle answers if the teacher hides them: names of fields, classes, or `overallfeedback`"
    review = copy.deepcopy(review)
    if 'overallfeedback' in parts:
        review['additionaldata'] = []
    for question in review['questions']:
        for part in parts:
            question.pop(part, None)
            question['html'] = re.sub(rf'<div class="{part}\\b.*?</div>', '', question['html'], flags=re.DOTALL)
    return review


HIDDEN_UNTIL_THE_END = ('specificfeedback', 'generalfeedback', 'rightanswer', 'overallfeedback')


def kinds_of(changes):
    return {
        (file.content_type, 'modified' if file.modified else 'deleted' if file.deleted else 'new')
        for file in changed_files(changes)
    }


def test_page_is_replaced_when_the_teacher_shows_more(workdir, site, configured):
    "For example after the quiz closed. The time of the attempt stays."
    complete = site.ws[REVIEW]
    site.ws[REVIEW] = without(complete, *HIDDEN_UNTIL_THE_END)
    sync(*configured)
    assert 'Read chapter 1 again.' not in visible_text(page_of(workdir))
    site.ws[REVIEW] = complete

    changes, _ = sync(*configured)
    changes_afterwards, _ = sync(*configured)

    assert kinds_of(changes) == {('html', 'modified'), ('quiz_file', 'new')}
    assert 'Read chapter 1 again.' in visible_text(page_of(workdir))
    assert_shows_everything_offline(page_of(workdir))
    assert changed_files(changes_afterwards) == []


def test_complete_page_and_its_pictures_stay_when_the_teacher_shows_less(workdir, site, configured):
    complete = site.ws[REVIEW]
    sync(*configured)
    page = page_of(workdir).read_bytes()
    site.ws[REVIEW] = without(complete, *HIDDEN_UNTIL_THE_END, 'state', 'mark')

    changes, _ = sync(*configured)
    site.ws[REVIEW] = complete
    changes_after_opening_again, _ = sync(*configured)

    assert changed_files(changes) == changed_files(changes_after_opening_again) == []
    assert page_of(workdir).read_bytes() == page
    assert list(workdir.rglob('*_old*')) == []


def test_page_that_shows_other_parts_is_replaced_and_the_old_one_is_kept(workdir, site, configured):
    complete = site.ws[REVIEW]
    site.ws[REVIEW] = without(complete, 'overallfeedback')
    sync(*configured)
    site.ws[REVIEW] = without(complete, 'generalfeedback')

    changes, _ = sync(*configured)

    assert ('html', 'modified') in kinds_of(changes)
    assert len(list(workdir.rglob('*_old*.html'))) == 1


def test_right_answers_of_gaps_that_open_later_arrive(workdir, site, configured):
    complete = site.ws[REVIEW]
    [gaps] = [question for question in complete['questions'] if 'feedbacktrigger' in question['html']]
    complete['questions'] = [{**gaps, 'html': gaps['html'].replace('class="rightanswer"', '')}]
    hidden = copy.deepcopy(complete)
    hidden['questions'][0]['html'] = re.sub(r'&lt;br /&gt;The correct answer is: [\w-]+', '', gaps['html'])
    site.ws[REVIEW] = hidden
    sync(*configured)
    assert 'The correct answer is: Owl' not in visible_text(page_of(workdir))
    site.ws[REVIEW] = complete

    sync(*configured)

    assert 'The correct answer is: Owl' in visible_text(page_of(workdir))


def parts_with_feedback_of_gap(*lines):
    content = html.escape('<br />'.join(lines))
    text = f'<a class="feedbacktrigger" data-content="{content}">i</a>'
    return find_shown_parts({'questions': [{'html': text}]})


def test_right_answer_counts_also_after_a_feedback_with_many_lines():
    feedback = ['Incorrect', 'Think of:', *(f'- hint {number}' for number in range(20)), 'Mark 0.00 out of 1.00']
    saved_hash = hash_text(describe_parts(parts_with_feedback_of_gap(*feedback)))

    assert has_all_parts(saved_hash, parts_with_feedback_of_gap(*feedback))
    assert not has_all_parts(saved_hash, parts_with_feedback_of_gap(*feedback, 'The correct answer is: Owl'))


def test_saved_pages_are_known_by_the_hash_that_archives_have():
    """
    The hash is a format of the archive. If this fails, the order or the name of a part has changed, and nothing tells
    any more what the pages of all users show.
    """
    saved_hash = '0ca29918f7aa6295a1fa13a30053bfecf3ef533e'

    assert has_all_parts(saved_hash, frozenset({'state', 'mark', 'rightanswer', 'gap 1', 'gap 2'}))
    assert not has_all_parts(saved_hash, frozenset({'state', 'overallfeedback'}))


def test_page_of_a_newer_version_counts_as_complete():
    assert has_all_parts(hash_text('unknown'), frozenset({'state'}))


def test_question_with_another_number_keeps_its_pictures(site, configured):
    sync(*configured)
    site.downloads.clear()
    for question in site.ws[REVIEW]['questions']:
        question['questionnumber'] = f'A{question.get("questionnumber")}'

    changes, _ = sync(*configured)
    changes_afterwards, _ = sync(*configured)

    pictures = [file for file in changed_files(changes) if file.content_type == 'quiz_file']
    assert pictures
    assert all(file.moved for file in pictures)
    assert (site.downloads, changed_files(changes_afterwards)) == ([], [])


def test_pictures_with_the_same_name_follow_the_numbers_of_their_questions(workdir, site, configured):
    "Each new path had the picture of another question before."
    template = site.ws[REVIEW]['questions'][0]
    site.ws[REVIEW]['additionaldata'] = []
    folder = '5/question/questiontext/9'

    def show_questions(first_number):
        site.ws[REVIEW]['questions'] = [
            {
                **template,
                'slot': slot,
                'questionnumber': str(first_number + slot),
                'responsefileareas': [],
                'html': f'<div class="que"><img src="{site.base_url}pluginfile.php/{folder}/{slot}/1/a.png"></div>',
            }
            for slot in range(3)
        ]

    for slot in range(3):
        site.add_file(f'{folder}/{slot}/1/a.png', f'picture {slot}'.encode(), 'image/png')
    show_questions(first_number=1)
    sync(*configured)
    site.downloads.clear()
    show_questions(first_number=2)

    changes, _ = sync(*configured)
    changes_afterwards, _ = sync(*configured)

    pictures = [file for file in changed_files(changes) if file.content_type == 'quiz_file']
    assert [(file.moved, file.deleted) for file in pictures] == [(True, False)] * 3
    assert (site.downloads, changed_files(changes_afterwards)) == ([], [])
    page = page_of(workdir)
    addresses = re.findall(r'<img src="([^"]*)"', page.read_text(encoding='utf-8'))
    assert [(page.parent / unquote(address)).read_bytes() for address in addresses] == [
        b'picture 0',
        b'picture 1',
        b'picture 2',
    ]


def test_page_of_an_older_version_stays_until_the_attempt_changes(workdir, site, configured, monkeypatch):
    "Nobody knows what it shows."
    complete = site.ws[REVIEW]
    site.ws[REVIEW] = without(complete, *HIDDEN_UNTIL_THE_END)
    with monkeypatch.context() as patch:
        patch.setattr(quiz, 'describe_parts', lambda _parts: '')
        sync(*configured)
    site.ws[REVIEW] = complete

    changes, _ = sync(*configured)
    site.ws['mod_quiz_get_user_attempts']['attempts'][0]['timemodified'] += 60
    changes_of_attempt, _ = sync(*configured)

    assert kinds_of(changes) == {('quiz_file', 'new')}
    assert kinds_of(changes_of_attempt) == {('html', 'modified')}


def test_page_of_an_older_version_moves_with_its_section(site, configured, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(quiz, 'describe_parts', lambda _parts: '')
        sync(*configured)
    site.course_contents[101][0]['name'] = 'Week 2'

    changes, _ = sync(*configured)

    assert [(file.moved, file.deleted) for file in changed_files(changes) if file.content_type == 'html'] == [
        (True, False)
    ]


def test_files_that_the_student_took_back_count_as_deleted(workdir, site, configured):
    site.ws[REVIEW]['questions'].append(answered_question(site, 4, 'proof.pdf', slot=20))
    sync(*configured)
    site.ws[REVIEW]['questions'][-1]['responsefileareas'] = []

    changes, _ = sync(*configured)

    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('proof.pdf', True)]


def test_pages_are_built_beside_the_requests(configured, monkeypatch):
    "A long review would stop all other downloads meanwhile."
    is_in_event_loop = []

    def build(question, site):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            is_in_event_loop.append(False)
        else:
            is_in_event_loop.append(True)
        return build_question(question, site)

    monkeypatch.setattr(quiz, 'build_question', build)

    sync(*configured)

    assert is_in_event_loop
    assert not any(is_in_event_loop)


@pytest.mark.parametrize('part', ['5', *map(html.escape, UNFINISHED_MARKUP)])
def test_time_grows_with_the_length_of_an_answer(part):
    def build(length):
        value = part * (length // len(part))
        answer = f'<input class="choices choice1" name="c" value="{value}"><div class="dropzones"></div>'
        build_question({'html': answer}, MOODLE)

    check_that_work_grows_with_length(build)


@pytest.mark.parametrize('part', UNFINISHED_MARKUP)
def test_time_grows_with_the_length_of_an_unfinished_question(part):
    question = '<input class="choices choice1" name="c" value="1"><a class="feedbacktrigger" data-content="x">i</a>'

    check_that_work_grows_with_length(
        lambda length: build_question({'html': question + part * (length // len(part))}, MOODLE)
    )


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
