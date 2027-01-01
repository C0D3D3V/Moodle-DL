# Moodle web service API notes

Notes on the parts of the Moodle API that Moodle-DL uses, with real (anonymised) sample responses and
links into the Moodle source at the commit they were written against. For finding anything not covered
here, see [../references.md](../references.md): the component's `db/services.php`, its external classes,
and the Moodle app's services and prefetch handlers.

The links into the Moodle source point at old commits. Check the current code before you rely on a
parameter or a field, and update the page when you do.

## Basics

- [Web service functions](web-service-functions.md): how a call is made
- [Obtain a token](obtain-a-token.md)
- [Version numbers](version-numbers.md)
- [Site information](site-info.md)
- [File downloads](file-downloads.md): how to tell an error from a file
- [Session cookie](session-cookie.md)

## Courses

- [List of my courses](my-courses.md)
- [Search courses](search-courses.md)
- [Course contents](course-contents.md)

## Activities

- [Assignments](assignments.md)
- [Databases](databases.md)
- [Folders](folders.md)
- [Forums](forums.md)
- [IMS content packages](ims-packages.md)
- [Lessons](lessons.md)
- [LTI](lti.md)
- [Pages](pages.md)
- [PDF annotator (plugin)](pdfannotator.md)
- [Quizzes](quizzes.md)
- [Workshops](workshops.md)

## Local test sites

- [Test SSO without a CAS or OAuth2 server](test-sso-locally.md)
- [Get a private token without https](private-token-without-https.md)
