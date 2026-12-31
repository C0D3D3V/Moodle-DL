<?php
// The activities of the showcase course, with what the people in the course did in them.

defined('MOODLE_INTERNAL') || die();

class showcase_activities {
    private const DUE_DATE = SEMESTER_START + 30 * DAYSECS;
    private const FAR_DUE_DATE = 1893456000; // 2030-01-01 00:00 UTC.

    private stdClass $folder;
    private stdClass $discussion;

    public function __construct(
        private testing_data_generator $generator,
        private stdClass $course,
        private stdClass $people,
    ) {
    }

    public function create_resources(int $section): void {
        $this->add('label', $section, [
            'introeditor' => editor_field(
                '<p>A text and media area. ' . embedded_image('banner.png') . '</p>',
                ['banner.png' => sample_png('Banner')]
            ),
        ]);
        $this->add('resource', $section, [
            'name' => 'Lecture 01: Übersicht & Einführung?',
            'introeditor' => editor_field('<p>Slides of the first lecture.</p>'),
            'files' => draft_area(['Lecture 01 Übersicht & Einführung.pdf' => sample_pdf('Lecture 01')]),
        ]);
        $this->add('resource', $section, ['name' => 'Plain text', 'files' => draft_area(['notes.txt' => "Notes\n"])]);
        $this->add('resource', $section, ['name' => 'Picture', 'files' => draft_area(['photo.png' => sample_png('Photo')])]);
        $website = $this->add('resource', $section, [
            'name' => 'Small website',
            'files' => draft_area([
                'index.html' => '<html><head><link rel="stylesheet" href="css/style.css"></head><body>Hello</body></html>',
                'css/style.css' => 'body { color: navy; }',
            ]),
        ]);
        file_set_sortorder(
            context_module::instance($website->cmid)->id,
            'mod_resource',
            'content',
            0,
            '/',
            'index.html',
            1
        );
        $this->folder = $this->add('folder', $section, [
            'name' => 'Folder with subfolders',
            'files' => draft_area([
                'readme.txt' => "Read me first\n",
                'code/main.py' => "print('hello')\n",
                'code/lib/util.py' => "ANSWER = 42\n",
                'images/diagram.png' => sample_png('Diagram'),
            ]),
        ]);
        $this->add('url', $section, ['name' => 'External link', 'externalurl' => 'https://example.com/']);
        $page = $this->add('page', $section, [
            'name' => 'Page with a picture',
            'content' => '<h3>Lecture notes</h3><p>' . embedded_image('figure 1.png') . '</p>',
            'contentformat' => FORMAT_HTML,
        ]);
        $this->store_module_file($page, 'content', 0, 'figure 1.png', sample_png('Figure 1'));
        $this->create_book($section);
        $this->add('imscp', $section, ['name' => 'IMS content package']);
    }

    private function create_book(int $section): void {
        $book = $this->add('book', $section, ['name' => 'Book with chapters']);
        $chapters = $this->generator->get_plugin_generator('mod_book');
        $titles = [
            ['Introduction', 0],
            ['Motivation', 1],
            ['Main part', 0],
        ];
        foreach ($titles as $index => [$title, $issubchapter]) {
            $picture = 'chapter-' . ($index + 1) . '.png';
            $chapter = $chapters->create_chapter([
                'bookid' => $book->id,
                'pagenum' => $index + 1,
                'title' => $title,
                'subchapter' => $issubchapter,
                'content' => "<p>{$title}: text. " . embedded_image($picture) . '</p>',
                'contentformat' => FORMAT_HTML,
            ]);
            $this->store_module_file($book, 'chapter', $chapter->id, $picture, sample_png($title));
        }
    }

    public function create_graded_activities(int $section): void {
        $this->create_graded_assignment($section);
        $this->add('assign', $section, [
            'name' => 'Assignment 2: open',
            'introeditor' => editor_field('<p>Not submitted yet.</p>'),
            'duedate' => self::FAR_DUE_DATE,
            'assignsubmission_onlinetext_enabled' => 1,
        ]);
        $this->create_quiz_with_attempt($section);
        $this->create_quiz_with_files_in_answers($section);
        $this->create_lesson_with_attempt($section);
        $this->create_closed_workshop($section);
    }

