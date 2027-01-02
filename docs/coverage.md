# Content coverage

> **Last reviewed:** 2026-10-23 · **Last updated:** 2027-01-01 · **Change:** COV-05: subsections are done; COV-16 and COV-60: IMS packages and the PDF of pdfannotator; COV-23, COV-24: quiz reviews and lessons are complete · **Target:** everything a student can see in Moodle 4.5 LTS to 5.x

Every kind of content a student can see in a Moodle course, one row each, with what Moodle-DL does
with it today. This is the "parity" list: the goal is that every row is **done** and **verified**.

- **Status:** done (downloaded completely), partial (some parts, or only through a workaround such as
  yt-dlp or a cookie), missing (planned in the named ticket), won't do (decided against, the reason is in
  the row), n/a (nothing for a student to keep).
- The rows come from a walk through every standard plugin of Moodle 4.5 and 5.x, the Moodle app addons
  and the most installed third party plugins (T-000, 2026-10-23).
- **Verified:** a test proves the row against a Moodle response. Today only rows covered by the fake
  site tests count; the real Moodle oracle (T-007) will verify rows against real Moodle versions.
- Ticket ids (`T-...`) are local plan tickets, `#n` are GitHub issues.

## Headline numbers

| | Value | Kind |
|---|---|---|
| Content breadth | 22 of 61 rows done, 11 partial, 28 missing: ~45 % (partial counts half; 4 won't do and 1 n/a rows not counted) | measured: rows below; the drop from 46 % comes from 16 new rows, not from a regression |
| Verified | 6 of 61 rows (COV-01 enrolled courses, COV-03 section folders, COV-05 subsections, COV-10 files, COV-23 quiz attempts, COV-24 lessons) | measured: tests in `tests/core`, `tests/cli`, `tests/gui` |

## Course structure

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-01 | Courses the student is enrolled in | done | `core_enrol_get_users_courses`, whitelist or blacklist; verified | |
| COV-02 | Public courses (not enrolled) | partial | found by name, address or number in the window and with `--add-public-course`, checked before they are saved; no browsing of categories, and no adding of many at once; a course that fails is left out alone and told once | T-026, #236 |
| COV-03 | Sections and their names, as folders | done | `core_course_get_contents`; verified | |
| COV-04 | Section summaries and their embedded files | done | `section_summary` descriptions with `download_descriptions`; embedded files with this option or `download_links_in_descriptions` (tests, and Moodle 4.5 and 5.3); a file that Moodle does not have, or that is above `max_file_size`, is skipped and tried again in each run; a picture replaced under the same name is not noticed | |
| COV-05 | Subsections (`mod_subsection`, Moodle 4.5+) | done | a folder inside that of the section above, as on the course page (`subsections.py`); an archive of an older version moves in the next sync (tests, and Moodle 4.5 and 5.3); verified | #252 |
| COV-06 | Order of sections and activities | missing | names only; the order on the course page is lost | T-012, #217 |
| COV-07 | Course categories as folders | missing | | T-012, #65 |
| COV-08 | Course summary and overview files (course image, summary attachments) | missing | not requested from `core_course_get_courses_by_field` | T-017 |
| COV-09 | Restricted or hidden activities shown to the student | partial | listed when Moodle returns them; `availabilityinfo` and `uservisible` are thrown away; decided: keep them and write a note for locked modules | T-039 |
| COV-17 | Stealth activities (available, not shown on the course page) | partial | `includestealthmodules` is not passed, so stealth resources are missed; mod providers catch some | T-039 |
| COV-18 | Activity dates and restriction text | missing | `dates` and `availabilityinfo` of `core_course_get_contents` | T-039 |

## Resources

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-10 | File (`resource`) | done | module contents; verified | |
| COV-11 | Folder (`folder`) incl. subfolders | done | `mod_folder_get_folders_by_courses` + contents | |
| COV-12 | URL (`url`) | done | link shortcut; target downloaded with `download_linked_files` | |
| COV-13 | Page (`page`) with its files | done | `mod_page_get_pages_by_courses`, HTML file that shows the local copies of its files (tests, and Moodle 4.5 in a browser without network); each file arrives once, also files of other activities that the page shows | |
| COV-14 | Book (`book`) with chapters and files | done | `mod_book_get_books_by_courses`, optional | |
| COV-15 | Text and media area (`label`) | partial | as description file with its embedded files; identical labels are downloaded again on every run | T-011, #206 |
| COV-16 | IMS content package (`imscp`) | done | `download_ims_packages`, on by default; module contents, and `mod_imscp_get_imscps_by_courses` for the intro if descriptions or their links are wanted: the folder of the package with a table of contents (tests, and Moodle 4.5 and 5.3); [ims-packages.md](moodle-api/ims-packages.md) | |

## Activities

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-20 | Assignment: description and attachments | done | `mod_assign_get_assignments` | |
| COV-21 | Assignment: own submissions, feedback files, grade and comments | done | `mod_assign_get_submission_status`, optional | |
| COV-22 | Forum: posts and attachments | partial | optional, with pictures in the text; `--full-sync` fetches what older versions missed; new posts are found whatever discussions are pinned, starred or scheduled; answers in question and answer forums arrive when they become visible; a discussion or a forum that Moodle does not send costs only itself, and its posts arrive when Moodle sends them again; a post edited while its discussion is broken needs a full sync | T-005, #240 |
| COV-23 | Quiz: own attempts with review | done | `mod_quiz_get_attempt_review` as HTML that opens offline, with the files of the student's answers, all pictures and all feedback the teacher shows, also what the teacher shows later; formulas stay as source text, and pictures and videos of other websites load from there; verified; an open attempt arrives when it is finished, or with an option of its own ([quizzes.md](moodle-api/quizzes.md)) | |
| COV-24 | Lesson: pages and own attempts | done | pages the student has reached, all with an option; the answers of all attempts with their feedback ([lessons.md](moodle-api/lessons.md)); formulas stay as source text; verified | #148 |
| COV-25 | Workshop: instructions, own submissions, assessments | done | `mod_workshop_*`, optional | |
| COV-26 | Database (`data`): entries and files | done | `mod_data_get_entries`, optional | |
| COV-27 | Glossary: entries and attachments | missing | | T-014 |
| COV-28 | Wiki: pages and files | missing | | T-014 |
| COV-29 | H5P activity (`h5pactivity`) | missing | package and media not downloaded | T-015, #223 |
| COV-30 | SCORM package | missing | | T-015 |
| COV-31 | BigBlueButton recordings | partial | only with a program the user installs and names in `external_file_downloaders` (for example `bbb-dl`); its files end up in the folder of the link | T-016 |
| COV-32 | External tool (LTI): Kaltura, Helix, Opencast | partial | opt in per activity type (`download_<mod>_and_log_view`), because the page logs a view; opened once per activity; yt-dlp extractors; Opencast flow verified, Kaltura and Helix only up to the request | T-062, T-016 |
| COV-33 | External tool (LTI): other tools | missing | logged as unhandled | T-016 |
| COV-34 | Choice: own answer and published results | missing | `mod_choice_get_choice_options`, `get_choice_results`; low value | T-055 |
| COV-35 | Chat logs (removed in Moodle 5.0) | missing | `mod_chat_get_session_messages`, only for sites before 5.0; the data disappears on upgrade | T-056 |
| COV-36 | Feedback: own answers and published analysis | missing | `mod_feedback_get_finished_responses`, `get_analysis`; low value | T-055 |
| COV-37 | Survey (removed in Moodle 5.0) | n/a | description only; no web service returns the student's own answers | |

## Course and site level

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-40 | Calendar events and deadlines | done | `core_calendar_get_calendar_events`, optional; the times are those of the Moodle (`tool_mobile_get_config`); `--full-sync` fetches events that were added for an earlier date | |
| COV-41 | Grades (course grade report, overview) | missing | | T-017, #221 |
| COV-42 | Activity completion state | missing | | T-017 |
| COV-43 | Course blocks (HTML, Panopto, ...) | missing | | T-017, #235 |
| COV-44 | The student's private files | missing | | T-017 |
| COV-45 | Badges | missing | `core_badges_get_user_badges`; certificates are COV-66 | T-053 |
| COV-46 | Notifications and personal messages | won't do | notifications repeat course events that are archived anyway; messages hold other people's data, a maintainer decision (T-000 recommends no, at most an explicit opt in) | |
| COV-47 | Course completion status and criteria | missing | `core_completion_get_course_completion_status` | T-017 |
| COV-48 | Competencies and learning plans | won't do | rarely used; every `core_competency_*_viewed` logs; revisit on user request | |
| COV-49 | Blog entries | won't do | rarely used; `core_blog_view_entries` logs; revisit on user request | |

## Embedded and external content

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-50 | Files linked in descriptions | done | `download_links_in_descriptions`, optional | |
| COV-51 | External files and videos (YouTube and others) | done | yt-dlp, domain whitelist and blacklist | |
| COV-52 | Cloud shares: Google Drive, SharePoint, OneDrive, ownCloud, Nextcloud | done | extractors in `downloader/extractors` | |
| COV-53 | Echo360, Opencast | done | extractors | |
| COV-54 | Password protected external links | done | `video_passwords` | |
| COV-55 | Embedded videos in pages and descriptions | missing | external players, H5P content in an `iframe`, addresses in `srcset` or `style`; videos stored in Moodle arrive as embedded files (COV-04, COV-13) | T-018, #147 |
| COV-56 | Links behind Microsoft Safe Links | missing | HTTP 500 | T-018, #243 |
| COV-57 | Hosts that need legacy TLS renegotiation | partial | Moodle files yes, yt-dlp no | T-018, #232 |
| COV-58 | Moodle links inside descriptions (to other activities) | partial | links to pages are skipped, because opening them logs a view; files of Moodle are downloaded with the token like embedded files; the few other files, like formulas as pictures, need the cookie option | T-018, #149 |
| COV-59 | Panopto | missing | the block gives only a placeholder through `core_block_get_course_blocks` | T-060, #235 |

## Third party activity plugins

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-60 | `pdfannotator` | partial | the PDF, from the module contents, if the teacher allows to save it (tests, and the plugin 1.5.9 in Moodle 4.5); otherwise the log names it; questions and comments are missing; [pdfannotator.md](moodle-api/pdfannotator.md) | T-016, #239 |
| COV-61 | `videolecture` | missing | | T-016, #238 |
| COV-62 | `moodecvideo`, `akarifolder` | partial | index page or file list | T-016 |
| COV-63 | Plugins with mobile support (site plugins) | missing | `tool_mobile_get_content`, only with a per plugin allow list (some handlers write) | T-016 |
| COV-64 | Site home content and site announcements | missing | `core_course_get_contents` for the site course | T-057 |
| COV-65 | Dashboard blocks | missing | `core_block_get_dashboard_blocks`; low value | T-017 |
| COV-66 | Certificates (`mod_customcert`, 32k sites) | missing | mobile view; only certificates already issued | T-053 |
| COV-67 | Interactive content of the H5P plugin (`mod_hvp`, 27k sites) | missing | its mobile view writes; spike first | T-054 |
| COV-68 | `mod_attendance`, `mod_questionnaire`, `mod_checklist`, `mod_zoom` | missing | through the site plugin allow list | T-016 |
| COV-69 | `mod_scheduler`, `mod_board`, `mod_game`, `mod_studentquiz` | won't do | no mobile support, most sites do not expose their functions, low value | |

## Sync quality

Not content kinds, but they decide whether "everything" arrives reliably.

| Id | Property | Status | Ticket |
|---|---|---|---|
| COV-90 | Second run downloads nothing | done (verified for files) | T-011 for labels |
| COV-91 | Moved and renamed items are detected | partial: moved files (T-064) and renamed activities with their texts; texts after a move to another section are open | T-011, #186 |
| COV-92 | Size known before download | partial (Moodle files only) | T-013, #209 |
| COV-93 | Incremental check instead of full rescan | missing | T-034 |
| COV-94 | No request logs a view or completes an activity | partial: no page request logs a view (verified: every request of a sync against the fake site, and the event log and completion table of a real Moodle 4.5 and 5.3; exceptions: the opt in of COV-32, and submissions and lessons, off by default, which log one again only after a change; Moodle 5.1 and later also log the download of a feedback file). Missing: a check of all web service functions | T-004 |

## Revision history

| Date | Change |
|---|---|
| 2027-01-01 | COV-91: a renamed activity takes its files along, checked with Moodle 4.5 and 5.3; the breadth numbers do not change |
| 2027-01-01 | COV-23, COV-24 done: pictures and feedback of quiz reviews and lessons, readable offline, checked with Moodle 4.5 and 5.3; breadth from ~43 % to ~45 % |
| 2026-12-31 | COV-23: files of the student's answers and given up attempts arrive, checked with Moodle 4.5 and 5.3; the breadth numbers do not change |
| 2026-12-27 | COV-10: an error that Moodle sends instead of a file is a failure and no longer saved, checked with Moodle 4.5 and 5.3; the breadth numbers do not change |
| 2026-12-27 | COV-04, COV-13, COV-15, COV-22, COV-58: files embedded in texts are downloaded once, on every site; the breadth numbers do not change |
| 2026-12-27 | COV-91: a moved file moves once on disk, checked with Moodle 4.5 and 5.3; the breadth numbers do not change |
| 2026-12-27 | COV-13: saved pages show their downloaded files offline; the breadth numbers do not change |
| 2026-12-27 | COV-94 still partial: submissions and lessons log a view again only after a change of the activity |
| 2026-12-27 | COV-94 partial: no page request logs a view, two web service functions still do; COV-32 is an opt in per activity type; COV-58 corrected |
| 2026-10-16 | First assessment from the code and the open GitHub issues. |
| 2026-10-23 | T-000: every open row decided; 16 rows added from the walk through Moodle 4.5 and 5.x, the Moodle app and third party plugins; pdfannotator corrected to missing. |
