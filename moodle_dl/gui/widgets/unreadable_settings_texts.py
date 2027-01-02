"What the window says about settings in config.json that nobody can read."

from collections.abc import Collection

from PySide6.QtCore import QCoreApplication

from moodle_dl.gui.widgets.long_lists import join_first_names


def names_of_settings() -> dict[str, str]:
    "As they stand on the page Settings, in the same order, by their key in config.json"
    return {
        'download_path': QCoreApplication.translate('SettingsPage', 'Downloads'),
        'misc_files_path': QCoreApplication.translate('SettingsPage', 'Database and cookies'),
        'restricted_filenames': QCoreApplication.translate('SettingsPage', 'Only simple characters in file names'),
        'exclude_file_extensions': QCoreApplication.translate('SettingsPage', 'Leave out these file types'),
        'max_file_size': QCoreApplication.translate('SettingsPage', 'Largest file'),
        'download_domains_whitelist': QCoreApplication.translate('SettingsPage', 'Download only from'),
        'download_domains_blacklist': QCoreApplication.translate('SettingsPage', 'Never download from'),
    }


def names_of_options_of_a_course() -> dict[str, str]:
    "As they stand in the window of a course"
    return {
        'overwrite_name_with': QCoreApplication.translate('CourseOptionsDialog', 'Own folder name'),
        'create_directory_structure': QCoreApplication.translate(
            'CourseOptionsDialog', 'Create a folder for each section'
        ),
        'excluded_sections': QCoreApplication.translate('CourseOptionsDialog', 'Sections'),
    }


def explain_unreadable_settings(keys: Collection[str]) -> str:
    "@param keys: Of config.json"
    names = [f'"{name}"' for key, name in names_of_settings().items() if key in keys]
    paragraphs = []
    if len(names) == 1:
        paragraphs.append(
            QCoreApplication.translate(
                'FailedScan',
                'Moodle-DL can not read your setting {name}, so nothing was downloaded. Probably the file with your'
                ' settings (config.json) was changed by hand. Open the settings, set it again there and save.',
            ).format(name=names[0])
        )
    elif names:
        paragraphs.append(
            QCoreApplication.translate(
                'FailedScan',
                'Moodle-DL can not read these settings: {names}. So nothing was downloaded. Probably the file with your'
                ' settings (config.json) was changed by hand. Open the settings, set them again there and save.',
            ).format(names=join_first_names(names))
        )
    if 'always_skip_files' in keys:
        paragraphs.append(
            QCoreApplication.translate(
                'FailedScan',
                'Moodle-DL can not read the list of files that you always skip, so nothing was downloaded. Open the'
                ' folder and correct "always_skip_files" in config.json, the file with your settings, with a text'
                ' editor. There must be a list of texts, like ["a", "b"]. If you do not know what it was, write [].'
                ' Then you can skip the files again.',
            )
        )
    if 'options_of_courses' in keys:
        paragraphs.append(
            QCoreApplication.translate(
                'FailedScan',
                'Moodle-DL can not read the options of your single courses, so nothing was downloaded. Open the folder'
                ' and correct "options_of_courses" in config.json, the file with your settings, with a text editor.'
                ' There must be an object in curly brackets. If you do not know what it was, write {}. Then all courses'
                ' have the usual options, without your own folder names and with all sections.',
            )
        )
    return '\n\n'.join(paragraphs)
