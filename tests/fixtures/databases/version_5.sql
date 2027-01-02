BEGIN TRANSACTION;
CREATE TABLE files (
                file_id INTEGER PRIMARY KEY AUTOINCREMENT,
                course_id integer NOT NULL,
                course_fullname integer NOT NULL,
                module_id integer NOT NULL,
                section_name text NOT NULL,
                module_name text NOT NULL,
                content_filepath text NOT NULL,
                content_filename text NOT NULL,
                content_fileurl text NOT NULL,
                content_filesize integer NOT NULL,
                content_timemodified integer NOT NULL,
                module_modname text NOT NULL,
                content_type text NOT NULL,
                content_isexternalfile text NOT NULL,
                saved_to text NOT NULL,
                hash text NULL,
                time_stamp integer NOT NULL,
                old_file_id integer NULL,
                modified integer DEFAULT 0 NOT NULL,
                moved integer DEFAULT 0 NOT NULL,
                deleted integer DEFAULT 0 NOT NULL,
                notified integer DEFAULT 0 NOT NULL
                , section_id integer DEFAULT 0 NOT NULL);
INSERT INTO "files" VALUES(1,101,'Analysis',1,'Übung "1"','It''s a sheet','/','sheet.pdf','https://moodle.example.org/pluginfile.php/1/mod_resource/content/1/sheet.pdf',1001,1600000001,'resource','file','0','/home/student/moodle/Analysis/sheet.pdf',NULL,1600001001,NULL,0,0,0,0,11);
INSERT INTO "files" VALUES(2,101,'Analysis',2,'Übung "1"','It''s a sheet','/','grüße.html','https://moodle.example.org/pluginfile.php/2/mod_resource/content/1/grüße.html',1002,1600000002,'resource','description','0','/home/student/moodle/Analysis/grüße.html','abc123',1600001002,NULL,0,0,0,0,11);
INSERT INTO "files" VALUES(3,102,2024,3,'Übung "1"','It''s a sheet','/','plan.pdf','https://moodle.example.org/pluginfile.php/3/mod_resource/content/1/plan.pdf',1003,1600000003,'resource','file','0','/home/student/moodle/2024/plan.pdf',NULL,1600001003,NULL,0,0,0,0,11);
INSERT INTO "files" VALUES(4,101,'Analysis',4,'Übung "1"','It''s a sheet','/','gone.pdf','https://moodle.example.org/pluginfile.php/4/mod_resource/content/1/gone.pdf',1004,1600000004,'resource','file','0','/home/student/moodle/Analysis/gone.pdf',NULL,1600001004,NULL,0,0,1,0,11);
INSERT INTO "files" VALUES(5,101,'Analysis',5,'Übung "1"','It''s a sheet','/','changed.pdf','https://moodle.example.org/pluginfile.php/5/mod_resource/content/1/changed.pdf',1005,1600000005,'resource','file','0','/home/student/moodle/Analysis/changed_old.pdf',NULL,1600001005,NULL,1,0,0,0,11);
INSERT INTO "files" VALUES(6,101,'Analysis',5,'Übung "1"','It''s a sheet','/','changed.pdf','https://moodle.example.org/pluginfile.php/5/mod_resource/content/1/changed.pdf',2000,1600005000,'resource','file','0','/home/student/moodle/Analysis/changed.pdf',NULL,1600006000,5,0,0,0,1,11);
INSERT INTO "files" VALUES(7,101,'Analysis',6,'Übung "1"','It''s a sheet','/','moved.pdf','https://moodle.example.org/pluginfile.php/6/mod_resource/content/1/moved.pdf',1006,1600000006,'resource','file','0','/home/student/moodle/Analysis/moved.pdf',NULL,1600001006,NULL,0,1,0,0,11);
INSERT INTO "files" VALUES(8,101,'Analysis',6,'Week 2','It''s a sheet','/','moved.pdf','https://moodle.example.org/pluginfile.php/6/mod_resource/content/1/moved.pdf',1006,1600000006,'resource','file','0','/home/student/moodle/Analysis/moved.pdf',NULL,1600001006,7,0,0,0,1,11);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('files',8);
PRAGMA user_version = 5;
COMMIT;
