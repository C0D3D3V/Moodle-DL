<?php
// Quiz attempts and lessons with pictures and feedback in every place where a teacher can put them.

defined('MOODLE_INTERNAL') || die();

// The examples of the question types need these two classes, whose own file needs PHPUnit.
abstract class question_test_helper {
}

class test_question_maker {
    public static function set_standard_combined_feedback_form_data(stdClass $form): void {
        $form->correctfeedback = editor_field('<p>All right.</p>');
        $form->partiallycorrectfeedback = editor_field('<p>Partly right.</p>');
        $form->incorrectfeedback = editor_field('<p>Wrong.</p>');
        $form->shownumcorrect = 1;
    }

    public static function get_question_form_data(string $type, string $example): array {
        global $CFG;
        require_once($CFG->dirroot . "/question/type/{$type}/tests/helper.php");
        $class = "qtype_{$type}_test_helper";
        return (array) (new $class())->{"get_{$type}_question_form_data_{$example}"}();
    }
}

class showcase_reviews {
    public function __construct(
        private testing_data_generator $generator,
        private stdClass $course,
        private stdClass $people,
    ) {
    }

    public function create(int $section): void {
        global $CFG;
        require_once($CFG->dirroot . '/mod/quiz/classes/external.php');
        require_once($CFG->dirroot . '/mod/lesson/locallib.php');
        require_once($CFG->dirroot . '/mod/lesson/classes/external.php');
        $this->create_quiz($section, 'Quiz: review with pictures', []);
        $this->create_quiz($section, 'Quiz: review without feedback', array_fill_keys(
            ['correctness', 'marks', 'specificfeedback', 'generalfeedback', 'rightanswer', 'overallfeedback'],
            0
        ));
        $this->create_lesson($section, 'Lesson: feedback with pictures', ['feedback' => 1]);
        $this->create_lesson($section, 'Lesson: only feedback of the teacher', ['feedback' => 0]);
    }

    /** @param int[] $review What the student sees after the attempt, empty for everything */
    private function create_quiz(int $section, string $name, array $review): void {
        $options = [];
        foreach ($review as $part => $isshown) {
            foreach (['during', 'immediately', 'open', 'closed'] as $time) {
                $options[$part . $time] = $isshown;
            }
        }
        $quiz = $this->generator->create_module('quiz', $options + [
            'course' => $this->course->id,
            'section' => $section,
            'name' => $name,
            'questionsperpage' => 0,
            'grade' => 10,
            'feedbacktext' => [
                0 => editor_field('<p>Well done overall. ' . embedded_image('medal.png') . '</p>', ['medal.png' => sample_png('Medal')]),
                1 => editor_field('<p>Read chapter 1 again. ' . embedded_image('book.png') . '</p>', ['book.png' => sample_png('Book')]),
            ],
            'feedbackboundaries' => [0 => '90%'],
        ]);
        $context = context_module::instance($quiz->cmid);
        $questions = $this->generator->get_plugin_generator('core_question');
        $category = $questions->create_question_category(['name' => $name, 'contextid' => $context->id]);
        $picture = fn(string $place) => editor_field(
            "<p>{$place}. " . embedded_image('picture.png') . '</p>',
            ['picture.png' => sample_png($place)]
        );
        $choice = fn() => [
            'questiontext' => $picture('Question with a picture'),
            'generalfeedback' => $picture('General feedback'),
            'correctfeedback' => $picture('Combined feedback, right'),
            'partiallycorrectfeedback' => $picture('Combined feedback, partly right'),
            'incorrectfeedback' => $picture('Combined feedback, wrong'),
            'answer' => [$picture('Answer A'), $picture('Answer B'), $picture('Answer C')],
            'feedback' => [$picture('Feedback A'), $picture('Feedback B'), $picture('Feedback C')],
            'answernumbering' => 'abc',
            'shuffleanswers' => 0,
            'noanswers' => 3,
        ];
        $forms = [
            ['multichoice', ['name' => 'One answer', 'single' => 1, 'fraction' => ['1.0', '0.0', '0.0']] + $choice()],
            ['multichoice', ['name' => 'More answers', 'single' => 0, 'fraction' => ['0.5', '0.5', '-0.5']] + $choice()],
            ['match', test_question_maker::get_question_form_data('match', 'foursubq')],
            ['numerical', test_question_maker::get_question_form_data('numerical', 'pi')],
            ['multianswer', test_question_maker::get_question_form_data('multianswer', 'twosubq')],
            ['ddwtos', test_question_maker::get_question_form_data('ddwtos', 'fox')],
            ['gapselect', ['name' => 'Gaps'] + test_question_maker::get_question_form_data('gapselect', 'missingchoiceno')],
            ['ddimageortext', test_question_maker::get_question_form_data('ddimageortext', 'xsection')],
            ['ddmarker', test_question_maker::get_question_form_data('ddmarker', 'mkmap')],
            ['ordering', test_question_maker::get_question_form_data('ordering', 'moodle')],
        ];
        foreach ($forms as [$type, $form]) {
            $question = (object) ['qtype' => $type, 'category' => $category->id, 'createdby' => 0];
            $saved = question_bank::get_qtype($type)->save_question($question, (object) ([
                'category' => "{$category->id},{$category->contextid}",
                'defaultmark' => 1,
                'status' => \core_question\local\bank\question_version_status::QUESTION_STATUS_READY,
            ] + $form));
            quiz_add_quiz_question($saved->id, $quiz);
        }
        \mod_quiz\quiz_settings::create($quiz->id)->get_grade_calculator()->recompute_quiz_sumgrades();

        $this->as_student(function () use ($quiz) {
            $attempt = mod_quiz_external::start_attempt($quiz->id)['attempt'];
            $values = [
                1 => ['answer' => 1],
                2 => ['choice0' => 1, 'choice2' => 1],
                3 => ['sub0' => 1, 'sub1' => 2, 'sub2' => 1],
                4 => ['answer' => '3.1'],
                5 => ['sub1_answer' => 'Dog', 'sub2_answer' => 1],
                6 => ['p1' => 1, 'p2' => 2, 'p3' => 1],
                7 => ['p1' => 1, 'p2' => 2],
                8 => ['p1' => 7, 'p2' => 8, 'p3' => 1],
                9 => ['c1' => '322,213', 'c2' => '144,84;50,60'],
            ];
            $answers = [];
            foreach ($values as $slot => $fields) {
                foreach ($fields + [':sequencecheck' => 1] as $field => $value) {
                    $answers[] = ['name' => "q{$attempt->uniqueid}:{$slot}_{$field}", 'value' => $value];
                }
            }
            mod_quiz_external::process_attempt($attempt->id, $answers, true);
        });
    }