    private function create_graded_assignment(int $section): void {
        $assignment = $this->add('assign', $section, [
            'name' => 'Assignment 1: graded',
            'introeditor' => editor_field('<p>Solve the <strong>attached</strong> sheet.</p>'),
            'introattachments' => draft_area(['sheet-1.pdf' => sample_pdf('Sheet 1')]),
            'duedate' => self::DUE_DATE,
            'submissiondrafts' => 0,
            'assignsubmission_file_enabled' => 1,
            'assignsubmission_file_maxfiles' => 3,
            'assignsubmission_file_maxsizebytes' => 0,
            'assignsubmission_onlinetext_enabled' => 1,
            'assignfeedback_comments_enabled' => 1,
            'assignfeedback_file_enabled' => 1,
        ]);
        [$course, $cm] = get_course_and_cm_from_cmid($assignment->cmid, 'assign');
        $assign = new assign(context_module::instance($cm->id), $cm, $course);

        foreach ([$this->people->student, $this->people->student2] as $student) {
            $this->as_user($student, function () use ($assign, $student) {
                $notices = [];
                $saved = $assign->save_submission((object) [
                    'userid' => $student->id,
                    'onlinetext_editor' => editor_field("<p>The answer of {$student->firstname}.</p>"),
                    'files_filemanager' => draft_area(['solution.pdf' => sample_pdf("Solution of {$student->firstname}")]),
                ], $notices);
                self::require_success($saved, implode(' ', $notices));
            });
        }
        $student = $this->people->student;
        $this->as_user($this->people->teacher, function () use ($assign, $student) {
            $assign->save_grade($student->id, (object) [
                'attemptnumber' => -1,
                'grade' => 87.5,
                'assignfeedbackcomments_editor' => editor_field('<p>Well done, see the annotated file.</p>'),
                "files_{$student->id}_filemanager" => draft_area(['solution-annotated.pdf' => sample_pdf('Annotated')]),
            ]);
        });
    }

    private function create_quiz_with_attempt(int $section): void {
        global $CFG;
        require_once($CFG->dirroot . '/mod/quiz/classes/external.php');
        $quiz = $this->add('quiz', $section, ['name' => 'Quiz: finished attempt', 'questionsperpage' => 0]);
        $context = context_module::instance($quiz->cmid);
        $questions = $this->generator->get_plugin_generator('core_question');
        $category = $questions->create_question_category(['name' => 'Quiz questions', 'contextid' => $context->id]);
        $truefalse = $this->create_question('truefalse', $category, [
            'name' => 'True or false',
            'questiontext' => editor_field(
                '<p>The picture shows a circle. ' . embedded_image('circle.png') . '</p>',
                ['circle.png' => sample_png('Circle')]
            ),
            'correctanswer' => '1',
            'feedbacktrue' => editor_field('<p>Right.</p>'),
            'feedbackfalse' => editor_field('<p>Look again.</p>'),
        ]);
        $shortanswer = $this->create_question('shortanswer', $category, [
            'name' => 'Short answer',
            'questiontext' => editor_field('<p>What is the capital of France?</p>'),
            'usecase' => 0,
            'answer' => ['Paris', '*'],
            'fraction' => ['1.0', '0.0'],
            'feedback' => [editor_field('<p>Right.</p>'), editor_field('<p>It is Paris.</p>')],
        ]);
        quiz_add_quiz_question($truefalse->id, $quiz);
        quiz_add_quiz_question($shortanswer->id, $quiz);
        \mod_quiz\quiz_settings::create($quiz->id)->get_grade_calculator()->recompute_quiz_sumgrades();

        $this->as_user($this->people->student, function () use ($quiz) {
            $attempt = mod_quiz_external::start_attempt($quiz->id)['attempt'];
            $answers = [];
            foreach ([1 => '1', 2 => 'London'] as $slot => $answer) {
                $prefix = "q{$attempt->uniqueid}:{$slot}_";
                $answers[] = ['name' => "{$prefix}answer", 'value' => $answer];
                $answers[] = ['name' => "{$prefix}:sequencecheck", 'value' => 1];
            }
            mod_quiz_external::process_attempt($attempt->id, $answers, true);
        });
    }

