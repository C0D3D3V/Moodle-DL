<?php
// Fills a freshly installed Moodle with the test data of the `seeded` state.
// Run through tools/moodle_instance.py. Dates a student sees are fixed, so listings stay comparable.

define('CLI_SCRIPT', true);
require('/var/www/html/config.php');
require_once($CFG->libdir . '/clilib.php');
require_once($CFG->libdir . '/adminlib.php');
require_once($CFG->libdir . '/testing/generator/lib.php');
require_once($CFG->dirroot . '/course/lib.php');
require_once(__DIR__ . '/files.php');
require_once(__DIR__ . '/activities.php');
require_once(__DIR__ . '/reviews.php');

[$options] = cli_get_params(['password' => null]);
if (!$options['password']) {
    cli_error('Missing --password');
}

const SEMESTER_START = 1790755200; // 2026-09-30 08:00 UTC.

configure_site();

$generator = new testing_data_generator();
act_as(get_admin());
$people = create_people($generator, $options['password']);
$universitycategory = $generator->create_category(['name' => 'Test University']);
$category = $generator->create_category(['name' => 'Computer Science', 'parent' => $universitycategory->id]);

$showcase = create_showcase_course($generator, $category->id, $people);
create_small_course($generator, $category->id, $people);
create_open_course($generator, $universitycategory->id);
create_site_home_content($generator);
create_personal_content($generator, $showcase, $people->student);

rebuild_course_cache(0, true);
purge_all_caches();
cli_writeln('Seeded.');

function act_as(stdClass $user): void {
    \core\session\manager::set_user($user);
}

/** What an administrator switches on so that the Moodle app (and Moodle-DL) can log in. */
function configure_site(): void {
    set_config('enablewebservices', 1);
    (new admin_setting_enablemobileservice('enablemobilewebservice', '', '', 0))->write_setting('1');
    set_config('enablecompletion', 1);
    set_config('enableavailability', 1);
    set_config('allowstealth', 1);
    set_config('enablebadges', 1);
    set_config('bigbluebuttonbn_default_dpa_accepted', 1);
    foreach (['subsection', 'chat', 'survey', 'bigbluebuttonbn'] as $module) {
        if (module_exists($module)) {
            \core\plugininfo\mod::enable_plugin($module, 1);
        }
    }
}

/** Chat and survey left the standard distribution with Moodle 5.0. */
function module_exists(string $module): bool {
    return core_component::get_plugin_directory('mod', $module) !== null;
}

function create_people(testing_data_generator $generator, string $password): stdClass {
    $people = new stdClass();
    foreach (
        [
            'student' => ['Sam', 'Student'],
            'student2' => ['Robin', 'Student'],
            'teacher' => ['Terry', 'Teacher'],
        ] as $username => [$firstname, $lastname]
    ) {
        $people->$username = $generator->create_user([
            'username' => $username,
            'password' => $password,
            'firstname' => $firstname,
            'lastname' => $lastname,
            'email' => "{$username}@example.com",
        ]);
    }
    return $people;
}

function enrol_people(testing_data_generator $generator, stdClass $course, stdClass $people): void {
    $generator->enrol_user($people->student->id, $course->id, 'student');
    $generator->enrol_user($people->student2->id, $course->id, 'student');
    $generator->enrol_user($people->teacher->id, $course->id, 'editingteacher');
}

function name_sections(stdClass $course, array $names): void {
    global $DB;
    foreach ($names as $number => $name) {
        $section = $DB->get_record('course_sections', ['course' => $course->id, 'section' => $number], '*', MUST_EXIST);
        course_update_section($course, $section, ['name' => $name]);
    }
}