    private function create_lesson(int $section, string $name, array $settings): void {
        global $DB, $PAGE;
        $record = $this->generator->create_module('lesson', $settings + [
            'course' => $this->course->id,
            'section' => $section,
            'name' => $name,
            'retake' => 1,
            'custom' => 1,
            'maxattempts' => 1,
        ]);
        $context = context_module::instance($record->cmid);
        $PAGE = new moodle_page();
        $PAGE->set_cm(get_coursemodule_from_id('lesson', $record->cmid));
        $lesson = new lesson($DB->get_record('lesson', ['id' => $record->id]));
        lesson_page_type_manager::get($lesson); // Defines the constants of the page types.
        $field = fn(string $text, string $picture = '') => $picture === ''
            ? editor_field("<p>{$text}</p>")
            : editor_field("<p>{$text} " . embedded_image($picture) . '</p>', [$picture => sample_png($text)]);
        $pages = [];
        $previous = 0;
        foreach (
            [
                'one' => [LESSON_PAGE_MULTICHOICE, [$field('Right A', 'a.png'), $field('Wrong B', 'b.png')],
                    [$field('Yes, A.', 'yes.png'), $field('No, not B.', 'no.png')], [1, 0]],
                'more' => [LESSON_PAGE_MULTICHOICE, [$field('First'), $field('Second'), $field('Third')],
                    [$field('First is right.', 'first.png'), $field('Second is right.'), $field('Third is wrong.')], [1, 1, 0]],
                'default' => [LESSON_PAGE_TRUEFALSE, [$field('True'), $field('False')], [], [1, 0]],
                'word' => [LESSON_PAGE_SHORTANSWER, ['Paris', 'London'],
                    [$field('The capital.'), $field('That is in England.', 'map.png')], [1, 0]],
                'unknown' => [LESSON_PAGE_SHORTANSWER, ['Rome'], [$field('The capital of Italy.')], [1]],
                'number' => [LESSON_PAGE_NUMERICAL, ['4', '5'], [$field('Four.'), $field('One too many.')], [1, 0]],
                'pairs' => [LESSON_PAGE_MATCHING, [$field('All pairs fit.'), $field('Not all pairs fit.'), $field('cat'), $field('frog')],
                    [2 => 'mammal', 3 => 'amphibian'], [1, 0]],
                'essay' => [LESSON_PAGE_ESSAY, [''], [], [1]],
                'essay without mail' => [LESSON_PAGE_ESSAY, [''], [], [1]],
                'not reached' => [LESSON_PAGE_TRUEFALSE, [$field('Secret right'), $field('Secret wrong')],
                    [$field('Secret feedback.', 'secret.png'), $field('Other secret.')], [1, 0]],
            ] as $title => [$type, $answers, $responses, $scores]
        ) {
            $page = lesson_page::create((object) (($title === 'more' ? ['qoption' => 1] : []) + [
                'title' => "Page {$title}",
                'qtype' => $type,
                'pageid' => $previous,
                'contents_editor' => $field("Question {$title}", str_replace(' ', '-', $title) . '.png'),
                'answer_editor' => $answers,
                'response_editor' => $responses,
                'jumpto' => array_fill(0, 5, LESSON_NEXTPAGE),
                'score' => $scores,
            ]), $lesson, $context, 0);
            $pages[$title] = $page->id;
            $previous = $page->id;
        }

        $this->as_student(function () use ($lesson, $pages) {
            global $DB;
            $answerids = fn(string $title) => array_keys($DB->get_records('lesson_answers', ['pageid' => $pages[$title]], 'id'));
            foreach ([['one' => 1, 'word' => 'London', 'finish' => true], ['one' => 0, 'word' => 'Paris', 'finish' => false]] as $try) {
                mod_lesson_external::launch_attempt($lesson->id);
                [$first, , $third] = $answerids('more');
                $pairs = array_slice($answerids('pairs'), 2);
                $forms = [
                    'one' => ['multichoice_singleanswer', ['answerid' => $answerids('one')[$try['one']]]],
                    'more' => ['multichoice_multianswer', ["answer[{$first}]" => 1, "answer[{$third}]" => 1]],
                    'default' => ['truefalse', ['answerid' => $answerids('default')[1]]],
                    'word' => ['shortanswer', ['answer' => $try['word']]],
                    'unknown' => ['shortanswer', ['answer' => 'Madrid "<b>']],
                    'number' => ['numerical', ['answer' => '5']],
                    'pairs' => ['matching', ["response[{$pairs[0]}]" => 'mammal', "response[{$pairs[1]}]" => 'mammal']],
                    'essay' => ['essay', ['answer_editor[text]' => '<p>My essay.</p>', 'answer_editor[format]' => FORMAT_HTML]],
                    'essay without mail' => ['essay', ['answer_editor[text]' => '<p>My other essay.</p>', 'answer_editor[format]' => FORMAT_HTML]],
                ];
                foreach ($forms as $title => [$form, $fields]) {
                    $data = [];
                    foreach ($fields + ["_qf__lesson_display_answer_form_{$form}" => 1] as $name => $value) {
                        $data[] = ['name' => $name, 'value' => $value];
                    }
                    mod_lesson_external::process_page($lesson->id, $pages[$title], $data);
                }
                if (!$try['finish']) {
                    break;
                }
                mod_lesson_external::finish_attempt($lesson->id);
            }
        });

        foreach (['essay' => 1, 'essay without mail' => 0] as $title => $issent) {
            $attempt = $DB->get_record('lesson_attempts', ['pageid' => $pages[$title], 'retry' => 0]);
            $essay = lesson_page_type_essay::extract_useranswer($attempt->useranswer);
            $essay->graded = 1;
            $essay->score = 1;
            $essay->sent = $issent;
            $essay->response = "<p>Comment of the teacher, sent: {$issent}. " . embedded_image('comment.png') . '</p>';
            $essay->responseformat = FORMAT_HTML;
            store_file($context, 'mod_lesson', 'essay_responses', $attempt->id, 'comment.png', sample_png("Comment {$issent}"));
            $DB->set_field('lesson_attempts', 'useranswer', serialize($essay), ['id' => $attempt->id]);
        }
    }

    private function as_student(callable $action): void {
        global $USER;
        $before = $USER;
        act_as($this->people->student);
        try {
            $USER->ignoresesskey = true; // As the web service server sets it.
            $action();
        } finally {
            act_as($before);
        }
    }
}