    /** A finished and an open attempt. Both questions got a file with the same name. */
    private function create_quiz_with_files_in_answers(int $section): void {
        $quiz = $this->add('quiz', $section, ['name' => 'Quiz: files in answers', 'questionsperpage' => 0]);
        $context = context_module::instance($quiz->cmid);
        $questions = $this->generator->get_plugin_generator('core_question');
        $category = $questions->create_question_category(['name' => 'Essay questions', 'contextid' => $context->id]);
        foreach (['Prove the theorem.', 'Draw the graph.'] as $task) {
            $essay = $this->create_question('essay', $category, [
                'name' => $task,
                'questiontext' => editor_field("<p>{$task}</p>"),
                'responseformat' => 'editorfilepicker',
                'responserequired' => 0,
                'responsefieldlines' => 10,
                'attachments' => -1,
                'attachmentsrequired' => 0,
                'graderinfo' => editor_field(''),
                'responsetemplate' => editor_field(''),
            ]);
            quiz_add_quiz_question($essay->id, $quiz);
        }
        \mod_quiz\quiz_settings::create($quiz->id)->get_grade_calculator()->recompute_quiz_sumgrades();

        $this->as_user($this->people->student, function () use ($quiz) {
            global $USER;
            $USER->ignoresesskey = true; // As the web service server sets it. Otherwise Moodle refuses the files.
            foreach (['first' => true, 'second' => false] as $name => $isfinished) {
                $attempt = mod_quiz_external::start_attempt($quiz->id)['attempt'];
                $answers = [];
                foreach ([1, 2] as $slot) {
                    $prefix = "q{$attempt->uniqueid}:{$slot}_";
                    $text = "Question {$slot}, {$name} attempt";
                    $answer = editor_field("<p>{$text}. " . embedded_image('sketch.png') . '</p>', ['sketch.png' => sample_png($text)]);
                    $answers[] = ['name' => "{$prefix}:sequencecheck", 'value' => 1];
                    $answers[] = ['name' => "{$prefix}answer", 'value' => $answer['text']];
                    $answers[] = ['name' => "{$prefix}answerformat", 'value' => FORMAT_HTML];
                    $answers[] = ['name' => "{$prefix}answer:itemid", 'value' => $answer['itemid']];
                    $answers[] = ['name' => "{$prefix}attachments", 'value' => draft_area(['solution.pdf' => sample_pdf($text)])];
                }
                mod_quiz_external::process_attempt($attempt->id, $answers, $isfinished);
            }
        });
    }

    /** Saves the form of a question type. The generator's own create_question() needs PHPUnit. */
    private function create_question(string $type, stdClass $category, array $form): stdClass {
        $question = (object) ['qtype' => $type, 'category' => $category->id, 'createdby' => 0];
        return question_bank::get_qtype($type)->save_question($question, (object) ($form + [
            'category' => "{$category->id},{$category->contextid}",
            'defaultmark' => 1,
            'generalfeedback' => editor_field('<p>General feedback.</p>'),
            'status' => \core_question\local\bank\question_version_status::QUESTION_STATUS_READY,
        ]));
    }

    private function create_lesson_with_attempt(int $section): void {
        global $CFG;
        require_once($CFG->dirroot . '/mod/lesson/classes/external.php');
        $lesson = $this->add('lesson', $section, ['name' => 'Lesson: finished attempt', 'review' => 1, 'feedback' => 1]);
        $pages = $this->generator->get_plugin_generator('mod_lesson');
        $content = $pages->create_content($lesson, [
            'title' => 'What a vector is',
            'contents_editor' => ['text' => '<p>A vector has a direction.</p>', 'format' => FORMAT_HTML, 'itemid' => 0],
            'answer_editor' => [0 => ['text' => 'Continue', 'format' => FORMAT_HTML]],
            'jumpto' => [0 => LESSON_NEXTPAGE],
        ]);
        $question = $pages->create_question_truefalse($lesson, [
            'title' => 'Check',
            'pageid' => $content->id,
            'contents_editor' => ['text' => '<p>A vector has a direction.</p>', 'format' => FORMAT_HTML, 'itemid' => 0],
        ]);

        $this->as_user($this->people->student, function () use ($lesson, $content, $question) {
            global $DB;
            $answers = $DB->get_records('lesson_answers', ['pageid' => $question->id], 'id');
            mod_lesson_external::launch_attempt($lesson->id);
            mod_lesson_external::process_page($lesson->id, $content->id, [['name' => 'jumpto', 'value' => LESSON_NEXTPAGE]]);
            mod_lesson_external::process_page($lesson->id, $question->id, [
                ['name' => 'answerid', 'value' => reset($answers)->id],
                ['name' => '_qf__lesson_display_answer_form_truefalse', 'value' => 1],
            ]);
            mod_lesson_external::finish_attempt($lesson->id);
        });
    }

