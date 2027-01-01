# IMS content packages

An IMS content package (`imscp`) is a zip file with web pages that Moodle unpacks. The student sees a table of contents and the pages.
Checked with Moodle 4.5.17 and 5.3.2.

## Files

`core_course_get_contents` lists everything in `contents` of the module (`imscp_export_contents()` in `mod/imscp/lib.php`):

- The first entry has the `type` `content` and the name `structure`. Its `content` is a JSON text with the table of contents, its `fileurl` is null:

```
[{"href": "shared/launchpage.html", "title": "Golf Explained", "level": 0, "subitems": []}]
```

- `href` is the path inside the package, or a whole address of another site. It is empty for a heading. Without a readable manifest,
  `content` is no list.
- Each other entry is a file with the `type` `file`. `filepath` is its folder in the package.
- The package has its revision in the address of each file: `<context id>/mod_imscp/content/<revision>/<path>`.
- Moodle also lists `imsmanifest.xml` to students, but refuses to send it (`imscp_pluginfile()`). The Moodle app leaves it out too.

Each save of the settings unpacks the package again, also if the teacher only changed the name (`imscp_update_instance()`). Then all files have a
new address and a new time. Nothing in the answer tells whether their content is the same.

## Intro

`mod_imscp_get_imscps_by_courses` (since 3.0) has the intro and its files. Students do not get the structure and the revision from it.

Do not call `mod_imscp_view_imscp`: it logs a view.
