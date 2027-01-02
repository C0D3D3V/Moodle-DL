import shutil
import sys

from moodle_dl.bundled_tools import find_ffmpeg
from moodle_dl.cli.prompts import Cutie
from moodle_dl.config import (
    ConfigHelper,
    UnreadableChoiceError,
    default_options_of_course,
    exclude_unticked_sections,
    own_name_from,
)
from moodle_dl.config_reading import keys_of_options_of_course
from moodle_dl.config_schema import view_logging_option
from moodle_dl.core.courses import (
    fetch_all_visible_courses,
    fetch_courses,
    fetch_sections,
    is_course_chosen,
    is_section_chosen,
)
from moodle_dl.core.errors import LoginNeededError, RequestRejectedError
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.types import OPEN_ATTEMPTS_WARNING, VIEW_LOGGING_MODS, VIEW_LOGGING_WARNING, Course, MoodleDlOpts
from moodle_dl.utils import Log

_FAILURES_OF_A_REQUEST = (LoginNeededError, RequestRejectedError, ValueError, RuntimeError, ConnectionError)


class ConfigWizard:
    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts):
        self.config = config
        self.opts = opts

        self.session = Session(opts, config)
        # Without a login they raise an error before the first question.
        config.get_moodle_URL()
        config.get_token()

    def interactively_acquire_config(self):
        """
        Guides the user through the process of configuring the downloader
        for the courses to be downloaded and in what way
        """
        courses = []
        try:
            courses = fetch_courses(self.session)

        except _FAILURES_OF_A_REQUEST as error:
            Log.error(f'Error while communicating with the Moodle System! ({describe_error(error)})')
            sys.exit(1)

        self._select_courses_to_download(courses)
        self._set_options_of_courses(courses)
        self._select_should_download_submissions()
        self._select_should_download_descriptions()
        self._select_should_download_links_in_descriptions()
        self._select_should_download_databases()
        self._select_should_download_forums()
        self._select_should_download_quizzes()
        self._select_should_download_lessons()
        self._select_should_download_workshops()
        self._select_should_download_books()
        self._select_should_download_ims_packages()
        self._select_should_download_calendars()
        self._select_should_download_linked_files()
        self._select_should_download_also_with_cookie()
        self._select_mods_that_log_a_view()

        Log.success('Configuration successfully updated!')

    def interactively_add_all_visible_courses(self):
        """
        Guides the user through the process of adding all visible courses
        to the list of courses to download in the configuration
        """
        print('')
        Log.info(
            'It is possible to automatically complete the moodle-dl configuration'
            + ' with all the courses you can see on your moodle. These are either'
            + ' courses to which you have the appropriate rights to see the'
            + ' course or the course is visible without enrollment.'
        )

        Log.magenta(
            'This process can take several minutes for large Moodels, as is common at'
            + ' large universities. Timeout is set to 20 minutes.'
        )

        print('')

        add_all_visible_courses = Cutie.prompt_yes_or_no(
            Log.blue_str('Do you want to add all visible courses of your Moodle to the configuration?'),
            default_is_yes=False,
        )

        if not add_all_visible_courses:
            return
        Log.warning(
            'Please wait for the result, this may take several minutes.'
            + ' In addition to adding the courses to the configuration,'
            + ' it will also create an `all_courses.json` file with all'
            + ' the courses available on your Moodle.'
        )

        courses = []
        all_visible_courses = []
        try:
            courses = fetch_courses(self.session)
            all_visible_courses = fetch_all_visible_courses(self.session)

        except _FAILURES_OF_A_REQUEST as error:
            Log.error(f'Error while communicating with the Moodle System! ({describe_error(error)})')
            sys.exit(1)

        # Filter out courses the user is enroled in
        filtered_all_courses = []
        for visible_course in all_visible_courses:
            add_to_final_list = True
            for course in courses:
                if visible_course.id == course.id:
                    add_to_final_list = False
                    break
            if add_to_final_list:
                filtered_all_courses.append(visible_course)

        with self.config.in_one_write():
            download_public_course_ids = self.config.get_download_public_course_ids()
            options_of_courses = dict(self.config.get_options_of_courses())
            for course in filtered_all_courses:
                if options_of_courses.get(str(course.id)) is None:
                    options_of_courses[str(course.id)] = default_options_of_course(course.fullname)
                if course.id not in download_public_course_ids:
                    download_public_course_ids.append(course.id)
            self.config.set_property('options_of_courses', options_of_courses)
            self.config.set_property('download_public_course_ids', download_public_course_ids)

        Log.success('Configuration successfully updated!')

    def _select_courses_to_download(self, courses: list[Course]):
        """
        Asks the user for the courses that should be downloaded.
        @param courses: All available courses
        """
        shown_mode = self.config.get_course_filter_mode()
        use_whitelist = shown_mode == 'whitelist'
        shown_ticks = {course.id: is_course_chosen(self.session, course.id) for course in courses}
        is_old_choice_readable = self.config.is_choice_of_courses_readable()

        print('')
        Log.info(
            'To avoid downloading all Moodle courses you are enrolled in, you can select which courses you want'
            + ' to download here. You can either create a whitelist or a blacklist for this purpose.'
            + '\n\n- With a whitelist only the courses you have selected will be downloaded,'
            + ' any courses you enroll in in the future will not be downloaded automatically unless'
            + ' you add them to the list.'
            + '\n- With a blacklist all selected courses will not be downloaded, all other courses that are not'
            + ' on the list will be downloaded, but if you enroll in a new course online in the future that is not'
            + ' on your blacklist it will automatically be downloaded as well. '
        )
        print('')

        use_whitelist = Cutie.prompt_yes_or_no(
            Log.blue_str('Do you want to create a whitelist or blacklist for your courses?'),
            default_is_yes=use_whitelist,
            yes_text='Whitelist',
            no_text='Blacklist',
        )

        choices = []
        defaults = []
        for i, course in enumerate(courses):
            choices.append(f'{int(course.id):5}\t{course.fullname}')

            if shown_ticks[course.id] is use_whitelist:
                defaults.append(i)

        if use_whitelist:
            Log.blue('Which of the courses should be downloaded?')
            Log.info('If you select no course, none of these courses is downloaded.')
        else:
            Log.blue('Which of the courses should NOT be downloaded?')
            Log.info('If you select no course, all of these courses are downloaded.')
        mode = 'whitelist' if use_whitelist else 'blacklist'
        if not is_old_choice_readable and not self._may_replace_unreadable_choice():
            return
        offered_ids = [course.id for course in courses]
        self._tell_about_courses_not_offered(offered_ids, mode)
        Log.info('[You can select with the space bar and confirm your selection with the enter key]')
        print('')
        selected_courses = Cutie.select_multiple(options=choices, ticked_indices=defaults)

        ticked_ids = [offered_ids[i] for i in selected_courses]
        if use_whitelist:
            chosen_ids = ticked_ids
        else:
            chosen_ids = [course_id for course_id in offered_ids if course_id not in ticked_ids]
        with self.config.in_one_write():
            # The window can have repaired it during the questions.
            if is_old_choice_readable or self.config.is_choice_of_courses_readable():
                ticks = {course_id: course_id in chosen_ids for course_id in offered_ids}
                self.config.save_changed_choice_of_courses(ticks, shown_ticks, mode, shown_mode)
            else:
                self.config.save_chosen_courses(offered_ids, chosen_ids, mode)

    def _may_replace_unreadable_choice(self) -> bool:
        "Asks only if there is a list of courses that would be lost."
        lists = {
            key: self.config.get_property_or(key)
            for key in ('download_course_ids', 'dont_download_course_ids')
            if self.config.get_property_or(key)
        }
        if not lists:
            return True
        try:
            self.config.check_choice_of_courses()
        except UnreadableChoiceError as error:
            Log.warning(f'{error}')
        for key, course_ids in lists.items():
            number = f'{len(course_ids)} entries' if isinstance(course_ids, list) else 'a value that is no list'
            Log.warning(f'{key} in config.json has {number}. Your new choice replaces this list.')
        if Cutie.prompt_yes_or_no(Log.blue_str('Do you want to choose your courses anew?'), default_is_yes=False):
            return True
        Log.info('Your choice of courses stays as it is. Correct it in config.json.')
        return False

    def _tell_about_courses_not_offered(self, offered_ids: list[int], new_mode: str):
        saved_mode = self.config.get_course_filter_mode()
        count = len(self.config.get_course_ids_not_offered(offered_ids, saved_mode))
        state = 'chosen' if new_mode == 'whitelist' else 'left out'
        if count and new_mode != saved_mode:
            Log.info(
                'Your old list also has courses that Moodle does not list at the moment.'
                f' They will be forgotten: {count}'
            )
        elif count == 1:
            Log.info(f'1 course that Moodle does not list at the moment stays {state}.')
        elif count > 1:
            Log.info(f'{count} courses that Moodle does not list at the moment stay {state}.')

    def _select_sections_to_download(self, sections: list[dict], shown_ticks: dict[int, bool]) -> dict[int, bool]:
        """
        Asks the user for the sections that should be downloaded.
        @param sections: All available sections
        @param shown_ticks: Whether a section is downloaded now, by its id
        @return: The same after the answer
        """

        choices = []
        defaults = []
        for i, section in enumerate(sections):
            section_id = section.get("id")
            choices.append(f"{int(section_id):5}\t{section.get('name')}")

            if shown_ticks[section_id]:
                defaults.append(i)

        Log.blue('Which of the sections should be downloaded?')
        Log.info('[You can select with the space bar and confirm your selection with the enter key]')
        print('')
        selected_sections = Cutie.select_multiple(options=choices, ticked_indices=defaults)

        selected_ids = {sections[i].get('id') for i in selected_sections}
        return {section_id: section_id in selected_ids for section_id in shown_ticks}

    def _set_options_of_courses(self, courses: list[Course]):
        """
        Let the user set special options for every single course
        """
        self.section_seperator()
        Log.info(
            'You can set special settings for every single course.\n'
            + 'You can set these options:\n'
            + ' - A different name for the course\n'
            + ' - If a directory structure should be created for the course'
            + ' [create_directory_structure (cfs)]\n'
            + ' - Whether open quiz attempts should be downloaded\n'
            + ' - Which of the sections should be downloaded (default all).'
        )
        print('')

        while True:
            choices = []
            choices_courses = []

            choices.append('None, continue with the settings for all courses')

            for course in courses:
                if is_course_chosen(self.session, course.id):
                    create_directory_structure = self.config.get_option_of_course(
                        course.id, 'create_directory_structure'
                    )
                    name = self.config.get_name_of_course(course.id, course.fullname)

                    if name != course.fullname:
                        choices.append(
                            f'{int(course.id):5}\t{name} ({course.fullname}) cfs={create_directory_structure}'
                        )

                    else:
                        choices.append(f'{int(course.id):5}\t{course.fullname}  cfs={create_directory_structure}')

                    choices_courses.append(course)

            print('')
            Log.blue('For which of the following courses do you want to change the settings?')
            print('[Confirm your selection with the Enter key]')
            print('')

            selected_course = Cutie.select(options=choices)
            if selected_course == 0:
                break
            sel = choices_courses[selected_course - 1]
            self._change_settings_of(sel)

        self.section_seperator()
        Log.success('No further changes to single courses. Their saved settings are kept.')
        Log.info('All following questions apply to all courses that are downloaded.')

    def _change_settings_of(self, course: Course):
        """
        Asks for the name of the course, whether it gets a directory structure, for its open quiz attempts, and for its
        sections.
        """
        defaults = default_options_of_course(course.fullname)
        unreadable_keys = keys_of_options_of_course(self.config.find_unreadable_options_of_course(course.id))
        old_options = {
            key: self.config.get_option_of_course(course.id, key)
            for key in ('overwrite_name_with', 'create_directory_structure')
        }
        answers = {
            'overwrite_name_with': self._ask_for_name_of(course, old_options['overwrite_name_with']),
            'create_directory_structure': Cutie.prompt_yes_or_no(
                Log.blue_str('Should a directory structure be created for this course?'),
                default_is_yes=old_options['create_directory_structure'],
            ),
        }
        old_open_attempts = self.config.get_own_choice_of_open_quiz_attempts(course.id)
        open_attempts = self._ask_for_open_attempts_of(old_open_attempts)
        sections = self._ask_for_sections_of(course)
        ticks, shown_ticks = sections or ({}, {})
        has_new_sections = ticks != shown_ticks or (sections is not None and 'excluded_sections' in unreadable_keys)
        changes = {
            key: answer for key, answer in answers.items() if answer != old_options[key] or key in unreadable_keys
        }
        removed_keys = []
        if open_attempts != old_open_attempts:
            if open_attempts is None:
                removed_keys.append('download_open_quiz_attempts')
            else:
                changes['download_open_quiz_attempts'] = open_attempts
        if not changes and not removed_keys and not has_new_sections:
            return
        with self.config.in_one_write():
            # Another program can have changed them during the questions.
            if has_new_sections:
                changes['excluded_sections'] = exclude_unticked_sections(
                    self.config.get_excluded_sections(course.id), ticks, shown_ticks
                )
            if not self.config.get_options_of_course(course.id):
                changes = {**defaults, **changes}
            self.config.update_options_of_course(course.id, changes, removed_keys)

    def _ask_for_open_attempts_of(self, old_choice: bool | None) -> bool | None:
        "@return: None if the course follows the choice for all courses"
        now = 'yes' if self.config.get_download_open_quiz_attempts() else 'no'
        choices = [None, True, False]
        print('')
        Log.warning(OPEN_ATTEMPTS_WARNING)
        if not self.config.get_download_quizzes():
            Log.info(
                'Moodle-DL downloads no quizzes at the moment. This choice has no effect until you also download'
                + ' quizzes. You are asked about them later.'
            )
        Log.blue('Do you want to download open quiz attempts of this course?')
        selected = Cutie.select(
            options=[f'As for all courses (now: {now})', 'Yes, in this course', 'No, not in this course'],
            selected_index=choices.index(old_choice),
        )
        return choices[selected]

    def _ask_for_name_of(self, course: Course, own_name: str | None) -> str | None:
        "@return: The new own name, None for the name in Moodle"
        name = self.config.get_name_of_course(course.id, course.fullname)
        has_own_name = self.config.get_own_name_of_course(course.id) is not None

        Log.blue('Do you want to change the name of this course? Its folder is named after it.')
        Log.info(f'Name now: {name}')
        if has_own_name:
            Log.info(f'Name in Moodle: {course.fullname}')
        print('[Confirm your selection with the Enter key]')
        print('')
        keep, enter_another, use_name_in_moodle = range(3)
        choices = ['Keep the name', 'Enter another name']
        if has_own_name:
            choices.append('Go back to the name in Moodle')

        choice = Cutie.select(options=choices, selected_index=keep)
        if choice == use_name_in_moodle:
            return None
        if choice == enter_another:
            new_name = input('New name [leave blank to keep the name]:   ').strip()
            try:
                return own_name_from(new_name, course.fullname) if new_name else own_name
            except ValueError as error:
                Log.error(f'{error} The name stays.')
        return own_name

    def _ask_for_sections_of(self, course: Course) -> tuple[dict[int, bool], dict[int, bool]] | None:
        """
        @return: Whether each section is wanted, and the same before the question. Both are empty if the user keeps the
            selection. None if the sections can not be loaded.
        """
        excluded_sections = self.config.get_excluded_sections(course.id)
        question = 'Do you want to exclude individual sections of this course from download?'
        if excluded_sections:
            question = (
                'Do you want to change the selection of sections that should not be'
                + f' downloaded? Currently {len(excluded_sections)} sections of this course are excluded from download.'
            )
        if not Cutie.prompt_yes_or_no(Log.blue_str(question), default_is_yes=bool(excluded_sections)):
            return {}, {}

        Log.info('Please wait for a moment, the information about the course sections gets downloaded.')
        try:
            sections = fetch_sections(self.session, course.id)
        except _FAILURES_OF_A_REQUEST as error:
            Log.error(
                f'The sections of this course could not be loaded. ({describe_error(error)})'
                ' Their selection stays as it was, your other answers are kept.'
            )
            return None
        if not sections:
            Log.info('Moodle lists no sections for this course.')
            return {}, {}
        shown_ticks = {
            section.get('id'): is_section_chosen(section.get('id'), excluded_sections) for section in sections
        }
        return self._select_sections_to_download(sections, shown_ticks), shown_ticks

    def _select_should_download_submissions(self):
        """
        Asks the user if submissions should be downloaded
        """
        self.section_seperator()
        Log.info(
            'Submissions are files that you or a teacher have uploaded'
            + ' to your assignments. Moodle does not provide an'
            + ' interface for downloading information from all'
            + ' submissions to a course at once.'
        )
        Log.warning('Therefore, it may be slow to monitor changes to submissions.')
        self._warn_about_view_after_each_change()
        print('')

        self._ask_and_save(
            'download_submissions',
            'Do you want to download submissions of your assignments?',
            self.config.get_download_submissions(),
        )

    def _select_should_download_databases(self):
        """
        Asks the user if databases should be downloaded
        """
        self.section_seperator()
        Log.info(
            'In the database module of Moodle data can be stored'
            + ' structured with information. Often it is also'
            + ' possible for students to upload data there.  Because'
            + ' the implementation of the downloader has not yet been'
            + ' optimized at this point, it is optional to download the'
            + ' databases. Currently only files are downloaded, thumbails'
            + ' are ignored.'
        )
        print('')

        self._ask_and_save(
            'download_databases',
            'Do you want to download databases of your courses?',
            self.config.get_download_databases(),
        )

    def _select_should_download_forums(self):
        """
        Asks the user if forums should be downloaded
        """
        self.section_seperator()
        Log.info('In forums, students and teachers can discuss and exchange information together.')
        print('')

        self._ask_and_save(
            'download_forums', 'Do you want to download forums of your courses?', self.config.get_download_forums()
        )

    def _select_should_download_quizzes(self):
        """
        Asks the user if quizzes should be downloaded
        """
        self.section_seperator()
        Log.info('Quizzes are tests that a student must complete in a course and are graded on.')
        print('')

        download_quizzes = self._ask_and_save(
            'download_quizzes', 'Do you want to download quizzes of your courses?', self.config.get_download_quizzes()
        )
        if download_quizzes:
            self._select_should_download_open_quiz_attempts()

    def _select_should_download_open_quiz_attempts(self):
        """
        Asks the user if quiz attempts should be downloaded that are still open
        """
        print('')
        Log.info(
            'By default, an attempt is downloaded after it is finished. You can also save attempts that are still open,'
            + ' with the questions and your answers so far. They are then read every time Moodle-DL runs.'
        )
        Log.warning(OPEN_ATTEMPTS_WARNING)
        print('')

        self._ask_and_save(
            'download_open_quiz_attempts',
            'Do you want to download attempts that are still open?',
            self.config.get_download_open_quiz_attempts(),
        )

    def _select_should_download_lessons(self):
        """
        Asks the user if lessons should be downloaded
        """
        self.section_seperator()
        Log.info(
            'Lessons are a kind of self-teaching with pages of information and other pages with questions to answer.'
            + ' A student can be graded on their answers after completing a lesson. Currently, only lessons without'
            + ' the answers are downloaded. The answers are potentially also available for download,'
            + ' but this has not been implemented.'
        )
        self._warn_about_view_after_each_change()
        print('')

        download_lessons = self._ask_and_save(
            'download_lessons', 'Do you want to download lessons of your courses?', self.config.get_download_lessons()
        )
        if download_lessons:
            self._select_should_download_all_lesson_pages()

    def _select_should_download_all_lesson_pages(self):
        """
        Ask the user if pages of started lessons should be downloaded that they have not reached yet
        """
        print('')
        Log.info(
            'Example: you started a lesson with 10 pages and stopped at page 4. By default, only the pages you have'
            + ' reached are saved, and the others follow as you go on. You can also save the whole lesson at once.'
            + ' These pages can give away answers to questions you have not worked on yet.'
            + ' Lessons you never started are not saved either way.'
        )
        Log.warning(f'{VIEW_LOGGING_WARNING}. This then also holds for pages you never opened.')
        print('')

        self._ask_and_save(
            'download_all_lesson_pages',
            'Do you want to download lesson pages you have not reached yet?',
            self.config.get_download_all_lesson_pages(),
        )

    def _select_should_download_workshops(self):
        """
        Asks the user if workshops should be downloaded
        """
        self.section_seperator()
        Log.info(
            'Workshops function according to the peer review process.'
            + ' Students can make submissions and have to assess submissions of other students. '
        )
        print('')

        self._ask_and_save(
            'download_workshops',
            'Do you want to download workshops of your courses?',
            self.config.get_download_workshops(),
        )

    def _select_should_download_books(self):
        """
        Asks the user if books should be downloaded
        """
        self.section_seperator()
        Log.info('Books are collections of pages. A table of contents is created for each book.')
        print('')

        self._ask_and_save(
            'download_books', 'Do you want to download books of your courses?', self.config.get_download_books()
        )

    def _select_should_download_ims_packages(self):
        """
        Asks the user if IMS content packages should be downloaded
        """
        self.section_seperator()
        Log.info(
            'Website packages (IMS content packages) are learning material that a teacher uploads as a small website.'
            + ' A table of contents is created for each package.'
        )
        print('')

        self._ask_and_save(
            'download_ims_packages',
            'Do you want to download website packages of your courses?',
            self.config.get_download_ims_packages(),
        )

    def _select_should_download_calendars(self):
        """
        Asks the user if calendars should be downloaded
        """
        self.section_seperator()
        Log.info('Calendars can be downloaded as individually generated HTML files for each event.')
        print('')

        self._ask_and_save(
            'download_calendars',
            'Do you want to download calendars of your courses?',
            self.config.get_download_calendars(),
        )

    def _select_should_download_descriptions(self):
        """
        Asks the user if descriptions should be downloaded
        """
        self.section_seperator()
        Log.info(
            'In Moodle courses, descriptions can be added to all kinds'
            + ' of resources, such as files, tasks, assignments or simply'
            + ' free text. These descriptions are usually unnecessary to'
            + ' download because you have already read the information or'
            + ' know it from context. However, there are situations where'
            + ' it might be interesting to download these descriptions. The'
            + ' descriptions are created as Markdown files and can be'
            + ' deleted as desired. Pictures and files inside a description are saved next to it.'
        )
        Log.debug(
            'Creating the description files does not take extra time, but they can be annoying'
            + ' if they only contain unnecessary information.'
        )

        print('')

        self._ask_and_save(
            'download_descriptions',
            'Would you like to download descriptions of your courses?',
            self.config.get_download_descriptions(),
        )

    def _select_should_download_links_in_descriptions(self):
        """
        Asks the user if links in descriptions should be downloaded
        """
        self.section_seperator()
        Log.info(
            'In the descriptions of files, sections, assignments or courses the teacher can add links to webpages,'
            + ' files or videos. That links can point to a internal page on moodle or to an external webpage.'
            + ' Pictures and files of Moodle inside a description are downloaded too.'
        )
        print('')

        self._ask_and_save(
            'download_links_in_descriptions',
            'Would you like to download links in descriptions?',
            self.config.get_download_links_in_descriptions(),
        )

    def _select_should_download_linked_files(self):
        """
        Asks the user if linked files should be downloaded
        """
        self.section_seperator()
        Log.info(
            'In Moodle courses the teacher can also link to external'
            + ' files. This can be audio, video, text or anything else.'
            + ' In particular, the teacher can link to Youtube videos.'
        )
        if find_ffmpeg(self.config.get_valid_yt_dlp_options()).program is None:
            Log.debug('To download videos correctly you have to install ffmpeg. ')

        Log.error('These files can increase the download volume considerably.')

        Log.info(
            'If you want to filter the external links by their domain,'
            + ' you can manually set a whitelist and a blacklist'
            + ' (https://github.com/C0D3D3V/Moodle-DL/blob/main/docs/user/linked-files.md'
            + ' for more details).'
        )
        Log.warning(
            'Please note that the size of the external files is determined during the download, so the total size'
            + ' changes during the download.'
        )
        print('')

        self._ask_and_save(
            'download_linked_files',
            'Would you like to download linked files of your courses?',
            self.config.get_download_linked_files(),
        )

    def _select_should_download_also_with_cookie(self):
        """
        Ask the user whether files for which a cookie is required should be downloaded.
        """
        self.section_seperator()
        Log.info(
            'Descriptions may contain links to files that require a browser cookie so they can be downloaded.'
            + ' Links to Moodle pages are never opened, because that would log a view.'
        )

        Log.debug(
            'The Moodle browser cookie is created using your private token and stored in the `Configs.txt` file.'
            + ' As long as this option is activated, the file always contains a valid cookie.'
        )

        if self.config.get_privatetoken() is None:
            Log.error(
                'Currently no private token is stored in the configuration.'
                + ' Create a private token with moodle-dl --new-token (if necessary with --sso)'
            )

        print('')

        self._ask_and_save(
            'download_also_with_cookie',
            'Would you like to download files for which a cookie is required?',
            self.config.get_download_also_with_cookie(),
        )

    @staticmethod
    def _warn_about_view_after_each_change():
        Log.warning(f'{VIEW_LOGGING_WARNING}. This is logged again only after the activity changed.')

    def _select_mods_that_log_a_view(self):
        """
        Ask the user for each activity type that can only be downloaded by logging a view.
        """
        self.section_seperator()
        Log.info('Some videos are only available through the page of their activity.')
        Log.warning(f'{VIEW_LOGGING_WARNING}. The page is opened only once per activity.')
        print('')

        for mod, content in VIEW_LOGGING_MODS.items():
            self._ask_and_save(
                view_logging_option(mod),
                f'Would you like to download {content}, although that logs a view?',
                mod in self.config.get_view_logging_mods(),
            )

    def _ask_and_save(self, key: str, question: str, default: bool) -> bool:
        """
        If the user keeps the default and another program changes the setting during the question, the new value stays.
        @param default: Read only now, because each save takes over what other programs have changed
        @return: What is saved now
        """
        shown = self.config.note_what_a_page_shows({key: default})
        answer = Cutie.prompt_yes_or_no(Log.blue_str(question), default_is_yes=default)
        self.config.save_settings_of_a_page({key: answer}, shown, keeps_wrong_values=False)
        return self.config.get_option(key)

    def section_seperator(self):
        """Print a seperator line."""
        print('\n' + '-' * shutil.get_terminal_size().columns + '\n')