    private function create_closed_workshop(int $section): void {
        global $CFG, $DB, $PAGE;
        require_once($CFG->dirroot . '/mod/workshop/locallib.php');
        $record = $this->add('workshop', $section, [
            'name' => 'Workshop: closed',
            'instructauthorseditor' => editor_field('<p>Hand in an essay.</p>'),
            'instructreviewerseditor' => editor_field('<p>Be fair.</p>'),
            'conclusioneditor' => editor_field('<p>Great essays!</p>'),
        ]);
        [$course, $cm] = get_course_and_cm_from_cmid($record->cmid, 'workshop');
        $workshop = new workshop($record, $cm, $course);
        $PAGE = new moodle_page();
        $PAGE->set_context($workshop->context);
        $workshop->grading_strategy_instance()->save_edit_strategy_form((object) [
            'workshopid' => $workshop->id,
            'norepeats' => 1,
            'dimensionid__idx_0' => 0,
            'description__idx_0_editor' => editor_field('<p>Style</p>'),
            'grade__idx_0' => 10,
            'weight__idx_0' => 1,
        ]);
        $dimension = $DB->get_record('workshopform_accumulative', ['workshopid' => $workshop->id], '*', MUST_EXIST);

        $generator = $this->generator->get_plugin_generator('mod_workshop');
        $pairs = [
            [$this->people->student, $this->people->student2],
            [$this->people->student2, $this->people->student],
        ];
        foreach ($pairs as [$author, $reviewer]) {
            $submission = $generator->create_submission($workshop->id, $author->id, [
                'title' => "Essay by {$author->firstname}",
                'content' => '<p>My essay.</p>',
                'contentformat' => FORMAT_HTML,
                'attachment' => 1,
            ]);
            store_file($workshop->context, 'mod_workshop', 'submission_attachment', $submission, 'essay.pdf', sample_pdf('Essay'));
            $assessment = $generator->create_assessment($submission, $reviewer->id, [
                'feedbackauthor' => '<p>Nice to read.</p>',
                'feedbackauthorformat' => FORMAT_HTML,
            ]);
            $DB->insert_record('workshop_grades', [
                'assessmentid' => $assessment,
                'strategy' => 'accumulative',
                'dimensionid' => $dimension->id,
                'grade' => 8,
                'peercomment' => 'Clear style',
                'peercommentformat' => FORMAT_HTML,
            ]);
            $workshop->set_peer_grade($assessment, 80);
        }
        $workshop->aggregate_submission_grades();
        $workshop->aggregate_grading_grades();
        self::require_success($workshop->switch_phase(workshop::PHASE_CLOSED), 'The workshop cannot be closed.');
    }

    public function create_collaborative_activities(int $section): void {
        $this->create_forums($section);
        $this->create_glossary($section);
        $this->create_wiki($section);
        $this->create_database($section);
        $this->create_choice($section);
        $this->create_feedback($section);
        foreach (['chat' => 'Chat', 'survey' => 'Survey'] as $module => $name) {
            if (module_exists($module)) {
                $this->add($module, $section, ['name' => $name]);
            }
        }
    }

    private function create_forums(int $section): void {
        global $DB;
        $announcements = forum_get_course_forum($this->course->id, 'news');
        $this->add_discussion($announcements, $this->people->teacher, 'Welcome to the course');

        $forum = $this->add('forum', $section, ['name' => 'Questions and answers', 'type' => 'general']);
        $discussion = $this->add_discussion($forum, $this->people->student, 'How do I solve task 3?');
        $this->discussion = $discussion;
        $reply = $this->generator->get_plugin_generator('mod_forum')->create_post([
            'discussion' => $discussion->id,
            'parent' => $discussion->firstpost,
            'userid' => $this->people->teacher->id,
            'subject' => 'Re: How do I solve task 3?',
            'message' => '<p>See the sketch. ' . embedded_image('sketch.png') . '</p>',
            'messageformat' => FORMAT_HTML,
            'attachment' => 1,
            'created' => SEMESTER_START + 2 * HOURSECS,
        ]);
        $this->store_module_file($forum, 'post', $reply->id, 'sketch.png', sample_png('Sketch'));
        $this->store_module_file($forum, 'attachment', $reply->id, 'hint.pdf', sample_pdf('Hint'));
        // Nothing may look like an unsent mail, or the first cron run works through the seed.
        $DB->set_field('forum_posts', 'mailed', FORUM_MAILED_SUCCESS);
    }

