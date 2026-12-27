<?php
// Loaded by the config.php stub that tools/moodle_instance.py writes into the Moodle source.

unset($CFG);
global $CFG;
$CFG = new stdClass();

$CFG->dbtype    = 'pgsql';
$CFG->dblibrary = 'native';
$CFG->dbhost    = 'db';
$CFG->dbname    = 'moodle';
$CFG->dbuser    = 'moodle';
$CFG->dbpass    = 'moodle';
$CFG->prefix    = 'mdl_';

$CFG->wwwroot  = getenv('MOODLE_INSTANCE_WWWROOT');
$CFG->dataroot = '/var/www/moodledata';
$CFG->directorypermissions = 02777;

$CFG->noemailever    = true;
$CFG->noreplyaddress = 'noreply@example.com';
$CFG->site_is_public = false;
$CFG->timezone       = 'UTC';
$CFG->passwordpolicy = 0;
// Command line scripts report errors. The web answers like a production site, so recorded responses carry no
// debug fields.
$CFG->debug          = defined('CLI_SCRIPT') && CLI_SCRIPT ? E_ALL & ~E_DEPRECATED & ~E_NOTICE : 0;
$CFG->debugdisplay   = defined('CLI_SCRIPT') && CLI_SCRIPT ? 1 : 0;
