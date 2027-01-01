# Use cookies when downloading

If you need a cookie to download various Moodle internal links, you can have one generated automatically. All you need to do is set `download_also_with_cookie` to `true` in the `config.json`.
If this is enabled, a `Cookies.txt` file will be created which always contains a valid Moodle cookie for you.

The cookie is only used to download files. Links to Moodle pages (for example another activity) are skipped, because
opening such a page is logged as a view and can mark the activity as completed.

## Videos that can only be downloaded by logging a view

Some videos are only available through the page of their activity. Each kind has its own option, and all of them are
off by default:

| Option in `config.json` | Downloads |
|---|---|
| `download_lti_and_log_view` | videos of external tools (LTI), for example Opencast |
| `download_kalvidres_and_log_view` | Kaltura videos |
| `download_helixmedia_and_log_view` | Helix Media videos |

> **Teachers see a view, and the activity may count as completed.** This is logged as if you had opened the activity
> yourself.

- You can also set the options [in the GUI](gui.md#what-teachers-see-a-view-means) (Courses, What to download) and with `moodle-dl --config`.
- They need a private token (`moodle-dl --new-token`), but not `download_also_with_cookie`.
- The page is opened only for the first download of an activity, never again by a later run. This also holds if the
  download failed. To try again, remove the activity from the database with `moodle-dl --manage-database`, or under
  [Missing files](gui.md#missing-files) in the GUI. Both list it only while its option is on. Each try can log another view.
- If only some videos of an activity could be downloaded, it is not listed under Missing files. Move its finished videos
  to another folder first, then remove the activity as described above.
- If `video_passwords` lists several passwords for the domain of your Moodle, only the first one is used.
- If an option is off, the log names the activities that were skipped.

## Submissions and lessons

`download_submissions` and `download_lessons` do not need a cookie, but Moodle logs a view here too: that you looked at
the feedback of an assignment, or at a page of a lesson. Both options are off by default.

> **Teachers see a view, and the activity may count as completed.**

- Moodle-DL remembers what it read and asks again only when Moodle reports a change of the activity, for example a new
  grade or a corrected page. A run without changes logs nothing.
- If something changed less than a minute before a run, the next run reads it again. If the server does not send its
  time, which is rare, this holds for a day.
- A graded assignment and a group assignment without visible feedback are asked on every run, because Moodle does not
  report when a teacher shows a hidden grade. Moodle logs a view only when there is feedback to see.
- Not noticed until something else changes: feedback without a grade that was hidden and is shown later, and files that
  another member of your group changes after you got feedback.
- From Moodle 5.1 on, Moodle also logs each download of a file that a teacher attached to the feedback. Moodle-DL
  downloads such a file once, and again if it changes or if the teacher hides the feedback and shows it again.
- What Moodle-DL remembers is stored in `moodle_state.db`: **texts of your submissions, feedback, grades and lesson
  pages.** This also holds if `download_descriptions` is off and these texts are not in the download folder. Remember
  that before you share this file. Answers that were not used for a year are removed.
- If your Moodle can not say whether an activity changed (before Moodle 3.2, or if the site does not allow the question),
  it is read only once, and later feedback does not arrive. The log then lists the ids of these activities.

### Lesson pages you have not reached yet

A lesson is a series of pages, and Moodle often shows the next one only after you answered a question. Say you started a
lesson with 10 pages and stopped at page 4.

- **Default:** only the pages you have reached are saved. The others follow with the next run after you went on. Moodle
  does not record that you opened the first page or a page behind a question, so such a page arrives when you have
  answered or left it. The same holds for questions that Moodle shows in random order.
- **`download_all_lesson_pages`:** all 10 pages are saved, so your archive is complete. But teachers then see views of
  pages you never opened, and these pages can give away answers to questions you have not worked on yet.

Lessons you never started are not saved either way. If an older version of Moodle-DL already saved a whole lesson, it
stays as it is, also if the teacher corrects a page. It is updated again when you have reached all pages, or with
`download_all_lesson_pages`.

### Your answers and the feedback

Next to the lesson, a page with the ending `(feedback)` has your answers in all attempts and the feedback to them. Reading it
logs no view. It has only what the lesson shows you:

- The comment of a teacher to an essay arrives after the teacher has sent it to you, which is a step of its own after grading.
- If the lesson does not show whether an answer is right, feedback without any formatting is left out, because it can not be told
  from the standard text "That's the correct answer".
- If the lesson was already closed when Moodle-DL saved this page for the first time, the standard texts "That's the correct answer" and "That's
  the wrong answer" are missing, because Moodle does not say then whether the lesson shows them. They arrive if the lesson opens again.
- If you chose several answers to one question, Moodle gives only the feedback to the first one. Of questions with pairs, it gives
  only the standard text.
- While you still work on a lesson, each run that finds new answers replaces this page and keeps the one from before as an old
  version, usually with the ending `_old`.
- Formulas appear as their source text, because a saved page runs no scripts.

## Exams with the Safe Exam Browser

If a course has an exam that needs the Safe Exam Browser, Moodle writes "access prevented" into the log of the course when Moodle-DL reads the list of
quizzes. Teachers can see this entry with your name, as if you had tried to open the exam without that browser: once for each such exam when Moodle-DL reads
the course for the first time, and again after a quiz of the course was added, changed or removed.

- A run without such a change, also one that downloads your finished attempts, causes no entry. A [full sync](full-sync.md) always does.
- There is no option for this, because the introductions of all quizzes come with this list. To avoid it, leave the course out.
- With `download_open_quiz_attempts`, Moodle writes two more of these entries when Moodle-DL asks why a quiz can not be opened. It asks about one such exam of each
  course, when the exam is new and again after a teacher changed it. That an exam opens or closes by its date causes no entry.
  If your Moodle fails to answer this question, Moodle-DL asks again after each change of the course, and otherwise at most once a day, with up to two entries each time.
- Some changes only arrive with a full sync if the course has a quiz that you can not open at the moment (not open yet, already closed, or with the Safe
  Exam Browser): a new quiz in a section that your teacher hid, and a changed introduction if your Moodle can not say whether a quiz changed.
- The introductions of these courses are stored in `moodle_state.db`, also if `download_descriptions` is off.

## Your own cookies

If you would like to set a cookie for other sites you can extend this `Cookies.txt` or create your own.
A logout, or a login as somebody else, removes only the cookies from it that your browser would send to your Moodle.

The `Cookies.txt` file has the following scheme, it is very sensitive to wrong spaces:
```
# Netscape HTTP Cookie File
# http://curl.haxx.se/rfc/cookie_spec.html
# This is a generated file!  Do not edit.

school.moodledemo.net	FALSE	/	FALSE	2147483647	MoodleSession	2fe47f655acfb2fafcdbc790250cf631
.youtube.com	TRUE	/	FALSE	1608374433	PREF	f1=50000000&f6=8&hl=en
.youtube.com	TRUE	/	TRUE	1618742306	VISITOR_INFO1_LIVE	rSGqcM_O-uQ

```
A line that Moodle-DL can not read is skipped, and the log names its number. If `download_also_with_cookie` is on, Moodle-DL saves the file again after each check of the cookies: skipped lines and your own comments are then removed. If the whole file can not be read, it stays as it is and the downloads run without cookies.

If you set the expiration date to `2147483647` the cookie will only expire if the server deletes the cookie.


If you do not know how to create such a file, have a look here:
https://github.com/ytdl-org/yt-dlp/blob/master/README.md#how-do-i-pass-cookies-to-yt-dlp
