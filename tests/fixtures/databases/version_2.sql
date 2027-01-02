BEGIN TRANSACTION;
CREATE TABLE files (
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
            time_stamp integer NOT NULL,
            modified integer DEFAULT 0 NOT NULL,
            deleted integer DEFAULT 0 NOT NULL,
            notified integer DEFAULT 0 NOT NULL
            , hash text NULL, moved integer DEFAULT 0 NOT NULL);
INSERT INTO "files" VALUES(101,'Analysis',1,'Übung "1"','It''s a sheet','/','sheet.pdf','https://moodle.example.org/pluginfile.php/1/mod_resource/content/1/sheet.pdf',1001,1600000001,'resource','file','0','/home/student/moodle/Analysis/sheet.pdf',1600001001,0,0,0,NULL,0);
INSERT INTO "files" VALUES(101,'Analysis',2,'Übung "1"','It''s a sheet','/','grüße.html','https://moodle.example.org/pluginfile.php/2/mod_resource/content/1/grüße.html',1002,1600000002,'resource','description','0','/home/student/moodle/Analysis/grüße.html',1600001002,0,0,0,'abc123',0);
INSERT INTO "files" VALUES(102,2024,3,'Übung "1"','It''s a sheet','/','plan.pdf','https://moodle.example.org/pluginfile.php/3/mod_resource/content/1/plan.pdf',1003,1600000003,'resource','file','0','/home/student/moodle/2024/plan.pdf',1600001003,0,0,0,NULL,0);
INSERT INTO "files" VALUES(101,'Analysis',4,'Übung "1"','It''s a sheet','/','gone.pdf','https://moodle.example.org/pluginfile.php/4/mod_resource/content/1/gone.pdf',1004,1600000004,'resource','file','0','/home/student/moodle/Analysis/gone.pdf',1600001004,0,1,0,NULL,0);
INSERT INTO "files" VALUES(101,'Analysis',5,'Übung "1"','It''s a sheet','/','changed.pdf','https://moodle.example.org/pluginfile.php/5/mod_resource/content/1/changed.pdf',2000,1600005000,'resource','file','0','/home/student/moodle/Analysis/changed.pdf',1600006000,1,0,0,NULL,0);
CREATE INDEX idx_module_id
            ON files (module_id);
CREATE INDEX idx_course_id
            ON files (course_id);
PRAGMA user_version = 2;
COMMIT;