/** One course with every standard activity and resource, and with the special cases of access. */
function create_showcase_course(testing_data_generator $generator, int $categoryid, stdClass $people): stdClass {
    $course = $generator->create_course([
        'fullname' => 'Every Activity: A Showcase',
        'shortname' => 'SHOWCASE',
        'category' => $categoryid,
        'startdate' => SEMESTER_START,
        'numsections' => 6,
        'enablecompletion' => 1,
        'summary' => '<p>Has one of everything. ' . embedded_image('summary.png') . '</p>',
        'summaryformat' => FORMAT_HTML,
        'overviewfiles_filemanager' => draft_area(['course-image.png' => sample_png('Course image')]),
    ]);
    $context = context_course::instance($course->id);
    store_file($context, 'course', 'summary', 0, 'summary.png', sample_png('Course summary'));
    enrol_people($generator, $course, $people);
    name_sections($course, [
        1 => 'Resources',
        2 => 'Assignments and tests',
        3 => 'Collaboration',
        4 => 'Packages and tools',
        5 => 'Subsections',
        6 => 'Access rules & special cases',
    ]);
    $resources = get_fast_modinfo($course)->get_section_info(1);
    course_update_section($course, $resources, [
        'summary' => '<p>Files and links, see <a href="https://example.com/reading-list">the reading list</a>. '
            . embedded_image('section.png') . '</p>',
        'summaryformat' => FORMAT_HTML,
    ]);
    store_file($context, 'course', 'section', $resources->id, 'section.png', sample_png('Section summary'));

    $activities = new showcase_activities($generator, $course, $people);
    $activities->create_resources(1);
    $activities->create_graded_activities(2);
    $activities->create_collaborative_activities(3);
    $activities->create_packages_and_tools(4);
    $activities->create_subsection(5);
    $activities->create_access_cases(6);
    (new showcase_reviews($generator, $course, $people))->create(2);

    $generator->create_block('html', [
        'parentcontextid' => $context->id,
        'pagetypepattern' => 'course-view-*',
        'configdata' => base64_encode(serialize((object) [
            'title' => 'Office hours',
            'text' => '<p>Tuesdays, 10:00, room 101.</p>',
            'format' => FORMAT_HTML,
        ])),
    ]);
    $generator->create_event([
        'name' => 'Exam registration closes',
        'description' => '<p>Register in the campus portal.</p>',
        'format' => FORMAT_HTML,
        'eventtype' => 'course',
        'courseid' => $course->id,
        'timestart' => SEMESTER_START + 60 * DAYSECS,
    ]);
    $generator->create_event([
        'name' => 'Oral exam',
        'eventtype' => 'course',
        'courseid' => $course->id,
        'timestart' => 1875081600, // 2029-06-02 08:00 UTC.
        'timeduration' => HOURSECS,
    ]);
    return $course;
}

/** A small, typical course next to the showcase, with names that are hard on a file system. */
function create_small_course(testing_data_generator $generator, int $categoryid, stdClass $people): void {
    $course = $generator->create_course([
        'fullname' => 'Lineare Algebra I / Übungen: "WS 26/27"',
        'shortname' => 'LA1',
        'category' => $categoryid,
        'startdate' => SEMESTER_START,
        'numsections' => 2,
    ]);
    enrol_people($generator, $course, $people);
    name_sections($course, [1 => 'Week 1', 2 => 'Week 1']);
    foreach ([1, 2] as $section) {
        $generator->create_module('resource', [
            'course' => $course->id,
            'section' => $section,
            'name' => 'Exercise sheet',
            'files' => draft_area(['sheet.pdf' => sample_pdf("Exercise sheet {$section}")]),
        ]);
    }
}

/** Nobody is enrolled here; students can enrol themselves. */
function create_open_course(testing_data_generator $generator, int $categoryid): void {
    global $DB;
    $course = $generator->create_course([
        'fullname' => 'Open Course (self enrolment)',
        'shortname' => 'OPEN',
        'category' => $categoryid,
        'startdate' => SEMESTER_START,
        'summary' => '<p>Open for everyone.</p>',
        'numsections' => 1,
    ]);
    $DB->set_field('enrol', 'status', ENROL_INSTANCE_ENABLED, ['courseid' => $course->id, 'enrol' => 'self']);
    $generator->create_module('page', [
        'course' => $course->id,
        'section' => 1,
        'name' => 'Welcome',
        'content' => '<p>Welcome to the open course.</p>',
        'contentformat' => FORMAT_HTML,
    ]);
}

function create_site_home_content(testing_data_generator $generator): void {
    course_create_sections_if_missing(SITEID, [0, 1]);
    $generator->create_module('resource', [
        'course' => SITEID,
        'section' => 1,
        'name' => 'Campus map',
        'files' => draft_area(['campus-map.pdf' => sample_pdf('Campus map')]),
    ]);
}

/** What belongs to the student and not to a course activity. */
function create_personal_content(testing_data_generator $generator, stdClass $course, stdClass $student): void {
    global $CFG;
    store_file(context_user::instance($student->id), 'user', 'private', 0, 'notes/my-notes.txt', "My private notes\n");

    require_once($CFG->libdir . '/badgeslib.php');
    $badges = $generator->get_plugin_generator('core_badges');
    $badge = $badges->create_badge([
        'name' => 'First submission',
        'type' => BADGE_TYPE_COURSE,
        'courseid' => $course->id,
        'attachment' => 0,
        'image' => 'badges/tests/behat/badge.png',
    ]);
    $badge->issue($student->id, true);
}
