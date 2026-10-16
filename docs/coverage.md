# Content coverage

> **Last reviewed:** 2026-10-16 · **Last updated:** 2026-10-16 · **Change:** first assessment · **Target:** everything a student can see in Moodle 4.5 LTS to 5.x

Every kind of content a student can see in a Moodle course, one row each, with what Moodle-DL does
with it today. This is the "parity" list: the goal is that every row is **done** and **verified**.

- **Status:** done (downloaded completely), partial (some parts, or only through a workaround such as
  yt-dlp or a cookie), missing, n/a (nothing for a student to keep).
- **Verified:** a test proves the row against a Moodle response. Today only rows covered by the fake
  site tests count; the real Moodle oracle (T-007) will verify rows against real Moodle versions.
- Ticket ids (`T-...`) are local plan tickets, `#n` are GitHub issues.

## Headline numbers

| | Value | Kind |
|---|---|---|
| Content breadth | 18 of 53 rows done, 13 partial, 22 missing: ~46 % (partial counts half) | measured: rows below |
| Verified | 3 of 53 rows (COV-01 enrolled courses, COV-03 section folders, COV-10 files) | measured: tests in `tests/core`, `tests/cli`, `tests/gui` |

## Course structure

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-01 | Courses the student is enrolled in | done | `core_enrol_get_users_courses`, whitelist or blacklist; verified | |
| COV-02 | Public courses (not enrolled) | partial | `download_public_course_ids` by id only; no search by name or category | T-026, #236 |
| COV-03 | Sections and their names, as folders | done | `core_course_get_contents`; verified | |
| COV-04 | Section summaries and their embedded files | done | `section_summary` descriptions | |
| COV-05 | Subsections (`mod_subsection`, Moodle 4.5+) | partial | folder names contain raw HTML and land in the course root | T-012, #252 |
| COV-06 | Order of sections and activities | missing | names only; the order on the course page is lost | T-012, #217 |
| COV-07 | Course categories as folders | missing | | T-012, #65 |
| COV-08 | Course summary and overview files (course image, summary attachments) | missing | not requested from `core_course_get_courses_by_field` | T-017 |
| COV-09 | Restricted or hidden activities shown to the student | partial | listed when Moodle returns them; no availability info is kept | T-000 |

## Resources

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-10 | File (`resource`) | done | module contents; verified | |
| COV-11 | Folder (`folder`) incl. subfolders | done | `mod_folder_get_folders_by_courses` + contents | |
| COV-12 | URL (`url`) | done | link shortcut; target downloaded with `download_linked_files` | |
| COV-13 | Page (`page`) with its files | done | `mod_page_get_pages_by_courses`, HTML file | |
| COV-14 | Book (`book`) with chapters and files | done | `mod_book_get_books_by_courses`, optional | |
| COV-15 | Text and media area (`label`) | partial | as description file; identical labels are downloaded again on every run | T-011, #206 |
| COV-16 | IMS content package (`imscp`) | missing | | T-015 |

## Activities

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-20 | Assignment: description and attachments | done | `mod_assign_get_assignments` | |
| COV-21 | Assignment: own submissions, feedback files, grade and comments | done | `mod_assign_get_submission_status`, optional | |
| COV-22 | Forum: posts and attachments | partial | optional; one broken discussion aborts the forum load | T-005, #240 |
| COV-23 | Quiz: own attempts with review | partial | `mod_quiz_get_attempt_review` as HTML; question media not checked | T-019 |
| COV-24 | Lesson: pages and own attempts | partial | content pages; feedback missing | T-019, #148 |
| COV-25 | Workshop: instructions, own submissions, assessments | done | `mod_workshop_*`, optional | |
| COV-26 | Database (`data`): entries and files | done | `mod_data_get_entries`, optional | |
| COV-27 | Glossary: entries and attachments | missing | | T-014 |
| COV-28 | Wiki: pages and files | missing | | T-014 |
| COV-29 | H5P activity (`h5pactivity`) | missing | package and media not downloaded | T-015, #223 |
| COV-30 | SCORM package | missing | | T-015 |
| COV-31 | BigBlueButton recordings | partial | only through `external_file_downloaders` (for example `bbb-dl`) | T-016 |
| COV-32 | External tool (LTI): Kaltura, Helix, Opencast | partial | cookie mods through yt-dlp extractors | T-016 |
| COV-33 | External tool (LTI): other tools | missing | logged as unhandled | T-016 |
| COV-34 | Choice, feedback, survey: own answers | missing | low value, decided in T-000 | T-000 |
| COV-35 | Chat logs (removed in Moodle 5.0) | missing | | T-000 |

## Course and site level

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-40 | Calendar events and deadlines | done | `core_calendar_get_calendar_events`, optional | |
| COV-41 | Grades (course grade report, overview) | missing | | T-017, #221 |
| COV-42 | Activity completion state | missing | | T-017 |
| COV-43 | Course blocks (HTML, Panopto, ...) | missing | | T-017, #235 |
| COV-44 | The student's private files | missing | | T-017 |
| COV-45 | Badges and certificates | missing | | T-000 |
| COV-46 | Notifications and messages | missing | privacy sensitive, decided in T-000 | T-000 |

## Embedded and external content

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-50 | Files linked in descriptions | done | `download_links_in_descriptions`, optional | |
| COV-51 | External files and videos (YouTube and others) | done | yt-dlp, domain whitelist and blacklist | |
| COV-52 | Cloud shares: Google Drive, SharePoint, OneDrive, ownCloud, Nextcloud | done | extractors in `downloader/extractors` | |
| COV-53 | Echo360, Opencast | done | extractors | |
| COV-54 | Password protected external links | done | `video_passwords` | |
| COV-55 | Embedded videos in pages and descriptions | missing | | T-018, #147 |
| COV-56 | Links behind Microsoft Safe Links | missing | HTTP 500 | T-018, #243 |
| COV-57 | Hosts that need legacy TLS renegotiation | partial | Moodle files yes, yt-dlp no | T-018, #232 |
| COV-58 | Moodle links inside descriptions (to other activities) | partial | downloaded with cookies only | T-018, #149 |
| COV-59 | Panopto | missing | | T-017, #235 |

## Third party activity plugins

| Id | Content | Status | How / evidence | Ticket |
|---|---|---|---|---|
| COV-60 | `pdfannotator` | partial | treated like a resource; user report says files are missed, unverified | T-016, #239 |
| COV-61 | `videolecture` | missing | | T-016, #238 |
| COV-62 | `moodecvideo`, `akarifolder` | partial | index page or file list | T-016 |
| COV-63 | Plugins with mobile support (site plugins) | missing | `tool_mobile_get_content` gives a generic path | T-016 |

## Sync quality

Not content kinds, but they decide whether "everything" arrives reliably.

| Id | Property | Status | Ticket |
|---|---|---|---|
| COV-90 | Second run downloads nothing | done (verified for files) | T-011 for labels |
| COV-91 | Moved and renamed items are detected | partial | T-011, #186 |
| COV-92 | Size known before download | partial (Moodle files only) | T-013, #209 |
| COV-93 | Incremental check instead of full rescan | missing | T-034 |

## Revision history

| Date | Change |
|---|---|
| 2026-10-16 | First assessment from the code and the open GitHub issues. |
