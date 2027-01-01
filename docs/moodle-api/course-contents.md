# Course contents

To get to the course content the function `core_course_get_contents` is used.

| Area | Name | Introduced in | Description |
| --- | --- | --- | --- |
| core_course | core_course_get_contents | 2.2 |	get course content (modules + web service file urls) |

### core_course_get_contents
> [Parameter](https://github.com/moodle/moodle/blob/a04309d40ed938112310691f382bcc17beff7ccc/course/externallib.php#L52)  
> [Funktion](https://github.com/moodle/moodle/blob/a04309d40ed938112310691f382bcc17beff7ccc/course/externallib.php#L86)   
> [Returns](https://github.com/moodle/moodle/blob/a04309d40ed938112310691f382bcc17beff7ccc/course/externallib.php#L424)  

A return can look as follows:

```
[
    {
        "id":323648,
        "name":"Allgemeines",
        "url":"https:\/\/moodle.uni.de\/m\/mod\/url\/view.php?id=949522", // on froum und url, but mostly only redirects to contents
        "visible":1,
        "summary":"",
        "summaryformat":1,
        "section":0,
        "hiddenbynumsections":0,
        "uservisible":true,
        "modules":[  
            {
                "id":949513,
                "name":"\n\n\nLiebe Studierende,\nwillkommen im Moodle-Kur...",
                "instance":109599,
                "description":"<div class=\"no-overflow\">HTML Description<\/div>",
                "visible":1,
                "uservisible":true,
                "visibleoncoursepage":1,
                "modicon":"https:\/\/moodle.uni.de\/m\/theme\/image.php\/boost_campus\/label\/1576236086\/icon",
                
                "modname":"label",      // Alternative: "forum", "url", "folder", "resource", "quiz"

                "modplural":"Textfelder",
                "indent":0,
                 "contents":[   // if "url" or "resource" or "folder"
	               { 
	                  "type":"url",
	                  "filename":"Webseite der Veranstaltung Netzsicherheit 1",
	                  "filepath":null,
	                  "filesize":0,
	                  "fileurl":"https:\/\/www.nds.uni.de\/teaching\/lectures\/664\/",		// the real url
	                  "timecreated":null,
	                  "timemodified":1411680382,
	                  "sortorder":null,
	                  "userid":null,
	                  "author":null,
	                  "license":null
	               },
	               { 
	                  "type":"file",
	                  "filename":"01_Grundlagen.pdf",
	                  "filepath":"\/",
	                  "filesize":3809147,
	                  "fileurl":"https:\/\/moodle.uni.de\/m\/webservice\/pluginfile.php\/1452961\/mod_resource\/content\/4\/01_Grundlagen.pdf?forcedownload=1",
	                  "timecreated":1571408009,
	                  "timemodified":1571408019,
	                  "sortorder":1,
	                  "mimetype":"application\/pdf",
	                  "isexternalfile":false,
	                  "userid":25394,
	                  "author":"Some Dude",
	                  "license":"allrightsreserved"
	               }
	               // contents
	             ]
            },
            {  // assign
               "id":1002989,
               "url":"https:\/\/moodle.uni.de\/m\/mod\/assign\/view.php?id=1002989",
               "name":"Dateiabgabe: Aufgabe 3",
               "instance":20670,
               "visible":1,
               "uservisible":true,
               "visibleoncoursepage":1,
               "modicon":"https:\/\/moodle.uni.de\/m\/theme\/image.php\/boost_campus\/assign\/1576236086\/icon",
               "modname":"assign",
               "modplural":"Aufgaben",
               "indent":1
            },...
            // Modules
        ]
    },
    //Sections
]
```

Files can now be downloaded by taking the URL from the `fileurl` parameter and appending the token to the URL. These are special URLs which can be reached with the help of the token without login.

## Subsections

Since Moodle 4.5, the activity `mod_subsection` puts a section into another one. Checked with Moodle 4.5.17 and 5.3.2, and the source of 6.0dev.

- `core_course_get_contents` lists a subsection as a section of its own, after the normal ones. Its `component` is `mod_subsection`, and `itemid` is the
  instance of the activity. Both are null for a normal section, and older versions do not send them.
- The section above it has an activity with the `modname` `subsection`. Its `customdata` is a JSON text like `{"sectionid":"162999"}` with the id of the
  subsection, and its `instance` is the `itemid`. After a broken restore, `customdata` can be empty or lack the id.
- Only for the user agent of the Moodle app, `name` has a tag around it: `<span class="course-mod_subsection">Exercises</span>`
  (`course/externallib.php`). The name inside is escaped like every other one (`&amp;`).
- If the section above is hidden or restricted, its `modules` are empty. The subsection is then not listed, or it has no activities either.
- With the option `excludemodules`, nothing tells in which section a subsection lies.
- Moodle allows only one level.

## Fields that can be empty

Which fields a healthy Moodle can leave empty (source of 2.2, 2.9, 3.5, 4.5 and 6.0dev): `id`, `name` and `modules` of a section and `id`, `name` and `modname` of an activity are always there and never null, but a
name can be an empty text. In `contents`, `filepath` is null for an activity `url`, and `fileurl` is null for the entry of the type `content` that describes a book or an IMS package.

In the `contents` of a book, the structure comes first and is the only entry in the folder `/`. Everything of a chapter is in `/<chapter id>/`. The page of each chapter has a `content` too, with its title
(`book_export_contents()` in `mod/book/lib.php`, source of 4.5 and 6.0dev).
