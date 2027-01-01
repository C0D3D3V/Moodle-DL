# PDF annotator (plugin)

In an activity of the plugin [pdfannotator](https://github.com/rwthmoodle/moodle-mod_pdfannotator), students read a PDF and ask questions in it.
Checked with its release 1.5.9 in Moodle 4.5.17. The functions below are the same since the first public version of 2020.

## The PDF

`core_course_get_contents` lists the PDF in `contents`, like the file of a `resource` (`pdfannotator_export_contents()` in `lib.php`), but only if the
teacher allows to save it. This is the setting "Give participants access to the PDF?" of the activity. It is off unless the teacher or the site turns it on.

| Setting | `contents` |
| --- | --- |
| on | one file |
| off | an empty list |
| the student can not open the activity | the field is missing |

If it is off, no web service function tells a student the name of the PDF. Only the page of the activity has it, and that page logs a view.

## Why `core_files_get_files` does not help

`core_files_get_files` shows the file browser of Moodle. It logs nothing, but it asks the function `*_get_file_info()` of the activity, and most of them, also that of this plugin,
need the capability `moodle/course:managefiles`. A student gets an empty list, a teacher gets the PDF, also one that students may not save:

| Activity | Student | Teacher |
| --- | --- | --- |
| `pdfannotator`, saving allowed | empty | the PDF |
| `pdfannotator`, saving not allowed | empty | the PDF |
| `imscp` | empty | the package |

So it is no way to find the files of unknown plugins either: the activities of Moodle that answer a student, like `folder` and `book`, have better functions.
A plugin that wants to give files to apps lists them in `contents`.