    private function add_discussion(stdClass $forum, stdClass $author, string $title): stdClass {
        return $this->generator->get_plugin_generator('mod_forum')->create_discussion([
            'course' => $this->course->id,
            'forum' => $forum->id,
            'userid' => $author->id,
            'name' => $title,
            'subject' => $title,
            'message' => "<p>{$title}</p>",
            'messageformat' => FORMAT_HTML,
            'timecreated' => SEMESTER_START + HOURSECS,
        ]);
    }

    private function create_glossary(int $section): void {
        $glossary = $this->add('glossary', $section, ['name' => 'Glossary']);
        $entry = $this->generator->get_plugin_generator('mod_glossary')->create_content($glossary, [
            'concept' => 'Vector',
            'definition' => '<p>Has a length and a direction. ' . embedded_image('vector.png') . '</p>',
            'definitionformat' => FORMAT_HTML,
            'attachment' => 1,
            'approved' => 1,
            'userid' => $this->people->student->id,
        ], ['Arrow']);
        $this->store_module_file($glossary, 'entry', $entry->id, 'vector.png', sample_png('Vector'));
        $this->store_module_file($glossary, 'attachment', $entry->id, 'vector.pdf', sample_pdf('Vector'));
    }

    private function create_wiki(int $section): void {
        $wiki = $this->add('wiki', $section, ['name' => 'Wiki', 'firstpagetitle' => 'Start page']);
        $pages = $this->generator->get_plugin_generator('mod_wiki');
        $start = $pages->create_first_page($wiki, [
            'content' => '<h3>Start</h3><p>See [[Matrices]]. ' . embedded_image('wiki.png') . '</p>',
        ]);
        $pages->create_page($wiki, ['title' => 'Matrices', 'content' => '<p>A matrix has rows and columns.</p>']);
        $this->store_module_file($wiki, 'attachments', $start->subwikiid, 'wiki.png', sample_png('Wiki'));
    }

    private function create_database(int $section): void {
        $database = $this->add('data', $section, ['name' => 'Database', 'approval' => 0]);
        $generator = $this->generator->get_plugin_generator('mod_data');
        $fields = [];
        foreach (['text' => 'Title', 'textarea' => 'Summary', 'file' => 'Paper', 'picture' => 'Cover', 'url' => 'Link'] as $type => $name) {
            $fields[$type] = $generator->create_field((object) ['type' => $type, 'name' => $name], $database)->field->id;
        }
        $this->as_user($this->people->student, function () use ($generator, $database, $fields) {
            $generator->create_entry($database, [
                $fields['text'] => 'On vectors',
                $fields['textarea'] => '<p>A short paper.</p>',
                $fields['file'] => draft_area(['paper.pdf' => sample_pdf('Paper')]),
                $fields['picture'] => [draft_area(['cover.png' => sample_png('Cover')]), 'The cover'],
                $fields['url'] => ['https://example.com/paper', 'Publisher'],
            ]);
        });
        data_generate_default_template($database, 'listtemplate', 0, false, true);
        data_generate_default_template($database, 'singletemplate', 0, false, true);
    }

    private function create_choice(int $section): void {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/mod/choice/classes/external.php');
        $choice = $this->add('choice', $section, [
            'name' => 'Choice: answered',
            'option' => ['Monday', 'Tuesday'],
            'showresults' => CHOICE_SHOWRESULTS_ALWAYS,
        ]);
        $options = $DB->get_records('choice_options', ['choiceid' => $choice->id], 'id');
        $this->as_user(
            $this->people->student,
            fn() => mod_choice_external::submit_choice_response($choice->id, [reset($options)->id])
        );
    }

    private function create_feedback(int $section): void {
        $feedback = $this->add('feedback', $section, [
            'name' => 'Feedback: answered',
            'anonymous' => FEEDBACK_ANONYMOUS_NO,
            'publish_stats' => 1,
        ]);
        $generator = $this->generator->get_plugin_generator('mod_feedback');
        $generator->create_item_textarea($feedback, ['name' => 'What did you like?', 'label' => 'like']);
        $this->as_user($this->people->student, fn() => $generator->create_response([
            'cmid' => $feedback->cmid,
            'userid' => $this->people->student->id,
            'What did you like?' => 'The examples.',
        ]));
    }

