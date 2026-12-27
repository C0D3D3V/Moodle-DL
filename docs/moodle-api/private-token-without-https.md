# Get a private token without https

Moodle gives out the private token (`login/token.php`) and the autologin key
(`tool_mobile_get_autologin_key`) only over https. The local test instance needs no change to Moodle for this:

```sh
python3 tools/moodle_instance.py up --https
```

See [../../tools/moodle-instance/README.md](../../tools/moodle-instance/README.md), section https.

In a Moodle of your own that runs on http, change the two checks for `is_https()` in the Moodle source:

- https://github.com/moodle/moodle/blob/206023c15f680b2b3b2aab4d36515337491e0edf/admin/tool/mobile/classes/api.php#L350
- https://github.com/moodle/moodle/blob/206023c15f680b2b3b2aab4d36515337491e0edf/login/token.php#L106