    public function create_packages_and_tools(int $section): void {
        $this->add('h5pactivity', $section, [
            'name' => 'H5P: fill in the blanks',
            'packagefilepath' => 'h5p/tests/fixtures/filltheblanks.h5p',
        ]);
        $this->add('scorm', $section, ['name' => 'SCORM package']);
        $this->add('lti', $section, ['name' => 'External tool', 'toolurl' => 'https://example.com/lti']);
        $this->add('bigbluebuttonbn', $section, ['name' => 'Video conference']);
    }

    public function create_subsection(int $section): void {
        $this->add('resource', $section, ['name' => 'Before the subsection']);
        $subsection = $this->add('subsection', $section, ['name' => 'Exercises & solutions']);
        $delegated = get_fast_modinfo($this->course->id)
            ->get_section_info_by_component('mod_subsection', $subsection->id, MUST_EXIST);
        $this->add('resource', $delegated->sectionnum, [
            'name' => 'Inside the subsection',
            'files' => draft_area(['inside.pdf' => sample_pdf('Inside')]),
        ]);
        $this->add('resource', $section, ['name' => 'After the subsection']);
    }

    /** Activities the student may see but not open, may open but not see, or may not know about. */
    public function create_access_cases(int $section): void {
        $future = json_encode(\core_availability\tree::get_root_json([
            \availability_date\condition::get_json(\availability_date\condition::DIRECTION_FROM, self::FAR_DUE_DATE),
        ], \core_availability\tree::OP_AND, true));
        $this->add('page', $section, ['name' => 'Locked until 2030', 'availability' => $future]);
        $this->add('page', $section, ['name' => 'Hidden from students', 'visible' => 0]);
        $this->add('page', $section, ['name' => 'Stealth: available but not shown', 'visibleoncoursepage' => 0]);
        $completedbyviewing = $this->add('page', $section, [
            'name' => 'Completed by viewing',
            'completion' => COMPLETION_TRACKING_AUTOMATIC,
            'completionview' => COMPLETION_VIEW_REQUIRED,
        ]);
        $this->add('resource', $section, [
            'name' => 'Completed by hand',
            'completion' => COMPLETION_TRACKING_MANUAL,
        ]);
        $this->add('page', $section, ['name' => str_repeat('A very long activity name ', 9) . 'ends here']);
        $this->create_links_to_moodle_pages($section, $completedbyviewing);
    }

    /** Opening any of these logs a view or a download, so a sync must not follow them. */
    private function create_links_to_moodle_pages(int $section, stdClass $completedbyviewing): void {
        $links = [
            'A forum discussion' => new moodle_url('/mod/forum/discuss.php', ['d' => $this->discussion->id]),
            'The folder as an archive' => new moodle_url('/mod/folder/download_folder.php', ['id' => $this->folder->cmid]),
            'The dashboard' => new moodle_url('/my/'),
            'This course' => new moodle_url('/course/view.php', ['id' => $this->course->id]),
            'A page that is completed by viewing' => new moodle_url('/mod/page/view.php', ['id' => $completedbyviewing->cmid]),
        ];
        $items = '';
        foreach ($links as $text => $url) {
            $items .= '<li>' . html_writer::link($url, $text) . '</li>';
        }
        $this->add('label', $section, ['introeditor' => editor_field("<p>Links to Moodle pages:</p><ul>{$items}</ul>")]);
    }

    private function add(string $module, int $section, array $record): stdClass {
        return $this->generator->create_module($module, $record + ['course' => $this->course->id, 'section' => $section]);
    }

    private function store_module_file(stdClass $activity, string $area, int $itemid, string $path, string $content): void {
        $cmid = $activity->cmid;
        [, $cm] = get_course_and_cm_from_cmid($cmid);
        store_file(context_module::instance($cmid), "mod_{$cm->modname}", $area, $itemid, $path, $content);
    }

    private function as_user(stdClass $user, callable $action): void {
        global $USER;
        $previous = $USER;
        act_as($user);
        try {
            $action();
        } finally {
            act_as($previous);
        }
    }

    private static function require_success(bool $success, string $problem): void {
        if (!$success) {
            throw new moodle_exception('error', '', '', null, $problem);
        }
    }
}
